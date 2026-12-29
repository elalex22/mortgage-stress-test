"""Etapa 1 del satélite: el índice del ciclo por segmento (docs/SPEC_fase3.md §3).

    uv run python -m mortgage_stress_test.satellite.index --variant main|strict

Sobre las celdas de `pd.score`, un modelo por segmento:

    logit(p) = logit(esperados / filas) + z_trimestre + edad + cosecha

`z` es lo que la scorecard no explica en cada trimestre una vez descontadas la antigüedad y la cosecha: el índice del
ciclo. Los efectos de edad y cosecha tienen media ponderada cero (con los defaults esperados), así que el nivel queda en `z`.

**Las filas en ayuda activa no entran**, tampoco en el índice de los trimestres excluidos (§12, P15). Esos trimestres no
mueven la edad ni la cosecha: su índice se calcula después, con los dos efectos fijos.

Solo lee celdas y solo publica coeficientes: ni préstamos ni recuentos.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from functools import partial
from pathlib import Path

import numpy as np
import polars as pl
from scipy import sparse

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.eda import SERIES, _pyplot, _save
from mortgage_stress_test.data.quality_report import Table, write_table
from mortgage_stress_test.data.target import PARQUET_NAME, VARIANTS
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.pd.score import CELLS
from mortgage_stress_test.pd.train import write_files
from mortgage_stress_test.pd.validation import AGE_TOP
from mortgage_stress_test.satellite.cohorts import group_label, pair_label
from mortgage_stress_test.satellite.config import (
    Phase3Config,
    load_phase3_config,
    next_quarter,
)
from mortgage_stress_test.satellite.glm import FitError, fit_binomial, sum_to_zero

# Las sensibilidades que cambian la etapa 1 (§4.3). `strict` usa solo la especificación principal (decisión 87).
SPECIFICATIONS = {
    "main": ("main", "no_cohort", "cohort_pairs", "without_2021"),
    "strict": ("main",),
}
CELL_COLUMNS = (
    "snapshot_date", "segment", "age_year", "vintage", "pd_band", "in_forbearance", "rows", "defaults", "expected",
)  # fmt: skip
MEASURES = ("rows", "defaults", "expected")
INDEX_HEADER = ("specification", "segment", "snapshot_date", "z", "std_error", "excluded")  # fmt: skip
EFFECTS_HEADER = ("specification", "segment", "effect", "level", "value", "std_error", "weight_share")  # fmt: skip
DECIMALS = 6


class IndexDataError(ValueError):
    """Las celdas no permiten calcular el índice (código 1)."""


class MissingCellsError(FileNotFoundError):
    """No están las celdas de `pd.score` (código 2)."""


def quarters_between(first: date, last: date) -> list[date]:
    days = []
    while first <= last:
        days.append(first)
        first = next_quarter(first)
    return days


def excluded_quarters(config: Phase3Config, specification: str) -> list[date]:
    """Los trimestres que no estiman la edad ni la cosecha: la COVID (decisión 83) y, en `without_2021`, además lo que
    queda de su último año (§12, P3)."""
    period = config.index.excluded
    days = quarters_between(period.start, period.end)
    if specification == "without_2021":
        year_end = date(period.end.year, 12, 1)
        days += quarters_between(next_quarter(period.end), year_end)
    return days


def age_labels(config: Phase3Config) -> list[str]:
    def label(low: int, high: int) -> str:
        if high == AGE_TOP:
            return f"{low}+"
        return str(low) if low == high else f"{low}-{high}"

    return [label(low, high) for low, high in config.index.age_groups]


# --- Entrada -------------------------------------------------------------------------------------------------------


def read_cells(processed_dir: Path, variant: str) -> pl.DataFrame:
    path = processed_dir / CELLS / f"variant={variant}" / PARQUET_NAME
    if not path.is_file():
        raise MissingCellsError(
            f"No existe {path}: ejecuta antes uv run python -m mortgage_stress_test.pd.score --variant {variant}"
        )
    cells = pl.read_parquet(path)
    if missing := [c for c in CELL_COLUMNS if c not in cells.columns]:
        raise IndexDataError(
            f"{path}: faltan las columnas {missing}; vuelve a puntuar con pd.score"
        )
    return cells


def prepare(cells: pl.DataFrame, config: Phase3Config) -> pl.DataFrame:
    """Las celdas que ve la etapa 1: el periodo de la Fase 3, sin ayuda activa, y la antigüedad ya en grupos.

    Un estado de ayuda nulo (antes de 2014 no se informa) entra: no es lo mismo que estar en ayuda.
    """
    first, last = config.representative_from, config.validation.blocks[-1].end
    age = pl.col("age_year")
    group = pl.coalesce(
        pl.when(age.is_between(low, high)).then(pl.lit(number))
        for number, (low, high) in enumerate(config.index.age_groups)
    )
    keys = ["snapshot_date", "segment", "age", "vintage", "pd_band"]
    prepared = (
        cells.filter(
            pl.col("snapshot_date").is_between(first, last),
            ~pl.col("in_forbearance").fill_null(False),
        )
        # En coma flotante la suma depende del orden: se fija para que dos ejecuciones sean idénticas.
        .sort("snapshot_date", "segment", "age_year", "vintage", "pd_band", "expected")
        .with_columns(age=group)
        .group_by(keys, maintain_order=True)
        .agg(pl.col(*MEASURES).cast(pl.Float64).sum())
        .sort(keys)
    )
    if prepared["age"].null_count():
        raise IndexDataError(
            "hay celdas con una antigüedad fuera de los grupos de index.age_groups"
        )
    return prepared


def check_quarters(cells: pl.DataFrame, config: Phase3Config) -> None:
    """Todos los trimestres del periodo, en los dos segmentos: un hueco cambiaría la muestra sin avisar."""
    wanted = quarters_between(config.representative_from, config.validation.blocks[-1].end)  # fmt: skip
    for segment in SEGMENTS:
        present = set(cells.filter(pl.col("segment") == segment)["snapshot_date"])
        if missing := [d for d in wanted if d not in present]:
            shown = ", ".join(f"{d:%Y-%m}" for d in missing[:4])
            more = f" y {len(missing) - 4} más" if len(missing) > 4 else ""
            raise IndexDataError(f"faltan trimestres en {segment}: {shown}{more}")


# --- Estimación ----------------------------------------------------------------------------------------------------


def _cohorts(cells: pl.DataFrame, config: Phase3Config, specification: str) -> tuple[pl.DataFrame, list[str]]:  # fmt: skip
    """Añade la columna `cohort` (número de grupo) y devuelve las etiquetas, de la cosecha más antigua a la más nueva."""
    upper = config.cells.cohort_group_upper_years
    first_vintage = config.phase2.phase1.vintages_full[0]
    vintages = cells["vintage"].unique().sort().to_list()
    if specification == "cohort_pairs":
        names = [pair_label(v, upper, first_vintage) for v in vintages]
    else:
        names = [group_label(v, upper) for v in vintages]
    labels = list(dict.fromkeys(names))
    numbers = [labels.index(name) for name in names]
    cohort = pl.col("vintage").replace_strict(vintages, numbers, return_dtype=pl.Int32)
    return cells.with_columns(cohort=cohort), labels


def _indicator(days: Sequence[date], column: pl.Series) -> sparse.csr_array:
    position = {day: number for number, day in enumerate(days)}
    codes = np.array([position[day] for day in column], dtype=np.int64)
    rows = np.arange(len(codes))
    return sparse.csr_array((np.ones(len(codes)), (rows, codes)), shape=(len(codes), len(days)))  # fmt: skip


def _log_odds(cells: pl.DataFrame) -> np.ndarray:
    """El *offset*: el logit de la PD media de la celda."""
    expected, rows = cells["expected"].to_numpy(), cells["rows"].to_numpy()
    if not ((expected > 0) & (expected < rows)).all():
        raise IndexDataError("hay celdas con una PD esperada fuera de (0, 1)")
    return np.log(expected / (rows - expected))


def _fit_segment(
    cells: pl.DataFrame, config: Phase3Config, specification: str, segment: str
) -> tuple[list[dict], list[dict]]:
    factors = [("age", "age", age_labels(config))]
    if specification != "no_cohort":
        cells, labels = _cohorts(cells, config, specification)
        factors.append(("cohort", "cohort", labels))
    # Las celdas de §3: trimestre × edad × grupo de cosecha × tramo de PD.
    keys = ["snapshot_date", *(column for _, column, _ in factors), "pd_band"]
    cells = cells.group_by(keys, maintain_order=True).agg(pl.col(*MEASURES).sum()).sort(keys)  # fmt: skip
    left_out = pl.col("snapshot_date").is_in(excluded_quarters(config, specification))
    sample, excluded = cells.filter(~left_out), cells.filter(left_out)

    days = sample["snapshot_date"].unique().sort().to_list()
    columns = [_indicator(days, sample["snapshot_date"])]
    contrasts = []
    for name, column, labels in factors:
        levels = sample[column].unique().sort().to_numpy()
        if unseen := set(excluded[column]) - set(levels.tolist()):
            raise IndexDataError(
                f"{specification}, {segment}: {[labels[i] for i in sorted(unseen)]} solo aparece en los trimestres "
                "excluidos y no tiene efecto estimado"
            )
        codes = np.searchsorted(levels, sample[column].to_numpy())
        weights = np.bincount(codes, weights=sample["expected"].to_numpy())
        design, back = sum_to_zero(codes, weights)
        columns.append(design)
        contrasts.append(
            (name, column, [labels[i] for i in levels], levels, weights, back)
        )

    fit = fit_binomial(
        sample["defaults"].to_numpy(),
        sample["rows"].to_numpy(),
        _log_odds(sample),
        sparse.csr_array(sparse.hstack(columns)),
    )
    errors = np.sqrt(np.diag(fit.covariance))
    index = [
        {"snapshot_date": day, "z": fit.coefficients[i], "std_error": errors[i], "excluded": False}
        for i, day in enumerate(days)
    ]  # fmt: skip

    effects, position = [], len(days)
    fixed = np.zeros(excluded.height)  # edad y cosecha de las celdas excluidas
    for name, column, labels, levels, weights, back in contrasts:
        block = slice(position, position + back.shape[1])
        position = block.stop
        value = back @ fit.coefficients[block]
        variance = np.einsum("ij,jk,ik->i", back, fit.covariance[block, block], back)
        for label, v, var, share in zip(labels, value, variance, weights / weights.sum(), strict=True):  # fmt: skip
            effects.append(
                {"effect": name, "level": label, "value": v, "std_error": np.sqrt(max(var, 0.0)), "weight_share": share}
            )  # fmt: skip
        if excluded.height:
            fixed += value[np.searchsorted(levels, excluded[column].to_numpy())]

    if excluded.height:
        held = excluded["snapshot_date"].unique().sort().to_list()
        later = fit_binomial(
            excluded["defaults"].to_numpy(),
            excluded["rows"].to_numpy(),
            _log_odds(excluded) + fixed,
            _indicator(held, excluded["snapshot_date"]),
        )
        later_errors = np.sqrt(np.diag(later.covariance))
        index += [
            {"snapshot_date": day, "z": later.coefficients[i], "std_error": later_errors[i], "excluded": True}
            for i, day in enumerate(held)
        ]  # fmt: skip

    common = {"specification": specification, "segment": segment}
    index = sorted(index, key=lambda row: row["snapshot_date"])
    return [common | row for row in index], [common | row for row in effects]


def estimate(
    cells: pl.DataFrame, config: Phase3Config, specification: str
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Índice y efectos de una especificación, sobre celdas ya pasadas por `prepare`."""
    index, effects = [], []
    for segment in SEGMENTS:
        own = cells.filter(pl.col("segment") == segment)
        if own.is_empty():
            continue
        try:
            found = _fit_segment(own, config, specification, segment)
        except FitError as error:
            raise FitError(f"{specification}, {segment}: {error}") from None
        index += found[0]
        effects += found[1]
    return (
        pl.DataFrame(index, infer_schema_length=None),
        pl.DataFrame(effects, infer_schema_length=None),
    )


