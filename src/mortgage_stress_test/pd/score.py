"""PD de toda la tabla y serie trimestral de O/E (docs/SPEC_fase2.md §8.1, §8.2 y §12; decisiones 51, 53 y 73).

    uv run python -m mortgage_stress_test.pd.score --variant {main,strict} [--config configs/phase2.yaml]

**Qué hace.** Pone a cada fila la PD de la scorecard congelada, sus puntos y su grado, y al lado la PD de LGBM-B, que es solo
un diagnóstico. No ajusta nada: `strict` se puntúa con los modelos de `main` (decisión 51). Puntúa la tabla entera, desde
1999, porque las Fases 3 y 4 eligen después qué periodos usan; `period` y `split` permiten filtrar.

**Tres salidas:**
- `data/processed/pd_scores/`: una fila por préstamo y trimestre. No se publica.
- `data/processed/oe_cells/`: filas, defaults y suma de PD por trimestre, segmento, año de antigüedad, ayuda y falta de HPI.
  Con ellas la Fase 3 controla la composición sin volver a leer los préstamos. Tampoco se publica: tiene celdas pequeñas.
- `reports/pd_model/oe_by_quarter_{v}.csv`: la serie de partida del satélite, por trimestre y segmento. Sí se publica.

**O/E** (observados entre esperados) = defaults / suma de las PD. Un 1 es que la PD acierta en media; un 2, que impagó el
doble de lo previsto. El esperado sale solo de la scorecard.

**Memoria.** La tabla tiene unos 22 millones de filas. Se lee y se puntúa por año y segmento, y cada parte se guarda en un
Parquet temporal, así que en memoria solo hay una. DuckDB, que por defecto puede ocupar el 80 % de la RAM, se limita a
`DUCKDB_MEMORY`. El resultado queda ordenado por año, segmento y préstamo: un orden fijo que no exige ordenarlo todo a la vez.

**Códigos de salida:** 0 si publica; 1 si las filas no cumplen lo esperado, y 2 si falta una entrada o el modelo no es el
definitivo. En los dos últimos casos no escribe nada.
"""

import argparse
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path
from time import perf_counter

import duckdb
import polars as pl

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.disclosure import COMPLEMENTARY, Cell, mask, mask_row
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.quality_report import Table, write_table
from mortgage_stress_test.data.target import PARQUET_NAME, VARIANTS
from mortgage_stress_test.pd.binning import TARGET
from mortgage_stress_test.pd.challenger import (
    Challenger,
    ChallengerError,
    load_challengers,
)
from mortgage_stress_test.pd.config import SEGMENTS, Phase2Config, load_phase2_config
from mortgage_stress_test.pd.sampling import DERIVED_COLUMNS, read_frame, sampled_sql
from mortgage_stress_test.pd.scorecard import (
    Scorecard,
    columns_needed,
    grade,
    score_points,
)
from mortgage_stress_test.pd.train import InputError, write_files
from mortgage_stress_test.pd.validate import feature_source, load_models
from mortgage_stress_test.pd.validation import AGE, FORBEARANCE, age_year

SCORES, CELLS = "pd_scores", "oe_cells"
RIVAL = "b"  # variante del retador que se guarda: la que ve todas las candidatas (decisión 73)
DUCKDB_MEMORY = "1GB"
HPI_LEVEL = "hpi_level"
KEYS = ("loan_id", "snapshot_date")
SAMPLE_COLUMNS = ("hash_bucket", "period", "split")
SCORE_COLUMNS = (
    *KEYS, "segment", *SAMPLE_COLUMNS, "pd_scorecard", "score_points", "grade", "pd_challenger",
)  # fmt: skip
CELL_KEYS = ("snapshot_date", "segment", "age_year", "in_forbearance", "no_hpi")
SERIES_HEADER = (
    "snapshot_date", "segment", "rows", "defaults", "expected", "mean_pd", "default_rate", "oe",
)  # fmt: skip
DECIMALS = 6


