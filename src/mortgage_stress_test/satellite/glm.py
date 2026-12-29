"""Binomial con *offset* sobre celdas agrupadas, por IRLS y con matriz dispersa (docs/SPEC_fase3.md §3).

El modelo es `defaults ~ Binomial(filas, p)` con `logit(p) = offset + X·β`. El *offset* es fijo, sin coeficiente: el modelo
solo explica lo que la PD no explica.

**Por qué no `statsmodels`.** Haría falta la matriz densa. La etapa 1 cabría, pero el panel por estado (§5) tiene millones de
celdas y más de cien columnas. Aquí la matriz es dispersa (cada celda toca su trimestre y sus efectos) y solo se forma densa
la matriz de información, que es pequeña. Un test comprueba que da lo mismo que `statsmodels`.
"""

from dataclasses import dataclass

import numpy as np
from scipy import sparse
from scipy.special import expit

RANK_TOLERANCE = (
    1e-10  # menor autovalor de la matriz de información normalizada, respecto al mayor
)
STEP_TOLERANCE = 1e-8  # en logit: el ajuste para cuando ningún coeficiente se mueve más
MAX_ITERATIONS = 100
MAX_HALVINGS = 30


class FitError(ValueError):
    """La matriz no identifica los coeficientes o el ajuste no converge: no se publica nada (código 1)."""


@dataclass(frozen=True, slots=True)
class BinomialFit:
    coefficients: np.ndarray
    covariance: (
        np.ndarray
    )  # la del modelo: orientativa, las filas de un préstamo se repiten (§3)


def sum_to_zero(
    codes: np.ndarray, weights: np.ndarray
) -> tuple[sparse.csr_array, np.ndarray]:
    """Columnas de un factor cuyos efectos tienen media ponderada cero: `Σ w_k · efecto_k = 0`.

    `codes` es el nivel de cada celda (0 … K−1) y `weights`, el peso de cada nivel. Devuelve el diseño (n × K−1) y la matriz
    `back` (K × K−1) que convierte los coeficientes en los K efectos. El nivel que se despeja es el de más peso, para que
    los cocientes `w_k / w_ref` no pasen de 1.
    """
    weights = np.asarray(weights, dtype=float)
    levels = len(weights)
    if not (weights > 0).all():
        raise FitError(
            "la matriz de diseño no tiene rango completo: hay un nivel sin peso"
        )
    reference = int(np.argmax(weights))
    free = [k for k in range(levels) if k != reference]
    back = np.zeros((levels, levels - 1))
    back[free, range(levels - 1)] = 1.0
    back[reference, :] = -weights[free] / weights[reference]
    rows = np.arange(len(codes))
    indicator = sparse.csr_array(
        (np.ones(len(codes)), (rows, codes)), shape=(len(codes), levels)
    )
    return sparse.csr_array(indicator @ sparse.csr_array(back)), back


def _information(design: sparse.csr_array, weights: np.ndarray) -> np.ndarray:
    """`Xᵀ W X`, densa: tiene el tamaño del número de coeficientes."""
    return (design.T @ (sparse.diags_array(weights) @ design)).toarray()


def _check_rank(design: sparse.csr_array, trials: np.ndarray) -> None:
    gram = _information(design, trials)
    scale = np.sqrt(np.diag(gram))
    if not (scale > 0).all():
        raise FitError(
            "la matriz de diseño no tiene rango completo: hay una columna vacía"
        )
    eigenvalues = np.linalg.eigvalsh(gram / np.outer(scale, scale))
    if eigenvalues[0] <= RANK_TOLERANCE * eigenvalues[-1]:
        raise FitError(
            "la matriz de diseño no tiene rango completo: los efectos no se pueden separar"
        )


def fit_binomial(
    successes: np.ndarray,
    trials: np.ndarray,
    offset: np.ndarray,
    design: sparse.csr_array,
) -> BinomialFit:
    """Máxima verosimilitud por mínimos cuadrados reponderados (Newton, con el paso a la mitad si empeora)."""
    design = sparse.csr_array(design)
    _check_rank(design, trials)

    def log_likelihood(eta: np.ndarray) -> float:
        return float(successes @ eta - trials @ np.logaddexp(0.0, eta))

    beta = np.zeros(design.shape[1])
    eta = np.array(offset, dtype=float)
    current = log_likelihood(eta)
    for _ in range(MAX_ITERATIONS):
        p = expit(eta)
        information = _information(design, trials * p * (1 - p))
        try:
            step = np.linalg.solve(information, design.T @ (successes - trials * p))
        except np.linalg.LinAlgError:
            break
        if not np.isfinite(step).all():
            break
        for halving in range(MAX_HALVINGS):
            candidate = beta + step * 0.5**halving
            candidate_eta = offset + design @ candidate
            value = log_likelihood(candidate_eta)
            if value >= current - 1e-12 * abs(current):  # margen de coma flotante
                break
        else:
            break
        beta, eta, current = candidate, candidate_eta, value
        if np.abs(step).max() < STEP_TOLERANCE:
            p = expit(eta)
            covariance = np.linalg.inv(_information(design, trials * p * (1 - p)))
            return BinomialFit(beta, covariance)
    raise FitError(
        "el ajuste no converge: algún efecto tiende a infinito (un nivel sin ningún default, por ejemplo)"
    )


def clustered_covariance(
    design: sparse.csr_array,
    residuals: np.ndarray,
    groups: np.ndarray,
    bread: np.ndarray,
) -> np.ndarray:
    """Varianzas agrupadas (el «sándwich»), con la corrección `G/(G−1)`.

    Las celdas de un mismo grupo (un estado) pueden equivocarse juntas trimestre tras trimestre. `residuals` es
    `defaults − filas·p` y `bread`, la covarianza del modelo.
    """
    _, codes = np.unique(groups, return_inverse=True)
    count = int(codes.max()) + 1
    members = sparse.csr_array(
        (np.ones(len(codes)), (np.arange(len(codes)), codes)), shape=(len(codes), count)
    )
    scores = (members.T @ (sparse.diags_array(residuals) @ design)).toarray()
    return count / (count - 1) * bread @ (scores.T @ scores) @ bread
