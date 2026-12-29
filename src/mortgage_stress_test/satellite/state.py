"""Contraste por estado (docs/SPEC_fase3.md §5, decisión 80).

El modelo nacional sale casi entero de **una** crisis. Entre 2007 y 2011 los estados la vivieron de formas muy distintas, así
que comparar estados es una de las pocas maneras de tener más evidencia. Solo se mira si los coeficientes tienen el mismo
signo y un tamaño parecido: **no decide nada**.

Por segmento, un binomial sobre `oe_cells_state` con el *offset* `logit(PD)` más los efectos de edad y cosecha de la etapa 1,
fijos:

    logit(p) = offset + efecto de estado [+ efecto de trimestre] + β·(paro y precios del estado)

- **`state`:** solo efectos de estado; comparable con la regresión nacional.
- **`state_quarter`:** además, un efecto por trimestre, que se lleva todo lo común al país. β sale solo de las diferencias
  entre estados en un mismo trimestre.

Usa las mismas tres variables que el principal y los mismos trimestres que la etapa 2: sin la COVID ni las filas en ayuda
(§12, P20). Los errores se agrupan por estado.
"""

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl
from scipy import sparse
from scipy.special import expit
from scipy.stats import t as student

from mortgage_stress_test.data.target import PARQUET_NAME
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.pd.score import STATE_CELLS
from mortgage_stress_test.satellite.cohorts import group_label
from mortgage_stress_test.satellite.config import Phase3Config
from mortgage_stress_test.satellite.glm import (
    FitError,
    clustered_covariance,
    fit_binomial,
)
from mortgage_stress_test.satellite.index import age_labels, excluded_quarters
from mortgage_stress_test.satellite.macro import load_state_series, macro_variables

VARIANT = "main"
VERSIONS = ("state", "state_quarter")
EFFECTS_FILE = f"age_cohort_effects_{VARIANT}.csv"
CELL_COLUMNS = (
    "property_state", "snapshot_date", "segment", "age_year", "vintage", "pd_band", "in_forbearance", "rows",
    "defaults", "expected",
)  # fmt: skip
CELL_KEYS = ("segment", "property_state", "snapshot_date", "age", "cohort", "pd_band")
MEASURES = ("rows", "defaults", "expected")


class StateDataError(ValueError):
    """Las celdas, los efectos o las series estatales no encajan (código 1)."""


class MissingStateInputError(FileNotFoundError):
    """Faltan las celdas estatales o los efectos de la etapa 1 (código 2)."""


@dataclass(frozen=True, slots=True)
class StateInputs:
    cells: pl.DataFrame  # CELL_KEYS y MEASURES
    variables: pl.DataFrame  # property_state, qidx y las variables del principal
    effects: dict[
        tuple[str, str], dict[str, float]
    ]  # (segmento, "age" o "cohort") -> nivel -> efecto


def _read_cells(path: Path, config: Phase3Config) -> pl.DataFrame:
    """Las celdas de la muestra de la etapa 2, con la antigüedad y la cosecha ya en grupos."""
    age = pl.col("age_year")
    group = pl.coalesce(
        pl.when(age.is_between(low, high)).then(pl.lit(number))
        for number, (low, high) in enumerate(config.index.age_groups)
    )
    # El número de grupo es cuántos cortes deja atrás la cosecha.
    cohort = pl.sum_horizontal((pl.col("vintage") > upper).cast(pl.Int32) for upper in config.cells.cohort_group_upper_years)  # fmt: skip
    return (
        pl.read_parquet(path, columns=list(CELL_COLUMNS))
        .filter(
            pl.col("property_state").is_in(list(config.phase2.features.classified_states)),  # sin territorios
            pl.col("snapshot_date").is_between(config.representative_from, config.validation.blocks[-1].end),
            ~pl.col("snapshot_date").is_in(excluded_quarters(config, "main")),
            ~pl.col("in_forbearance").fill_null(False),
        )
        .with_columns(age=group, cohort=cohort)
        .group_by(CELL_KEYS, maintain_order=True)
        .agg(pl.col(*MEASURES).cast(pl.Float64).sum())
        .sort(CELL_KEYS)
    )  # fmt: skip


def _read_effects(path: Path) -> dict[tuple[str, str], dict[str, float]]:
    effects: dict[tuple[str, str], dict[str, float]] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["specification"] == "main":
                effects.setdefault((row["segment"], row["effect"]), {})[row["level"]] = float(row["value"])  # fmt: skip
    return effects


