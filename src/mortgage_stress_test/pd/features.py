"""Tabla de variables de la Fase 2 (docs/SPEC_fase2.md §2): LTV indexado, SATO, estado judicial y derivadas simples.

    uv run python -m mortgage_stress_test.pd.features --variant {main,strict}

Lee la tabla de modelización de la Fase 1 y las series de data/external/ (`pd.external`) y escribe
`data/processed/features/variant={v}/data.parquet`: todas las columnas de la Fase 1 más `NEW_COLUMNS`. Con `main`,
además, contrasta el LTV indexado con el ELTV de Freddie Mac (decisión 37).

**LTV indexado** del préstamo `i` en el snapshot `t` (decisiones 35 y 36):

    valor_orig = orig_upb / (orig_ltv / 100)
    base       = trimestre de originación (first_payment_date − 2 meses)              <- SIN desfase
    ref        = max(trimestre anterior al de t, base)                               <- desfase de publicación
    ltv_indexed = 100 × current_upb / (valor_orig × HPI(ref) / HPI(base))

Por qué el desfase va solo en `ref`: FHFA publica el índice de un trimestre unos dos meses después de que acabe, así
que en `t` solo se conoce hasta el trimestre anterior. Pero el índice del trimestre de originación ya está publicado
en cualquier snapshot posterior, y la tasación de origen ya incorpora los precios de ese trimestre. Desfasar también
la base aplicaría a cada préstamo la variación del trimestre ANTERIOR a su concesión, que ya está en su tasación: en
2008, una caída de precios que no le afecta. Si `ref` no es posterior a `base` aún no se conoce ninguna variación
desde la concesión y el cociente vale 1 (por eso el `max`).

Geografía (decisión 21): el índice del zip3 si existe en `base` y en `ref`; si no, el del estado en los dos; nunca se
mezclan niveles en un cociente.
"""

import argparse
import math
import os
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import polars as pl

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.disclosure import SMALL, Cell, mask, mask_row
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.quality_report import Table, markdown_table, write_table
from mortgage_stress_test.data.target import PARQUET_NAME, VARIANTS, table_partition
from mortgage_stress_test.pd.config import Phase2Config, load_phase2_config
from mortgage_stress_test.pd.external import external_paths
from mortgage_stress_test.pd.hpi import (
    HpiFormatError,
    pmms_table,
    read_hpi_state,
    read_hpi_zip3,
)

FEATURES = "features"
NEW_COLUMNS = (
    "ltv_indexed",
    "hpi_level",
    "hpi_ratio",
    "sato",
    "judicial_state",
    "segment",
    "num_borrowers_group",
    "in_forbearance_model",
)
HPI_LEVELS = ("zip3", "state", "none")
# Columnas de la Fase 1 que usa el cálculo.
REQUIRED_COLUMNS = (
    "loan_id",
    "snapshot_date",
    "first_payment_date",
    "zip3",
    "property_state",
    "orig_upb",
    "orig_ltv",
    "current_upb",
    "orig_interest_rate",
    "orig_loan_term",
    "delinquency_months",
    "num_borrowers",
    "in_forbearance",
)
# El contraste con el ELTV se hace con la variante principal: el LTV indexado es igual en las dos.
ELTV_VARIANT = "main"


class InputError(FileNotFoundError):
    """Falta la tabla de la Fase 1 o alguna serie externa."""


def features_partition(processed_dir: Path, variant: str) -> Path:
    return processed_dir / FEATURES / f"variant={variant}"


@dataclass(frozen=True, slots=True)
class ExternalSeries:
    """Series ya leídas: HPI `geo, qidx, hpi` (zip3 y estado) y PMMS mensual `term, month, rate`."""

    hpi_zip3: pl.DataFrame
    hpi_state: pl.DataFrame
    pmms: pl.DataFrame


def load_series(config: Phase2Config, external_dir: Path) -> ExternalSeries:
    paths = external_paths(config, external_dir)
    missing = [
        p
        for p in (paths.hpi_zip3, paths.hpi_state, *paths.pmms.values())
        if not p.exists()
    ]
    if missing:
        raise InputError(
            f"Faltan series externas ({', '.join(p.name for p in missing)}) en {external_dir}. "
            "Descárgalas con: uv run python -m mortgage_stress_test.pd.external"
        )
    return ExternalSeries(
        hpi_zip3=read_hpi_zip3(paths.hpi_zip3),
        hpi_state=read_hpi_state(paths.hpi_state),
        pmms=pmms_table(paths.pmms),
    )


