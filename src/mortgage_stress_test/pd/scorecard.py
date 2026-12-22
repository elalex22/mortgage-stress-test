"""Scorecard logística de un segmento (docs/SPEC_fase2.md §5.1 y §6.2; decisiones 46, 47, 49, 60, 62 y 63).

**Modelo.** Logit del default sobre los WoE de las variables que eligió el forward, con intercepto:

    ln(PD / (1 − PD)) = β0 + Σ βj · WoEj          βj < 0: un WoE alto es un tramo seguro

Con intercepto, la máxima verosimilitud iguala la PD media del train a su tasa observada (K01): la PD queda anclada a
la media del ciclo 2002-2018 y no se recalibra (§6.1).

**Errores estándar agrupados por préstamo.** Un préstamo aparece en muchos snapshots, y los de un mismo año comparten el
default. Tratar esas filas como independientes es contar varias veces la misma información: los errores salen
demasiado pequeños. La agrupación suma primero las contribuciones de cada préstamo y mide la dispersión ENTRE
préstamos. No cambia los coeficientes, solo su precisión. Se publican los dos para que se vea la diferencia.

**Qué bloquea y qué no.** Un coeficiente con el signo incorrecto, un VIF ≥ `max_vif` o un ajuste que no converge son
un error. Un p-valor > 0,05 es un hallazgo y la variable se queda (decisión 62): manda el Gini fuera de tiempo.

**Puntos** (solo presentación):

    factor = pdo / ln 2,   offset = base_points − factor · ln(base_odds),   score = offset − factor · ln(odds de default)

Cada tramo recibe `−factor · (βj · WoEj + β0/k) + offset/k`, con k variables; la suma es exactamente el score.
"""

import json
import math
import warnings
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import polars as pl
import statsmodels
import statsmodels.api as sm
from statsmodels.tools.sm_exceptions import ConvergenceWarning

from mortgage_stress_test.data.disclosure import Cell, mask
from mortgage_stress_test.pd.binning import (
    LOAN,
    TARGET,
    Bin,
    SegmentBinning,
    VariableBinning,
)
from mortgage_stress_test.pd.config import Phase2Config, PointsConfig
from mortgage_stress_test.pd.filters import vif

STATSMODELS_VERSION = statsmodels.__version__
MAX_ITER = 100
SIGNIFICANCE = 0.05  # solo decide si hay un hallazgo (decisión 62), no la selección
JSON_DECIMALS = 12  # precisión de sobra para puntuar, y estable frente al último bit


class ScorecardError(ValueError):
    """La scorecard no cumple la spec. El mensaje nombra segmento y variables, nunca datos de préstamos."""


@dataclass(frozen=True, slots=True)
class Coefficient:
    """Un coeficiente. `std_error`, z, p-valor e intervalo al 95 % son los agrupados por préstamo;
    `std_error_naive` es el que saldría si todas las filas fueran independientes. `vif` es None en el intercepto."""

    name: str
    coefficient: float
    std_error: float
    std_error_naive: float
    z: float
    p_value: float
    ci_low: float
    ci_high: float
    vif: float | None = None


@dataclass(frozen=True, slots=True)
class Scorecard:
    """`binning` tiene solo las variables del modelo, en el orden en que entraron."""

    segment: str
    intercept: Coefficient
    coefficients: tuple[Coefficient, ...]
    binning: SegmentBinning
    points: PointsConfig
    master_scale: tuple[float, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.coefficients)

    def log_odds(self, frame: pl.DataFrame) -> np.ndarray:
        """`ln(PD / (1 − PD))` de cada fila."""
        beta = np.array([c.coefficient for c in self.coefficients])
        return (
            self.intercept.coefficient
            + self.binning.woe_matrix(frame, self.names) @ beta
        )

    def predict(self, frame: pl.DataFrame) -> np.ndarray:
        """PD a 12 meses de cada fila."""
        return 1 / (1 + np.exp(-self.log_odds(frame)))

    @property
    def neutral_points(self) -> float:
        """Puntos de una variable con WoE 0: Relief Refinance en el DTI o un valor no visto al ajustar."""
        return float(score_points(self.intercept.coefficient, self.points)) / len(
            self.coefficients
        )

    def bin_points(self, name: str) -> tuple[float, ...]:
        """Puntos de cada tramo de una variable, en el orden de `binning`."""
        beta = next(c.coefficient for c in self.coefficients if c.name == name)
        factor = _factor(self.points)
        return tuple(
            self.neutral_points - factor * beta * b.woe
            for b in self.binning.variables[name].bins
        )

    @property
    def findings(self) -> list[str]:
        return [
            f"{c.name}: no significativa (p = {c.p_value:.3f} > {SIGNIFICANCE}, errores agrupados por préstamo). Se "
            "mantiene porque la eligió el Gini fuera de tiempo (decisión 62)"
            for c in self.coefficients
            if c.p_value > SIGNIFICANCE
        ]