def load_state_inputs(
    config: Phase3Config, processed_dir: Path, external_dir: Path, report_dir: Path
) -> StateInputs:
    cells = processed_dir / STATE_CELLS / f"variant={VARIANT}" / PARQUET_NAME
    effects = report_dir / EFFECTS_FILE
    for path, command in ((cells, "pd.score"), (effects, "satellite.index")):
        if not path.is_file():
            raise MissingStateInputError(
                f"No existe {path}: ejecuta antes uv run python -m mortgage_stress_test.{command} --variant {VARIANT}"
            )
    variables = macro_variables(load_state_series(config, external_dir), config.satellite.window)  # fmt: skip
    return StateInputs(
        cells=_read_cells(cells, config),
        variables=variables.rename({"geo": "property_state"}),
        effects=_read_effects(effects),
    )


def _effect_of(inputs: StateInputs, segment: str, effect: str, labels: list[str], numbers: np.ndarray) -> np.ndarray:  # fmt: skip
    known = inputs.effects.get((segment, effect), {})
    present = np.unique(numbers)
    if missing := [labels[i] for i in present if labels[i] not in known]:
        raise StateDataError(
            f"{segment}: la etapa 1 no tiene efecto de {effect} para {missing}: vuelve a ejecutar satellite.index"
        )
    values = np.array([known.get(label, np.nan) for label in labels])
    return values[numbers]


def _indicator(codes: np.ndarray, count: int) -> sparse.csr_array:
    rows = np.arange(len(codes))
    return sparse.csr_array((np.ones(len(codes)), (rows, codes)), shape=(len(codes), count))  # fmt: skip


def state_contrast(config: Phase3Config, inputs: StateInputs) -> list[dict]:
    """Un coeficiente por segmento, variable y versión, con su intervalo agrupado por estado."""
    variables = list(config.satellite.variables)
    upper = config.cells.cohort_group_upper_years
    cohort_labels = [group_label(u, upper) for u in upper] + [group_label(upper[-1] + 1, upper)]  # fmt: skip
    day = pl.col("snapshot_date")
    rows = []
    for segment in SEGMENTS:
        cells = inputs.cells.filter(pl.col("segment") == segment).with_columns(
            qidx=(day.dt.year() * 4 + (day.dt.month() - 1) // 3).cast(pl.Int32)
        )
        if cells.is_empty():
            raise StateDataError(f"no hay celdas estatales de {segment}")
        cells = cells.join(inputs.variables, on=["property_state", "qidx"], how="left", maintain_order="left")  # fmt: skip
        if cells.select(pl.any_horizontal(pl.col(v).is_null() for v in variables).any()).item():  # fmt: skip
            raise StateDataError(
                f"{segment}: faltan variables de algún estado y trimestre"
            )
        expected, n = cells["expected"].to_numpy(), cells["rows"].to_numpy()
        if not ((expected > 0) & (expected < n)).all():
            raise StateDataError(
                f"{segment}: hay celdas con una PD esperada fuera de (0, 1)"
            )
        offset = (
            np.log(expected / (n - expected))
            + _effect_of(
                inputs, segment, "age", age_labels(config), cells["age"].to_numpy()
            )
            + _effect_of(
                inputs, segment, "cohort", cohort_labels, cells["cohort"].to_numpy()
            )
        )
        states, state = np.unique(cells["property_state"].to_numpy(), return_inverse=True)  # fmt: skip
        quarters, quarter = np.unique(cells["qidx"].to_numpy(), return_inverse=True)
        macro = sparse.csr_array(cells.select(variables).to_numpy())
        defaults = cells["defaults"].to_numpy()
        critical = student.ppf(0.975, len(states) - 1)
        for version in VERSIONS:
            blocks = [_indicator(state, len(states))]
            if (
                version == "state_quarter"
            ):  # sin el primero: lo recogen los efectos de estado
                blocks.append(_indicator(quarter, len(quarters))[:, 1:])
            design = sparse.csr_array(sparse.hstack([*blocks, macro]))
            try:
                fit = fit_binomial(defaults, n, offset, design)
            except FitError as error:
                raise FitError(
                    f"contraste por estado, {segment}, {version}: {error}"
                ) from None
            residuals = defaults - n * expit(offset + design @ fit.coefficients)
            covariance = clustered_covariance(design, residuals, state, fit.covariance)
            position = design.shape[1] - len(variables)
            for i, term in enumerate(variables):
                value = float(fit.coefficients[position + i])
                error = float(np.sqrt(covariance[position + i, position + i]))
                rows.append(
                    {"segment": segment, "term": term, "version": version, "coefficient": value,
                     "std_error": error, "low": value - critical * error, "high": value + critical * error}
                )  # fmt: skip
    return rows