# --- Cálculo -------------------------------------------------------------------------------------------------------


def _quarter_sql(column: str) -> str:
    """Índice trimestral `año × 4 + (trimestre − 1)`, el mismo que `pd.hpi.quarter_index`."""
    return f"(year({column}) * 4 + (month({column}) - 1) // 3)"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def feature_sql(config: Phase2Config, source: str, columns: Sequence[str]) -> str:
    """SQL que añade `NEW_COLUMNS` a `source`, que debe tener `REQUIRED_COLUMNS`. Lee las tablas `_hpi_zip3`,
    `_hpi_state` y `_pmms` registradas por `compute_features`."""
    f = config.features
    # true si la fuente lo clasifica como judicial, false si lo clasifica como no judicial y NULL si no lo clasifica
    # (PR, territorios) o el estado es nulo: "la fuente no lo dice" no es lo mismo que "extrajudicial".
    judicial_list = ", ".join(literal(s) for s in f.judicial_states) or "NULL"
    classified_list = ", ".join(literal(s) for s in f.classified_states) or "NULL"
    judicial = (
        f"CASE WHEN property_state IN ({judicial_list}) THEN true "
        f"WHEN property_state IN ({classified_list}) THEN false END"
    )
    kept = ", ".join(_quote(c) for c in columns)
    return f"""
    WITH dated AS (
        SELECT *, CAST(first_payment_date - INTERVAL {f.origination_lag_months} MONTH AS DATE) AS _orig_month
        FROM {source}
    ), quartered AS (
        SELECT *,
               {_quarter_sql("_orig_month")} AS _base_q,
               -- Referencia: el último trimestre publicado en t, pero nunca anterior a la originación.
               greatest({_quarter_sql("snapshot_date")} - {f.hpi_publication_lag_quarters},
                        {_quarter_sql("_orig_month")}) AS _ref_q
        FROM dated
    ), joined AS (
        SELECT q.*, zb.hpi AS _zip3_base, zr.hpi AS _zip3_ref, sb.hpi AS _state_base, sr.hpi AS _state_ref,
               p.rate AS _pmms
        FROM quartered AS q
        LEFT JOIN _hpi_zip3 AS zb ON zb.geo = q.zip3 AND zb.qidx = q._base_q
        LEFT JOIN _hpi_zip3 AS zr ON zr.geo = q.zip3 AND zr.qidx = q._ref_q
        LEFT JOIN _hpi_state AS sb ON sb.geo = q.property_state AND sb.qidx = q._base_q
        LEFT JOIN _hpi_state AS sr ON sr.geo = q.property_state AND sr.qidx = q._ref_q
        LEFT JOIN _pmms AS p ON p.month = q._orig_month
             AND p.term = CASE WHEN q.orig_loan_term <= {config.external.short_term_max_months} THEN 15 ELSE 30 END
    ), levelled AS (
        SELECT *,
               CASE WHEN _zip3_base IS NOT NULL AND _zip3_ref IS NOT NULL THEN 'zip3'
                    WHEN _state_base IS NOT NULL AND _state_ref IS NOT NULL THEN 'state'
                    ELSE 'none' END AS _level
        FROM joined
    ), ratio AS (
        SELECT *,
               CASE _level WHEN 'zip3' THEN _zip3_ref / _zip3_base
                           WHEN 'state' THEN _state_ref / _state_base END AS _ratio
        FROM levelled
    )
    SELECT {kept},
           CAST(100 * CAST(current_upb AS DOUBLE)
                / (CAST(orig_upb AS DOUBLE) / (nullif(CAST(orig_ltv AS DOUBLE), 0) / 100) * _ratio)
                AS DOUBLE) AS ltv_indexed,
           _level AS hpi_level,
           CAST(_ratio AS DOUBLE) AS hpi_ratio,
           CAST(orig_interest_rate AS DOUBLE) - _pmms AS sato,
           {judicial} AS judicial_state,
           CASE WHEN delinquency_months = 0 THEN 'current'
                WHEN delinquency_months >= 1 THEN 'delinquent' END AS segment,
           CASE WHEN num_borrowers = 1 THEN '1' WHEN num_borrowers >= 2 THEN '2+' END AS num_borrowers_group,
           -- Antes de 2014 el flag es NULL; "no informado" sería una dummy de calendario (decisión 41).
           coalesce(in_forbearance, false) AS in_forbearance_model
    FROM ratio
    ORDER BY loan_id, snapshot_date
    """