class DataError(ValueError):
    """La tabla de variables no cumple lo que hace falta para puntuarla."""


@dataclass(frozen=True, slots=True)
class ScoreReport:
    variant: str
    rows: int
    series: Table
    files: tuple[Path, ...]

    def summary(self) -> str:
        days = self.series.column("snapshot_date")
        hidden = sorted({r[0] for r in self.series.rows if r[-1] is None})
        count = f"{self.rows:,}".replace(",", ".")
        lines = [
            f"PD de la tabla {self.variant}: {count} filas puntuadas",
            f"  Serie O/E: {len(set(days))} trimestres"
            + (f", de {min(days)[:7]} a {max(days)[:7]}" if days else ""),
        ]
        if hidden:
            lines.append(f"  Trimestres ocultos por celdas pequeñas: {len(hidden)}")
        lines += [f"  {path}" for path in self.files]
        return "\n".join(lines)


# --- Puntuación de una parte ----------------------------------------------------------------------------------------


def score_part(frame: pl.DataFrame, card: Scorecard, rival: Challenger) -> pl.DataFrame:
    """Las filas con su PD, puntos y grado, y lo que necesitan las celdas."""
    log_odds = card.log_odds(frame)
    pds = card.predict(frame)
    return frame.select(
        *KEYS,
        "segment",
        *SAMPLE_COLUMNS,
        pl.Series("pd_scorecard", pds),
        pl.Series("score_points", score_points(log_odds, card.points)),
        pl.Series("grade", grade(pds, card.master_scale)).cast(pl.Int8),
        pl.Series("pd_challenger", rival.pd(rival.score(frame))),
        pl.col(AGE, FORBEARANCE, TARGET),
        no_hpi=pl.col(HPI_LEVEL) == "none",
    )


def cells_of(scored: pl.DataFrame) -> pl.DataFrame:
    """Filas, defaults y suma de PD de cada celda. Un estado de ayuda desconocido (antes de 2014) sigue nulo: no es lo
    mismo que "sin ayuda"."""
    return (
        scored.group_by(
            "snapshot_date",
            "segment",
            age_year().alias("age_year"),
            pl.col(FORBEARANCE).alias("in_forbearance"),
            "no_hpi",
        )
        .agg(
            rows=pl.len().cast(pl.Int64),
            defaults=pl.col(TARGET).cast(pl.Int64).sum(),
            # En coma flotante la suma depende del orden: se fija para que dos ejecuciones sean idénticas.
            expected=pl.col("pd_scorecard").sort().sum(),
        )
        .sort(CELL_KEYS)
    )


# --- Serie publicada ------------------------------------------------------------------------------------------------


def _concealed(quarters: pl.DataFrame) -> set[date]:
    """Trimestres que no se publican, en ninguno de los dos segmentos.

    El total de cada trimestre ya es público (EDA y `strict_vs_main.csv`), así que ocultar un solo segmento no sirve: se
    despeja restando el otro. También hay totales por año, y por eso `mask_row` oculta al menos dos trimestres del mismo
    año. Se protegen las filas, los defaults y los que no impagan. En un trimestre, cada fila es un préstamo distinto.
    """
    hidden: set[date] = set()
    measured = quarters.with_columns(
        others=pl.col("rows") - pl.col("defaults"),
        year=pl.col("snapshot_date").dt.year(),
    )
    for part in measured.partition_by("segment", "year"):
        for name in ("rows", "defaults", "others"):
            cells = {
                day: Cell(n, n)
                for day, n in part.select("snapshot_date", name).iter_rows()
            }
            shown = mask_row(cells, sum(cells.values(), Cell()))
            hidden |= {day for day, value in shown.items() if isinstance(value, str)}
    return hidden


