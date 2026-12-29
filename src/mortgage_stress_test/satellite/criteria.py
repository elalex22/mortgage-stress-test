"""Criterios de aceptación, pruebas de uso y repliegue (docs/SPEC_fase3.md §6, decisiones 90 a 93).

Todo se fijó antes de estimar. Son funciones puras: reciben números y devuelven comprobaciones, sin leer ni escribir nada.

- **C1 y C2** miran los coeficientes: el paro tiene que empujar el impago hacia arriba; el precio, como ya actúa en la PD a
  través del LTV, solo suspende si es significativamente positivo.
- **U1, U2 y U3** miran si el modelo sirve: predice periodos que no ha visto, recoge el tamaño de la crisis y ordena bien
  los escenarios.
- El **repliegue** está escrito de antemano: quitar el precio y, si no basta, usar la senda observada en 2007-2011.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from mortgage_stress_test.pd.config import SEGMENTS, Period
from mortgage_stress_test.satellite.config import ValidationConfig
from mortgage_stress_test.satellite.inference import ols
from mortgage_stress_test.satellite.macro import quarter_of

UNEMPLOYMENT = ("unemp_level", "unemp_change")
PRICE = "hpi_growth"


@dataclass(frozen=True, slots=True)
class Check:
    criterion: str  # C1, C2, U1, U2 o U3
    check: str
    value: float
    limit: float
    passed: bool


@dataclass(frozen=True, slots=True)
class BlockResult:
    block: Period
    crisis: bool
    train_quarters: int
    test_quarters: int
    model_error: float
    reference_error: float


def coefficient_checks(
    values: Mapping[str, float], lows: Mapping[str, float]
) -> list[Check]:
    """C1 y C2 (§6.1). `lows` es el límite inferior del intervalo que decide."""
    present = [term for term in UNEMPLOYMENT if term in values]
    checks = [
        Check("C1", f"sign_{term}", values[term], 0.0, values[term] > 0)
        for term in present
    ]
    best = max(lows[term] for term in present)
    checks.append(Check("C1", "best_interval_low", best, 0.0, best > 0))
    if PRICE in values:
        low = lows[PRICE]
        checks.append(Check("C2", "price_interval_low", low, 0.0, low <= 0))
    return checks


def _within(quarters: np.ndarray, period: Period) -> np.ndarray:
    return (quarters >= quarter_of(period.start)) & (quarters <= quarter_of(period.end))


def training_mask(
    quarters: np.ndarray, first: int, last: int, purge: int
) -> np.ndarray:
    """Los trimestres que quedan para estimar al dejar fuera un bloque: ni el bloque ni los `purge` de cada lado.

    La purga se cuenta en trimestres de calendario (§12, P9): las ventanas macro de los vecinos pisan el bloque.
    """
    return (quarters < first - purge) | (quarters > last + purge)


def block_validation(
    quarters: np.ndarray, z: np.ndarray, X: np.ndarray, config: ValidationConfig
) -> tuple[list[BlockResult], np.ndarray]:
    """U1: predice cada bloque sin haberlo visto. Devuelve también la predicción de todo el periodo sin la crisis."""
    results, without_crisis = [], None
    for number, block in enumerate(config.blocks):
        held = _within(quarters, block)
        train = training_mask(quarters, quarter_of(block.start), quarter_of(block.end), config.purge_quarters)  # fmt: skip
        beta, _ = ols(z[train], X[train])
        results.append(
            BlockResult(
                block=block,
                crisis=number == config.crisis_block,
                train_quarters=int(train.sum()),
                test_quarters=int(held.sum()),
                model_error=float(np.abs(z[held] - X[held] @ beta).mean()),
                reference_error=float(np.abs(z[held] - z[train].mean()).mean()),
            )
        )
        if number == config.crisis_block:
            without_crisis = X @ beta
    return results, without_crisis


def use_tests(
    quarters: np.ndarray,
    z: np.ndarray,
    X: np.ndarray,
    scenarios: Mapping[str, np.ndarray],
    config: ValidationConfig,
) -> tuple[list[Check], list[BlockResult]]:
    """U1, U2 y U3 (§6.2). `scenarios` son las matrices de `baseline` y `severely_adverse`, con las mismas columnas."""
    blocks, without_crisis = block_validation(quarters, z, X, config)
    base, peak = _within(quarters, config.rise_base), _within(quarters, config.rise_peak)  # fmt: skip

    calm = [b for b in blocks if not b.crisis]
    model = float(np.mean([b.model_error for b in calm]))
    reference = float(np.mean([b.reference_error for b in calm]))
    before, during = float(without_crisis[base].mean()), float(without_crisis[peak].mean())  # fmt: skip

    beta, _ = ols(z, X)
    fitted = X @ beta

    def rise(series: np.ndarray) -> float:
        return float(series[peak].max() - series[base].mean())

    needed = config.min_share * rise(z)
    gap = float((scenarios["severely_adverse"] @ beta - scenarios["baseline"] @ beta).min())  # fmt: skip
    return [
        Check("U1", "blocks", model, reference, model < reference),
        Check("U1", "crisis_direction", during, before, during > before),
        Check("U2", "crisis_rise", rise(fitted), needed, rise(fitted) >= needed),
        Check("U3", "adverse_minus_baseline", gap, 0.0, gap >= 0),
    ], blocks


def ladder(
    evaluate: Callable[[str, str], Sequence[Check]],
    segments: Sequence[str] = SEGMENTS,
) -> tuple[dict[str, tuple[str, int]], list[tuple[int, str, str, Sequence[Check]]]]:
    """El repliegue de §6.3. `evaluate(segmento, especificación)` devuelve las comprobaciones de `main` o `no_price`.

    Devuelve, por segmento, qué usa (`main`, `no_price` o `fallback`) y en qué paso, y todo lo evaluado. No se prueba nada
    más: un segmento que no cumple usa el repliegue.
    """
    evaluations = []

    def run(step: int, specification: str) -> dict[str, Sequence[Check]]:
        found = {}
        for segment in segments:
            found[segment] = evaluate(segment, specification)
            evaluations.append((step, specification, segment, found[segment]))
        return found

    step, specification = 1, "main"
    checks = run(step, specification)
    if any(c.criterion == "C2" and not c.passed for own in checks.values() for c in own):  # fmt: skip
        # El signo del precio falla en alguno: se quita en LOS DOS (decisión 76).
        step, specification = 2, "no_price"
        checks = run(step, specification)
    verdicts = {
        segment: (specification if all(c.passed for c in checks[segment]) else "fallback", step)
        for segment in segments
    }  # fmt: skip
    return verdicts, evaluations