# --- Puntos y escala ------------------------------------------------------------------------------------------------


def columns_needed(cards: Mapping[str, Scorecard], segment: str) -> list[str]:
    """Columnas de la tabla de variables que hacen falta para puntuar un segmento."""
    variables = cards[segment].binning.variables
    flags = [v.neutral_flag for v in variables.values() if v.neutral_flag]
    return list(dict.fromkeys([*variables, *flags]))


def _factor(points: PointsConfig) -> float:
    return points.pdo / math.log(2)


def score_points(log_odds, points: PointsConfig):
    """Score de unos `ln(odds de default)`: `base_points` a `base_odds`:1 y `pdo` más cada vez que los odds de no
    impagar se doblan."""
    factor = _factor(points)
    return points.base_points - factor * math.log(points.base_odds) - factor * log_odds


def grade(pd_values: np.ndarray, master_scale: Sequence[float]) -> np.ndarray:
    """Grado (desde 1) de cada PD. Los intervalos son `(límite anterior, límite]`."""
    return np.searchsorted(np.asarray(master_scale), pd_values, side="left") + 1


# --- Ajuste ---------------------------------------------------------------------------------------------------------


def fit_scorecard(
    binning: SegmentBinning,
    frame: pl.DataFrame,
    names: Sequence[str],
    config: Phase2Config,
) -> Scorecard:
    """Ajusta el logit final con las filas `train` del desarrollo y los tramos definitivos de `binning`."""
    segment = binning.segment
    woe = binning.woe_matrix(frame, names)
    y = frame[TARGET].cast(pl.Int64).to_numpy()
    vifs = vif(woe)
    limit = config.selection.max_vif
    if high := [
        f"{n} ({v:.2f})" for n, v in zip(names, vifs, strict=True) if not v < limit
    ]:
        raise ScorecardError(f"{segment}: VIF >= {limit:g} en {', '.join(high)}")

    model = sm.Logit(y, np.column_stack([np.ones(len(y)), woe]))
    loans = (
        frame.select(pl.col(LOAN).rank("dense").cast(pl.Int64)).to_series().to_numpy()
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)  # se comprueba abajo
        naive = model.fit(disp=0, maxiter=MAX_ITER)
        if not naive.mle_retvals["converged"]:
            raise ScorecardError(f"{segment}: el logit no converge")
        # Mismos coeficientes: parte de la solución y solo cambia la matriz de covarianzas.
        clustered = model.fit(
            disp=0,
            maxiter=MAX_ITER,
            start_params=naive.params,
            cov_type="cluster",
            cov_kwds={"groups": loans},
        )
    if wrong := [
        n for n, b in zip(names, clustered.params[1:], strict=True) if not b < 0
    ]:
        raise ScorecardError(
            f"{segment}: coeficiente con signo incorrecto en {', '.join(wrong)}"
        )

    interval = clustered.conf_int(alpha=0.05)
    coefficients = [
        Coefficient(
            name=name,
            coefficient=float(clustered.params[i]),
            std_error=float(clustered.bse[i]),
            std_error_naive=float(naive.bse[i]),
            z=float(clustered.tvalues[i]),
            p_value=float(clustered.pvalues[i]),
            ci_low=float(interval[i][0]),
            ci_high=float(interval[i][1]),
            vif=None if i == 0 else float(vifs[i - 1]),
        )
        for i, name in enumerate(("intercept", *names))
    ]
    return Scorecard(
        segment,
        coefficients[0],
        tuple(coefficients[1:]),
        replace(binning, variables={n: binning.variables[n] for n in names}),
        config.scorecard_points,
        config.master_scale,
    )


# --- JSON -----------------------------------------------------------------------------------------------------------


def _number(value: float | None) -> float | None:
    return None if value is None else round(float(value), JSON_DECIMALS) + 0.0


def _coefficient_dict(c: Coefficient) -> dict:
    return {
        "coefficient": _number(c.coefficient),
        "std_error_clustered": _number(c.std_error),
        "std_error_naive": _number(c.std_error_naive),
        "z": _number(c.z),
        "p_value": _number(c.p_value),
        "ci95": [_number(c.ci_low), _number(c.ci_high)],
    }