def oe_table(cells: pl.DataFrame, start: date) -> Table:
    """`oe_by_quarter_{v}.csv`: O/E por trimestre y segmento desde `start`, con las celdas pequeñas ocultas."""
    keys = ("snapshot_date", "segment")
    quarters = (
        cells.filter(pl.col("snapshot_date") >= start)
        .group_by(keys, maintain_order=True)
        .agg(pl.col("rows", "defaults", "expected").sum())
        .sort(keys)
    )
    hidden = _concealed(quarters)
    rows = []
    for day, segment, n, defaults, expected in quarters.iter_rows():
        if day in hidden:
            counts = (
                mask(Cell(v, v)) if 0 < v and Cell(v, v).is_small else COMPLEMENTARY
                for v in (n, defaults)
            )
            rows.append((day.isoformat(), segment, *counts, None, None, None, None))
            continue
        measures = (expected, expected / n, defaults / n, defaults / expected)
        rows.append((day.isoformat(), segment, n, defaults, *(round(v, DECIMALS) for v in measures)))  # fmt: skip
    return Table(SERIES_HEADER, rows)


# --- Proceso completo -----------------------------------------------------------------------------------------------


def _check_keys(connection: duckdb.DuckDBPyConnection, source: str) -> int:
    """Cuenta las filas y falla si alguna no se podría puntuar o contar. Los mensajes no llevan recuentos."""
    segments = ", ".join(literal(s) for s in SEGMENTS)
    problems = {
        "loan_id nulo": "loan_id IS NULL",
        "snapshot_date nula": "snapshot_date IS NULL",
        f"segment distinto de {' y '.join(SEGMENTS)}": f"coalesce(segment NOT IN ({segments}), true)",
        f"{TARGET} nulo": f"{TARGET} IS NULL",
        f"{HPI_LEVEL} nulo": f"{HPI_LEVEL} IS NULL",
    }
    counts = ", ".join(f"count(*) FILTER ({sql})" for sql in problems.values())
    total, *found = connection.execute(f"SELECT count(*), {counts} FROM {source}").fetchone()  # fmt: skip
    if bad := [name for name, n in zip(problems, found, strict=True) if n]:
        raise DataError(f"la tabla de variables tiene filas con {'; '.join(bad)}")
    return total


def _read_part(
    connection, config, source: str, columns: Sequence[str], year: int, segment: str
) -> pl.DataFrame:
    names = dict.fromkeys((*KEYS, "segment", *SAMPLE_COLUMNS, TARGET, *columns))
    derived = [c for c in names if c in DERIVED_COLUMNS]
    frame = read_frame(
        connection,
        f"""SELECT {", ".join(f'"{c}"' for c in names)} FROM ({sampled_sql(config, source, derived)})
            WHERE segment = {literal(segment)}
              AND snapshot_date BETWEEN DATE '{year}-01-01' AND DATE '{year}-12-31'
            ORDER BY loan_id, snapshot_date""",
    )
    # Ya están ordenadas: una clave repetida queda junto a su copia.
    repeated = pl.all_horizontal(pl.col(k) == pl.col(k).shift() for k in KEYS)
    if frame.select(repeated.any()).item():
        raise DataError(f"hay préstamos repetidos en un mismo trimestre de {year}")
    return frame


