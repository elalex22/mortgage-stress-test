"""Mínimos cuadrados e inferencia de la etapa 2 (docs/SPEC_fase3.md §4.2, decisión 82).

Los 86 trimestres no son 86 observaciones independientes: el índice de un trimestre se parece mucho al anterior. La fórmula
clásica del error estándar lo ignora y daría intervalos demasiado estrechos. Hay dos correcciones, y decide la más prudente:

- **Newey-West (HAC):** suma a la varianza la correlación entre trimestres separados hasta `L` posiciones, con un peso que
  baja en línea recta (núcleo de Bartlett). La distancia es de **calendario**: a los dos lados del hueco de la COVID hay
  trimestres que están lejos aunque vayan seguidos en la muestra. Equivale a rellenar el hueco con ceros.
- **Bootstrap por bloques:** repite la regresión miles de veces con trozos consecutivos de 8 trimestres elegidos al azar.
  No usa la misma fórmula, así que sirve de contraste.
"""

import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import t as student

from mortgage_stress_test.satellite.config import SatelliteConfig
from mortgage_stress_test.satellite.glm import FitError

CONFIDENCE = 0.95
TAIL = (1 - CONFIDENCE) / 2


@dataclass(frozen=True, slots=True)
class Interval:
    error: float
    low: float
    high: float

    @property
    def width(self) -> float:
        return self.high - self.low


@dataclass(frozen=True, slots=True)
class Estimate:
    terms: tuple[str, ...]
    coefficients: np.ndarray
    n: int
    decision_lag: int
    newey_west: dict[int, tuple[Interval, ...]]  # L -> un intervalo por término
    bootstrap: tuple[Interval, ...]

    def decision(self, position: int) -> tuple[Interval, str]:
        """El intervalo que decide: el más ancho entre Newey-West (`L` de decisión) y el bootstrap (§4.2)."""
        newey, boot = self.newey_west[self.decision_lag][position], self.bootstrap[position]  # fmt: skip
        if boot.width > newey.width:
            return boot, "bootstrap"
        return newey, "newey_west"

    def values(self) -> dict[str, float]:
        return dict(zip(self.terms, map(float, self.coefficients), strict=True))

    def lower_bounds(self) -> dict[str, float]:
        return {term: self.decision(i)[0].low for i, term in enumerate(self.terms)}


def ols(y: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Coeficientes y residuos, sin ponderar."""
    n, k = X.shape
    if n <= k or np.linalg.matrix_rank(X) < k:
        raise FitError(
            "la matriz de la regresión no tiene rango completo: faltan datos o sobran variables"
        )
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    return beta, y - X @ beta


def newey_west(
    X: np.ndarray, residuals: np.ndarray, quarters: np.ndarray, lag: int
) -> np.ndarray:
    """Matriz de varianzas HAC con la corrección de muestra pequeña `n/(n−k)`."""
    n, k = X.shape
    distance = np.abs(quarters[:, None] - quarters[None, :])
    weights = np.clip(1 - distance / (lag + 1), 0, None)
    scores = X * residuals[:, None]
    bread = np.linalg.inv(X.T @ X)
    return n / (n - k) * bread @ (scores.T @ weights @ scores) @ bread


def moving_blocks(quarters: np.ndarray, length: int) -> list[np.ndarray]:
    """Las posiciones de todos los bloques de `length` trimestres seguidos; ninguno cruza un hueco (§12, P2).

    `quarters` va ordenado. Un tramo más corto que el bloque entra entero (no ocurre con la muestra real).
    """
    positions = np.arange(len(quarters))
    runs = np.split(positions, np.flatnonzero(np.diff(quarters) != 1) + 1)
    return [
        run[start : start + length]
        for run in runs
        for start in range(max(len(run) - length, 0) + 1)
    ]


def block_bootstrap(
    y: np.ndarray,
    X: np.ndarray,
    quarters: np.ndarray,
    length: int,
    replicates: int,
    seed: int,
) -> np.ndarray:
    """Coeficientes de cada réplica (réplicas × k). Se sortean bloques hasta juntar `n` trimestres y se recorta."""
    blocks = moving_blocks(quarters, length)
    rng = np.random.default_rng(seed)
    n = len(y)
    enough = math.ceil(n / min(len(b) for b in blocks))
    draws = np.empty((replicates, X.shape[1]))
    for replicate, chosen in enumerate(
        rng.integers(len(blocks), size=(replicates, enough))
    ):
        rows = np.concatenate([blocks[i] for i in chosen])[:n]
        draws[replicate] = np.linalg.lstsq(X[rows], y[rows], rcond=None)[0]
    return draws


def estimate(
    y: np.ndarray,
    X: np.ndarray,
    quarters: np.ndarray,
    terms: tuple[str, ...],
    config: SatelliteConfig,
) -> Estimate:
    """La regresión con sus dos familias de intervalos."""
    beta, residuals = ols(y, X)
    n, k = X.shape
    critical = student.ppf(1 - TAIL, n - k)  # §12, P1

    def with_t(lag: int) -> tuple[Interval, ...]:
        errors = np.sqrt(np.clip(np.diag(newey_west(X, residuals, quarters, lag)), 0, None))  # fmt: skip
        return tuple(
            Interval(float(e), float(b - critical * e), float(b + critical * e))
            for b, e in zip(beta, errors, strict=True)
        )

    draws = block_bootstrap(y, X, quarters, config.block_quarters, config.replicates, config.seed)  # fmt: skip
    low, high = np.percentile(draws, [100 * TAIL, 100 * (1 - TAIL)], axis=0)
    lags = (config.newey_west_lag, *config.newey_west_report)
    return Estimate(
        terms=terms,
        coefficients=beta,
        n=n,
        decision_lag=config.newey_west_lag,
        newey_west={lag: with_t(lag) for lag in lags},
        bootstrap=tuple(
            Interval(float(e), float(a), float(b))
            for e, a, b in zip(draws.std(axis=0, ddof=1), low, high, strict=True)
        ),
    )