def scorecard_dict(
    card: Scorecard, mode: str, hidden: Mapping[str, Collection[int]] | None = None
) -> dict:
    """Contenido de `scorecard_{segment}.json`. `hidden` son los tramos (variable → posiciones) cuyo WoE y puntos no se
    publican porque el CSV del binning oculta sus recuentos: con el WoE se podrían despejar. Sin `hidden` es la
    versión completa de `models/`. Los recuentos por tramo están en el CSV, no aquí."""
    hidden = hidden or {}
    b = card.binning
    variables = []
    for c in card.coefficients:
        vb = b.variables[c.name]
        secret = set(hidden.get(c.name, ()))
        variables.append(
            {
                "name": c.name,
                "kind": vb.kind,
                "trend": vb.trend,
                **_coefficient_dict(c),
                "vif": _number(c.vif),
                "splits": list(vb.splits),
                "groups": [list(g) for g in vb.groups],
                "missing_in": vb.missing_in,
                "neutral_flag": vb.neutral_flag,
                "bins": [
                    {
                        "label": bin_.label,
                        "kind": bin_.kind,
                        "woe": None if i in secret else _number(bin_.woe),
                        "points": None if i in secret else _number(points),
                        "hidden": i in secret,
                    }
                    for i, (bin_, points) in enumerate(
                        zip(vb.bins, card.bin_points(c.name), strict=True)
                    )
                ],
            }
        )
    return {
        "segment": card.segment,
        "mode": mode,
        "woe_convention": "ln(% no eventos / % eventos)",
        "sample": {
            "rows": mask(Cell(b.rows, b.loans)),
            "loans": mask(Cell(b.loans, b.loans)),
            "defaults": mask(Cell(b.events, b.event_loans)),
        },
        "statsmodels": STATSMODELS_VERSION,
        "intercept": _coefficient_dict(card.intercept),
        "variables": variables,
        "points": {
            "base_points": card.points.base_points,
            "base_odds": card.points.base_odds,
            "pdo": card.points.pdo,
            "neutral_points": _number(card.neutral_points),
        },
        "master_scale": [
            {"grade": i, "pd_upper": limit}
            for i, limit in enumerate(card.master_scale, start=1)
        ],
    }


def _read_coefficient(name: str, block: Mapping, vif_value: float | None = None):
    low, high = block["ci95"]
    return Coefficient(
        name=name,
        coefficient=float(block["coefficient"]),
        std_error=block["std_error_clustered"],
        std_error_naive=block["std_error_naive"],
        z=block["z"],
        p_value=block["p_value"],
        ci_low=low,
        ci_high=high,
        vif=vif_value,
    )


def _read_variable(block: Mapping) -> VariableBinning:
    if any(b["hidden"] or b["woe"] is None for b in block["bins"]):
        raise ValueError(
            f"{block['name']} tiene tramos ocultos: usa la scorecard completa de models/"
        )
    return VariableBinning(
        name=block["name"],
        kind=block["kind"],
        trend=block["trend"],
        # El JSON no lleva recuentos por tramo (están en binning_{segment}.csv) y para puntuar no hacen falta.
        bins=tuple(
            Bin(b["label"], b["kind"], 0, 0, 0, float(b["woe"]), 0.0)
            for b in block["bins"]
        ),
        splits=tuple(block["splits"]),
        groups=tuple(tuple(g) for g in block["groups"]),
        neutral_flag=block["neutral_flag"],
        missing_in=block["missing_in"],
    )


def read_scorecard(path: Path) -> tuple[Scorecard, str]:
    """Scorecard guardada por `scorecard_dict` sin tramos ocultos (la de `models/`) y el modo con el que se ajustó. Da la
    misma PD que la original (a 1e-9: los números se guardan con `JSON_DECIMALS` decimales)."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        blocks = content["variables"]
        points = content["points"]
        card = Scorecard(
            segment=content["segment"],
            intercept=_read_coefficient("intercept", content["intercept"]),
            coefficients=tuple(
                _read_coefficient(b["name"], b, b["vif"]) for b in blocks
            ),
            binning=SegmentBinning(
                content["segment"],
                0,
                0,
                0,
                {b["name"]: _read_variable(b) for b in blocks},
            ),
            points=PointsConfig(
                points["base_points"], points["base_odds"], points["pdo"]
            ),
            master_scale=tuple(g["pd_upper"] for g in content["master_scale"]),
        )
        return card, content["mode"]
    except (ValueError, KeyError, TypeError) as error:
        raise ScorecardError(
            f"{path.name} no es una scorecard completa ({type(error).__name__}: {error})"
        ) from None