def score(
    config: Phase2Config,
    variant: str,
    processed_dir: Path,
    report_dir: Path,
    models_dir: Path,
    progress: Callable[[str], None] = lambda message: None,
) -> ScoreReport:
    """Puntúa la tabla de una variante y publica las tres salidas, o ninguna."""
    if config.sampling.mode != "full":
        raise InputError(
            "pd.score solo usa el modelo definitivo: sampling.mode tiene que ser full en la configuración"
        )
    cards, _ = load_models(config, report_dir, models_dir)
    rivals = load_challengers(config, report_dir, models_dir, cards)
    models = {s: rivals[RIVAL, s] for s in SEGMENTS}
    columns = {
        s: [*columns_needed(cards, s), *models[s].names, AGE, FORBEARANCE, HPI_LEVEL]
        for s in SEGMENTS
    }
    staging = processed_dir / f".{SCORES}_staging_{variant}"
    with duckdb.connect() as connection:
        source = feature_source(connection, processed_dir, variant, columns)
        # Si una ejecución anterior se interrumpió, su carpeta sigue ahí.
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        try:
            connection.execute(f"SET memory_limit = {literal(DUCKDB_MEMORY)}")
            connection.execute(f"SET temp_directory = {literal(staging / 'duckdb')}")
            connection.execute("SET enable_progress_bar = false")
            total = _check_keys(connection, source)
            cells, parts = _score_parts(
                connection, config, source, columns, cards, models, staging, progress
            )
            series = oe_table(cells, config.phase1.target.representative_from)
            files = _outputs(processed_dir, report_dir, variant)
            progress("Uniendo las partes y publicando")
            write_files(_writers(connection, files, series, cells, parts))
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return ScoreReport(variant, total, series, files)


def _score_parts(
    connection,
    config: Phase2Config,
    source: str,
    columns: Mapping[str, Sequence[str]],
    cards: Mapping[str, Scorecard],
    models: Mapping[str, Challenger],
    staging: Path,
    progress: Callable[[str], None],
) -> tuple[pl.DataFrame, list[Path]]:
    years = [
        r[0]
        for r in connection.execute(
            f"SELECT DISTINCT year(snapshot_date) AS y FROM {source} ORDER BY y"
        ).fetchall()
    ]
    steps = [(year, segment) for year in years for segment in SEGMENTS]
    cells, parts = [], []
    start = perf_counter()
    for number, (year, segment) in enumerate(steps, start=1):
        step_start = perf_counter()
        frame = _read_part(connection, config, source, columns[segment], year, segment)
        if frame.height:
            scored = score_part(frame, cards[segment], models[segment])
            cells.append(cells_of(scored))
            parts.append(staging / f"{number:03d}.parquet")
            scored.select(SCORE_COLUMNS).write_parquet(parts[-1])
        now = perf_counter()
        # Sin recuentos: los de los primeros años pueden ser pequeños.
        progress(
            f"[{number}/{len(steps)}] {year} {segment:<10}{now - step_start:>7.1f} s  (total {now - start:.0f} s)"
        )
    if not parts:
        raise DataError("la tabla de variables está vacía")
    return pl.concat(cells).sort(CELL_KEYS), parts


def _outputs(processed_dir: Path, report_dir: Path, variant: str) -> tuple[Path, ...]:
    """El CSV va primero: es el que puede estar abierto en Excel, y así falla antes de sustituir nada."""
    return (
        report_dir / f"oe_by_quarter_{variant}.csv",
        *(processed_dir / n / f"variant={variant}" / PARQUET_NAME for n in (SCORES, CELLS)),
    )  # fmt: skip


def _writers(
    connection, files: Sequence[Path], series: Table, cells: pl.DataFrame, parts
) -> dict[Path, Callable[[Path], None]]:
    def join(path: Path) -> None:
        listed = ", ".join(literal(p) for p in parts)
        # DuckDB conserva el orden de lectura (preserve_insertion_order), así que no hace falta ordenar de nuevo.
        connection.execute(
            f"COPY (SELECT * FROM read_parquet([{listed}])) TO {literal(path)} (FORMAT parquet, COMPRESSION zstd)"
        )

    return dict(zip(files, (partial(write_table, series), join, cells.write_parquet), strict=True))  # fmt: skip


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.score",
        description="PD de toda la tabla con los modelos definitivos y serie trimestral de O/E (SPEC_fase2 §8).",
    )
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    parser.add_argument("--models-dir", type=Path, default=Path("models"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        report = score(
            load_phase2_config(args.config),
            args.variant,
            args.processed_dir,
            args.report_dir,
            args.models_dir,
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except (DataError, ChallengerError) as error:
        print(f"Error en los datos: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo leer la tabla de variables o escribir las PD ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo escribir la salida ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    print(report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