# --- Salidas -------------------------------------------------------------------------------------------------------


def _table(frame: pl.DataFrame, header: tuple[str, ...]) -> Table:
    def text(value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return round(value, DECIMALS)
        return value.isoformat() if isinstance(value, date) else value

    rows = [tuple(text(v) for v in row) for row in frame.select(header).iter_rows()]
    return Table(header, rows)


def age_figure(config: Phase3Config, effects: pl.DataFrame, path: Path) -> None:
    """La curva de antigüedad de la especificación principal, con ±1,96 errores (orientativos)."""
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(7.5, 4))
    labels = age_labels(config)
    for color, segment in zip(SERIES, SEGMENTS, strict=False):
        own = effects.filter(
            (pl.col("specification") == "main") & (pl.col("segment") == segment) & (pl.col("effect") == "age")
        )  # fmt: skip
        positions = [labels.index(level) for level in own["level"]]
        ax.errorbar(positions, own["value"], yerr=1.96 * own["std_error"].to_numpy(), marker="o", color=color,
                    capsize=3, label=segment)  # fmt: skip
    ax.axhline(0, linewidth=0.8, color="#888888")
    ax.set_xticks(range(len(labels)), labels)
    ax.set_xlabel("Antigüedad (años)")
    ax.set_ylabel("Efecto en logit (media ponderada 0)")
    ax.set_title("Efecto de la antigüedad, con el ciclo y la cosecha descontados")
    ax.legend()
    _save(fig, path)
    plt.close(fig)


