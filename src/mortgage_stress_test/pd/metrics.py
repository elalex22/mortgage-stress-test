"""Medidas de validación (docs/SPEC_fase2.md §7.1 y §7.2; decisiones 50 y 66).

**Todo se calcula con datos agrupados por PD.** La PD de una scorecard toma pocos valores distintos: uno por
combinación de tramos. Para el Gini, el KS, el O/E y el Brier basta saber cuántas filas y cuántos defaults hay en cada
valor, de menor a mayor riesgo. No es una aproximación: da lo mismo que recorrer las filas una a una, con mucha menos
memoria.

**Bootstrap por préstamos.** El error estándar del Gini mide cuánto cambiaría si la muestra fuera otra. Cada réplica
extrae préstamos con reemplazo, y cada uno entra con todas sus filas las veces que haya salido. Remuestrear filas
sueltas trataría los snapshots de un préstamo como si fueran préstamos distintos y daría un error demasiado pequeño.

Extraer un préstamo `w` veces equivale a multiplicar por `w` sus recuentos. Por eso no se copian filas: se guarda
cuántas filas tiene cada préstamo en cada celda (un valor de PD de una muestra, con o sin default) y cada réplica es un
producto de esa matriz, casi vacía, por el vector de pesos. Con los mismos pesos salen todas las muestras a la vez, y
la caída entre dos de ellas tiene en cuenta los préstamos que comparten.
"""

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix
from scipy.stats import beta

from mortgage_stress_test.pd.config import Band

GREEN, AMBER, RED = "verde", "ámbar", "rojo"
# Margen en los bordes del semáforo: 0,65 − 0,60 son 5,000000000000004 puntos en coma flotante.
EDGE = 1e-9
# Réplicas que se calculan a la vez: con ~1,3 millones de préstamos, cada una ocupa ~10 MB.
BATCH = 16
PERCENTILES = (2.5, 97.5)


# --- Medidas --------------------------------------------------------------------------------------------------------


def gini(rows: np.ndarray, events: np.ndarray):
    """`2·AUC − 1` con filas y defaults por valor de PD, de menor a mayor. Los empates cuentan la mitad. Con matrices,
    un Gini por columna. NaN si faltan defaults o no defaults."""
    others = rows - events
    below = np.cumsum(others, axis=0) - others
    concordant = np.sum(events * (below + others / 2), axis=0)
    pairs = events.sum(axis=0) * others.sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        result = 2 * np.divide(concordant, pairs) - 1
    return result if np.ndim(result) else float(result)


def ks(rows: np.ndarray, events: np.ndarray) -> float | None:
    """Máxima distancia entre las distribuciones acumuladas de los defaults y de los no defaults."""
    others = rows - events
    if events.sum() == 0 or others.sum() == 0:
        return None
    gap = np.cumsum(others) / others.sum() - np.cumsum(events) / events.sum()
    return float(np.max(np.abs(gap)))


def observed_expected(defaults: float, expected: float) -> float | None:
    """O/E: defaults observados entre la suma de PD. Más de 1, la PD se queda corta."""
    return float(defaults / expected) if expected > 0 else None


def brier(pds: np.ndarray, rows: np.ndarray, events: np.ndarray) -> float:
    """Media de `(PD − default)²`, con los datos agrupados por PD."""
    return float(np.sum(rows * pds**2 - 2 * pds * events + events) / np.sum(rows))


def jeffreys(defaults: float, rows: float, pd_value: float) -> float:
    """`P(tasa real ≤ PD)` con la distribución de Jeffreys, Beta(D + ½, N − D + ½). Cerca de 0, la PD se queda corta;
    cerca de 1, le sobra. Supone filas independientes, y aquí no lo son: solo informa."""
    return float(beta.cdf(pd_value, defaults + 0.5, rows - defaults + 0.5))


def light(value: float | None, band: Band) -> str | None:
    """Color del semáforo (§7.2). Los bordes pertenecen al color mejor. Sin valor, sin color."""
    if value is None or not np.isfinite(value):
        return None
    if value <= band.green + EDGE:
        return GREEN
    return AMBER if value <= band.amber + EDGE else RED


# --- Bootstrap ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class LoanCells:
    """Filas de cada préstamo en cada celda (matriz celdas × préstamos, casi toda ceros)."""

    matrix: csr_matrix

    @classmethod
    def build(
        cls, loan: np.ndarray, cell: np.ndarray, n_loans: int, n_cells: int
    ) -> "LoanCells":
        """`loan` y `cell` son la posición del préstamo y de la celda de cada fila. Las repetidas se suman."""
        ones = np.ones(len(loan))
        return cls(csr_matrix((ones, (cell, loan)), shape=(n_cells, n_loans)))

    def totals(self) -> np.ndarray:
        """Recuento de cada celda en la muestra original, como matriz de una columna."""
        return np.asarray(self.matrix.sum(axis=1)).reshape(-1, 1)


def loan_bootstrap(
    cells: LoanCells,
    statistic: Callable[[np.ndarray], np.ndarray],
    replicates: int,
    seed: int,
) -> np.ndarray:
    """Matriz medidas × réplicas. `statistic` recibe los recuentos (celdas × réplicas) y devuelve las medidas."""
    rng = np.random.default_rng(seed)
    n = cells.matrix.shape[1]
    results = []
    for start in range(0, replicates, BATCH):
        size = min(BATCH, replicates - start)
        weights = np.empty((n, size))
        for j in range(size):
            weights[:, j] = np.bincount(rng.integers(0, n, n), minlength=n)
        results.append(statistic(cells.matrix @ weights))
    return np.concatenate(results, axis=1)


def interval(
    replicates: np.ndarray,
) -> tuple[float | None, float | None, float | None]:
    """Error estándar e intervalo al 95 % (percentiles). Se ignoran las réplicas en las que la medida no existe (sin
    defaults); con menos de dos, None."""
    valid = replicates[np.isfinite(replicates)]
    if len(valid) < 2:
        return None, None, None
    low, high = np.percentile(valid, PERCENTILES)
    return float(valid.std(ddof=1)), float(low), float(high)