def load_frame(
    connection: duckdb.DuckDBPyConnection, name: str, frame: pl.DataFrame
) -> None:
    """Copia un DataFrame de polars a una tabla temporal de DuckDB.

    `connection.register` necesitaría pyarrow, una dependencia pesada que el proyecto no usa en nada más; un Parquet
    intermedio la evita (polars lo escribe sin pyarrow) y conserva los tipos exactos.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{name}.parquet"
        frame.write_parquet(path)
        connection.execute(
            f"CREATE OR REPLACE TEMP TABLE {_quote(name)} AS SELECT * FROM read_parquet({literal(path)})"
        )


def compute_features(
    connection: duckdb.DuckDBPyConnection,
    config: Phase2Config,
    series: ExternalSeries,
    source: str,
) -> duckdb.DuckDBPyRelation:
    """Relación con las columnas de `source` (tabla, vista o `read_parquet(...)`) más `NEW_COLUMNS`."""
    load_frame(connection, "_hpi_zip3", series.hpi_zip3)
    load_frame(connection, "_hpi_state", series.hpi_state)
    load_frame(connection, "_pmms", series.pmms)
    columns = connection.sql(f"SELECT * FROM {source} LIMIT 0").columns
    if missing := [c for c in REQUIRED_COLUMNS if c not in columns]:
        raise InputError(f"A la tabla de entrada le faltan columnas: {missing}")
    if repeated := [c for c in NEW_COLUMNS if c in columns]:
        raise InputError(f"La tabla de entrada ya tiene columnas derivadas: {repeated}")
    return connection.sql(feature_sql(config, source, columns))


# --- Contraste con el ELTV -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EltvYear:
    """Comparación de un año. Sin enmascarar: `eltv_table` decide qué se publica."""

    year: int
    rows: int
    loans: int
    spearman: float | None
    mean_diff: float
    median_diff: float
    pct_large_diff: float

    @property
    def publishable(self) -> bool:
        return not Cell(self.rows, self.loans).is_small


@dataclass(frozen=True, slots=True)
class EltvDecile:
    year: int
    decile: int
    rows: int
    loans: int
    mean_ltv_indexed: float
    mean_eltv: float


@dataclass(frozen=True, slots=True)
class EltvCheck:
    years: list[EltvYear]
    deciles: list[EltvDecile]
    warnings: list[str]


def eltv_check(
    connection: duckdb.DuckDBPyConnection, config: Phase2Config, source: str
) -> EltvCheck:
    """Spearman, diferencia media y mediana (`ltv_indexed − eltv`) y % de |diferencia| grande, por año.

    Spearman = correlación de Pearson entre rangos. Con empates se usa el rango medio (`rank` da el primero del
    grupo; se le suma la mitad de los empatados restantes), que es la definición habitual.
    """
    check = config.features.eltv_check
    base = f"""
        SELECT year(snapshot_date) AS year, loan_id, snapshot_date, ltv_indexed AS l, CAST(eltv AS DOUBLE) AS e,
               ltv_indexed - eltv AS diff
        FROM {source}
        WHERE snapshot_date >= DATE '{check.start.isoformat()}' AND eltv IS NOT NULL AND ltv_indexed IS NOT NULL
    """
    years = connection.sql(f"""
        WITH d AS ({base}), ranked AS (
            SELECT *,
                   rank() OVER (PARTITION BY year ORDER BY l) + (count(*) OVER (PARTITION BY year, l) - 1) / 2.0 AS rl,
                   rank() OVER (PARTITION BY year ORDER BY e) + (count(*) OVER (PARTITION BY year, e) - 1) / 2.0 AS re
            FROM d
        )
        SELECT year, count(*), count(DISTINCT loan_id), corr(rl, re), avg(diff), median(diff),
               100 * avg(CAST(abs(diff) > {check.large_diff} AS DOUBLE))
        FROM ranked GROUP BY year ORDER BY year
    """).fetchall()  # fmt: skip
    deciles = connection.sql(f"""
        WITH d AS ({base}), tiles AS (
            SELECT *, ntile(10) OVER (PARTITION BY year ORDER BY l, e, loan_id, snapshot_date) AS decile FROM d
        )
        SELECT year, decile, count(*), count(DISTINCT loan_id), avg(l), avg(e)
        FROM tiles GROUP BY year, decile ORDER BY year, decile
    """).fetchall()  # fmt: skip

    result = [EltvYear(*row) for row in years]
    warnings = []
    for y in result:
        if not y.publishable:
            continue  # un aviso con las cifras de un año pequeño las publicaría
        if y.spearman is not None and y.spearman < check.min_spearman:
            warnings.append(
                f"AVISO ELTV {y.year}: correlación de Spearman {y.spearman:.3f} < {check.min_spearman}"
            )
        if abs(y.median_diff) > check.max_median_diff:
            warnings.append(
                f"AVISO ELTV {y.year}: mediana de la diferencia ltv_indexed − eltv {y.median_diff:+.1f} "
                f"fuera de ±{check.max_median_diff:g} puntos"
            )
    return EltvCheck(result, [EltvDecile(*row) for row in deciles], warnings)


def eltv_table(check: EltvCheck) -> Table:
    header = (
        "year",
        "rows",
        "loans",
        "spearman",
        "mean_diff",
        "median_diff",
        "pct_large_diff",
    )
    rows = []
    for y in check.years:
        if y.publishable:
            stats = (
                None if y.spearman is None else round(y.spearman, 4),
                round(y.mean_diff, 2),
                round(y.median_diff, 2),
                round(y.pct_large_diff, 2),
            )
        else:
            stats = (SMALL,) * 4
        rows.append(
            (y.year, mask(Cell(y.rows, y.loans)), mask(Cell(y.loans, y.loans)), *stats)
        )
    return Table(header, rows)


# --- Cobertura ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Coverage:
    """Recuentos sin enmascarar: filas por `hpi_level` y nulos de las variables nuevas."""

    total: Cell
    levels: dict[str, Cell]
    nulls: dict[str, Cell]


def coverage(connection: duckdb.DuckDBPyConnection, source: str) -> Coverage:
    [(rows, loans)] = connection.sql(
        f"SELECT count(*), count(DISTINCT loan_id) FROM {source}"
    ).fetchall()
    found = dict.fromkeys(HPI_LEVELS, Cell())
    for level, n, n_loans in connection.sql(
        f"SELECT hpi_level, count(*), count(DISTINCT loan_id) FROM {source} GROUP BY hpi_level"
    ).fetchall():
        found[level] = Cell(n, n_loans)
    nulls = {}
    for column in ("ltv_indexed", "sato", "judicial_state"):
        [(n, n_loans)] = connection.sql(
            f"SELECT count(*), count(DISTINCT loan_id) FROM {source} WHERE {column} IS NULL"
        ).fetchall()
        nulls[column] = Cell(n, n_loans)
    return Coverage(Cell(rows, loans), found, nulls)


def _share(shown: int | str, total: Cell) -> float | str | None:
    return (
        round(100 * shown / total.value, 2)
        if isinstance(shown, int) and total.value
        else shown
    )


def coverage_tables(cov: Coverage) -> tuple[Table, Table]:
    shown = mask_row(cov.levels, cov.total)
    levels = Table(
        ("hpi_level", "rows", "pct_rows"),
        [
            (level, shown[level], _share(shown[level], cov.total))
            for level in HPI_LEVELS
        ],
    )
    nulls = Table(
        ("column", "null_rows", "pct_rows"),
        [
            (name, mask(cell), _share(mask(cell), cov.total))
            for name, cell in cov.nulls.items()
        ],
    )
    return levels, nulls


# --- Avisos e informe ---------------------------------------------------------------------------------------------


def config_warnings(config: Phase2Config) -> list[str]:
    if config.features.judicial_states_source is None:
        return [
            (
                "AVISO: la lista features.judicial_states no tiene fuente (judicial_states_source es null): "
                "judicial_state usa una lista sin contrastar. Cita una fuente en configs/phase2.yaml y en la decisión 42."
            )
        ]
    return []


@dataclass(slots=True)
class FeaturesReport:
    variant: str
    coverage: Coverage
    warnings: list[str] = field(default_factory=list)
    eltv: EltvCheck | None = None

    def tables(self) -> dict[str, Table]:
        levels, nulls = coverage_tables(self.coverage)
        tables = {"hpi_levels": levels, "nulls": nulls}
        if self.eltv is not None:
            tables["eltv_check"] = eltv_table(self.eltv)
        return tables

    def markdown(self, config: Phase2Config) -> str:
        tables = self.tables()
        source = (
            config.features.judicial_states_source
            or "sin fuente (lista sin contrastar)"
        )
        lines = [
            f"# Tabla de variables de la Fase 2: variante `{self.variant}`",
            "",
            (
                f"Generado por `uv run python -m mortgage_stress_test.pd.features --variant {self.variant}` "
                "(docs/SPEC_fase2.md §2). Recuentos con supresión de celdas pequeñas (`<10`, `*`)."
            ),
            "",
            "## Avisos",
            "",
            *([f"- {w}" for w in self.warnings] or ["Ninguno."]),
            "",
            "## Cobertura del HPI",
            "",
            (
                "Nivel del índice usado en el LTV indexado: zip3 (incluye los zip3 que FHFA sustituye por el índice de "
                "su MSA o del resto del estado), estado como respaldo, o ninguno (PR y territorios, zip3 o estado "
                "nulos): entonces `ltv_indexed` es nulo."
            ),
            "",
            *markdown_table(tables["hpi_levels"]),
            "## Nulos de las variables nuevas",
            "",
            *markdown_table(tables["nulls"]),
            "## Estados con ejecución judicial",
            "",
            f"{len(config.features.judicial_states)} estados: {', '.join(config.features.judicial_states)}.",
            "",
            f"Fuente: {source}.",
            "",
            (
                f"`judicial_state` es `true` en esos estados, `false` en el resto de las "
                f"{len(config.features.classified_states)} jurisdicciones que clasifica la fuente, y nulo "
                "(desconocido) fuera de ellas (PR, territorios) o con el estado nulo: la fuente no dice que sean "
                "extrajudiciales (decisión 42)."
            ),
            "",
        ]
        if self.eltv is not None:
            check = config.features.eltv_check
            lines += [
                "## Contraste con el ELTV de Freddie Mac",
                "",
                (
                    f"Desde el snapshot {check.start:%Y-%m}, filas con ELTV y LTV indexado. `diff` = ltv_indexed − "
                    f"eltv; `pct_large_diff` = % de filas con |diff| > {check.large_diff:g}. Avisa si Spearman < "
                    f"{check.min_spearman} o |mediana| > {check.max_median_diff:g} (decisión 37; no bloquea)."
                ),
                "",
                *markdown_table(tables["eltv_check"]),
            ]
        return "\n".join(lines)

    def summary(self) -> str:
        levels, nulls = coverage_tables(self.coverage)
        lines = [
            f"Variante {self.variant}: {_fmt(mask(self.coverage.total))} filas",
            "  hpi_level: "
            + ", ".join(f"{lvl} {_fmt(n)} ({_fmt(p)} %)" for lvl, n, p in levels.rows),
            "  nulos: "
            + ", ".join(f"{c} {_fmt(n)} ({_fmt(p)} %)" for c, n, p in nulls.rows),
        ]
        if self.eltv is not None:
            lines.append(f"  contraste con el ELTV: {len(self.eltv.years)} años")
        if self.warnings:
            lines += ["", *self.warnings]
        return "\n".join(lines)


def _fmt(value) -> str:
    if isinstance(value, int):
        return f"{value:,}".replace(",", ".")
    if isinstance(value, float):
        return f"{value:.2f}".replace(".", ",")
    return str(value)


def _figure_eltv(check: EltvCheck, path: Path) -> None:
    """ELTV medio frente a LTV indexado medio por decil y año. Solo agregados; un decil pequeño es un hueco.

    Si la construcción del LTV indexado es buena, los puntos caen cerca de la diagonal: un sesgo sistemático la
    desplaza y una mala ordenación la deforma.
    """
    from mortgage_stress_test.data.eda import TEXT_SECONDARY, _pyplot, _save

    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(7, 5))
    years = sorted({d.year for d in check.deciles})
    colors = plt.get_cmap("Blues")(
        [0.35 + 0.65 * i / max(len(years) - 1, 1) for i in range(len(years))]
    )
    visible: list[float] = []
    for year, color in zip(years, colors, strict=True):
        points = [d for d in check.deciles if d.year == year]
        hidden = [Cell(d.rows, d.loans).is_small for d in points]
        xs = [
            math.nan if h else d.mean_ltv_indexed
            for d, h in zip(points, hidden, strict=True)
        ]
        ys = [
            math.nan if h else d.mean_eltv for d, h in zip(points, hidden, strict=True)
        ]
        ax.plot(xs, ys, marker="o", markersize=3, color=color, label=str(year))
        visible += [v for v in xs + ys if not math.isnan(v)]
    if visible:
        low, high = min(visible), max(visible)
        ax.plot([low, high], [low, high], color=TEXT_SECONDARY, linestyle="--", linewidth=1,
                label="ELTV = LTV indexado")  # fmt: skip
        ax.legend(title="Año", fontsize=7, ncols=2)
    else:
        ax.text(0.5, 0.5, "Ningún decil con al menos 10 préstamos", transform=ax.transAxes,
                ha="center", va="center", color=TEXT_SECONDARY)  # fmt: skip
    ax.set_xlabel("LTV indexado medio del decil (%)")
    ax.set_ylabel("ELTV medio del decil (%)")
    ax.set_title("ELTV de Freddie Mac frente al LTV indexado con el HPI, por decil")
    _save(fig, path)
    plt.close(fig)


# --- Proceso completo ----------------------------------------------------------------------------------------------


def build_features(
    config: Phase2Config,
    variant: str,
    processed_dir: Path,
    external_dir: Path,
    report_dir: Path,
) -> FeaturesReport:
    """Calcula y publica la tabla de una variante y su informe. Si algo falla, no se publica nada."""
    source_path = table_partition(processed_dir, variant) / PARQUET_NAME
    if not source_path.exists():
        raise InputError(
            f"Falta la tabla de modelización de {variant} en {source_path.parent}. Genérala con: "
            f"uv run python -m mortgage_stress_test.data.target --variant {variant}"
        )
    series = load_series(config, external_dir)

    target = features_partition(processed_dir, variant)
    staging = processed_dir / f".{FEATURES}_staging_{variant}"
    shutil.rmtree(staging, ignore_errors=True)
    new_partition = staging / "new"
    new_partition.mkdir(parents=True)
    try:
        connection = duckdb.connect()
        relation = compute_features(
            connection, config, series, f"read_parquet({literal(source_path)})"
        )
        new_file = new_partition / PARQUET_NAME
        connection.execute(
            f"COPY ({relation.sql_query()}) TO {literal(new_file)} (FORMAT parquet)"
        )
        written = f"read_parquet({literal(new_file)})"

        report = FeaturesReport(
            variant, coverage(connection, written), config_warnings(config)
        )
        if variant == ELTV_VARIANT:
            report.eltv = eltv_check(connection, config, written)
            report.warnings += report.eltv.warnings
        connection.close()

        _publish(report, config, new_partition, target, staging, report_dir)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report


def _publish(
    report: FeaturesReport,
    config: Phase2Config,
    new_partition: Path,
    target: Path,
    staging: Path,
    report_dir: Path,
) -> None:
    """Escribe los informes como temporales, sustituye la partición y después mueve los informes (como target.py)."""
    report_dir.mkdir(parents=True, exist_ok=True)
    pending: list[tuple[Path, Path]] = []
    try:
        summary = report_dir / f".features_summary_{report.variant}.md.tmp"
        summary.write_text(report.markdown(config), encoding="utf-8", newline="\n")
        pending.append((summary, report_dir / f"features_summary_{report.variant}.md"))
        if report.eltv is not None:
            csv_tmp = report_dir / ".eltv_check.csv.tmp"
            write_table(eltv_table(report.eltv), csv_tmp)
            pending.append((csv_tmp, report_dir / "eltv_check.csv"))
            png_tmp = report_dir / ".eltv_check.tmp.png"
            _figure_eltv(report.eltv, png_tmp)
            pending.append((png_tmp, report_dir / "eltv_check.png"))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.rename(staging / "old")
        new_partition.rename(target)
        for temporary, final in pending:
            os.replace(temporary, final)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


# --- Terminal ------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.features",
        description="Añade a la tabla de la Fase 1 el LTV indexado, el SATO y las demás variables de la Fase 2.",
    )
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Devuelve 0 si se publica (con o sin avisos) y 2 si falta una entrada o no se pudo escribir."""
    args = _parse_args(argv)
    try:
        config = load_phase2_config(args.config)
        report = build_features(
            config, args.variant, args.processed_dir, args.external_dir, args.report_dir
        )
    except (ConfigError, InputError, HpiFormatError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo calcular las variables ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(f"Error: no se pudo escribir la salida ({error.strerror}). ¿Hay algún fichero abierto?",
              file=sys.stderr)  # fmt: skip
        return 2
    print(report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