def publish(
    config: Phase3Config,
    variant: str,
    index: pl.DataFrame,
    effects: pl.DataFrame,
    report_dir: Path,
) -> tuple[Path, ...]:
    """Escribe todas las salidas o ninguna."""
    files = {
        report_dir / f"index_by_quarter_{variant}.csv": partial(write_table, _table(index, INDEX_HEADER)),
        report_dir / f"age_cohort_effects_{variant}.csv": partial(write_table, _table(effects, EFFECTS_HEADER)),
    }  # fmt: skip
    if variant == "main":  # §8.2 da un solo nombre a la figura
        files[report_dir / "age_effects.png"] = partial(age_figure, config, effects)
    write_files(files)
    return tuple(files)


# --- Terminal ------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.satellite.index",
        description="Etapa 1 del satélite: índice del ciclo por segmento (SPEC_fase3 §3).",
    )
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument("--config", type=Path, default=Path("configs/phase3.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/satellite"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """0 publica; 1 las celdas no cumplen la spec; 2 falta una entrada. Con 1 y 2 no escribe nada."""
    args = _parse_args(argv)
    try:
        config = load_phase3_config(args.config)
        cells = prepare(read_cells(args.processed_dir, args.variant), config)
        check_quarters(cells, config)
        found = [estimate(cells, config, s) for s in SPECIFICATIONS[args.variant]]
        index = pl.concat([f[0] for f in found])
        effects = pl.concat([f[1] for f in found])
        files = publish(config, args.variant, index, effects, args.report_dir)
    except (ConfigError, MissingCellsError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except (IndexDataError, FitError) as error:
        print(f"Error en los datos: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(
            f"Error: no se pudo leer o escribir ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    print(f"Índice del ciclo ({args.variant}), trimestres por segmento:")
    for specification in SPECIFICATIONS[args.variant]:
        left_out = len(excluded_quarters(config, specification))
        total = index.filter(pl.col("specification") == specification)["snapshot_date"].n_unique()  # fmt: skip
        print(
            f"  {specification:<14}{total - left_out} estimados, {left_out} excluidos"
        )
    for path in files:
        print(f"  {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
