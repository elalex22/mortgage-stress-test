"""Criterios, pruebas de uso y repliegue del satélite (docs/SPEC_fase3.md §6 y §11.5). Solo datos sintéticos."""

import csv
from pathlib import Path

import numpy as np
import pytest
from fixtures import satellite as fx

from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.criteria import (
    Check,
    coefficient_checks,
    ladder,
    training_mask,
    use_tests,
)
from mortgage_stress_test.satellite.fit import main
from mortgage_stress_test.satellite.macro import quarter_of

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
VALIDATION = CONFIG.validation
QUARTERS = np.array(
    [
        quarter_of(d)
        for d in fx.INDEX_QUARTERS
        if not (2019, 6) <= (d.year, d.month) <= (2021, 3)
    ]
)


def passed(checks: list[Check], criterion: str) -> bool:
    return all(c.passed for c in checks if c.criterion == criterion)


def block_of(number: int) -> np.ndarray:
    period = VALIDATION.blocks[number]
    return (QUARTERS >= quarter_of(period.start)) & (QUARTERS <= quarter_of(period.end))


# --- Coeficientes --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values, lows, expected",
    [
        ((0.2, 0.1), (0.05, -0.1), True),  # los dos positivos y uno significativo
        ((0.2, -0.1), (0.05, -0.2), False),  # el cambio, con el signo cambiado
        ((-0.2, 0.1), (-0.3, 0.05), False),
        ((0.2, 0.1), (-0.05, -0.1), False),  # ninguno significativo
        ((0.2, 0.1), (0.0, 0.0), False),  # "por encima de 0", no igual
    ],
)
def test_u01_unemployment_needs_sign_and_one_significant(values, lows, expected):
    names = ("unemp_level", "unemp_change")
    checks = coefficient_checks(
        dict(zip(names, values, strict=True)), dict(zip(names, lows, strict=True))
    )
    assert passed(checks, "C1") is expected


@pytest.mark.parametrize(
    "value, low, expected", [(0.5, -0.1, True), (-0.5, -0.9, True), (0.5, 0.1, False)]
)
def test_u02_price_only_fails_when_significantly_positive(value, low, expected):
    values = {"unemp_level": 0.2, "unemp_change": 0.1, "hpi_growth": value}
    lows = {"unemp_level": 0.1, "unemp_change": 0.0, "hpi_growth": low}
    assert passed(coefficient_checks(values, lows), "C2") is expected


def test_u02_there_is_no_price_check_without_price():
    checks = coefficient_checks(
        {"unemp_level": 0.2, "unemp_change": 0.1},
        {"unemp_level": 0.1, "unemp_change": 0.0},
    )
    assert {c.criterion for c in checks} == {"C1"}


# --- Pruebas de uso ------------------------------------------------------------------------------------------------


def test_u03_purge_drops_three_calendar_quarters_on_each_side():
    mask = training_mask(
        QUARTERS,
        quarter_of(VALIDATION.blocks[1].start),
        quarter_of(VALIDATION.blocks[1].end),
        3,
    )
    dropped = QUARTERS[~mask]
    assert dropped.min() == quarter_of(VALIDATION.blocks[1].start) - 3
    assert dropped.max() == quarter_of(VALIDATION.blocks[1].end) + 3
    assert len(dropped) == 20 + 6
    # Junto al hueco de la COVID solo se quitan los que están cerca en el calendario, no en la posición.
    last = VALIDATION.blocks[3]
    after = QUARTERS[
        ~training_mask(QUARTERS, quarter_of(last.start), quarter_of(last.end), 3)
    ]
    assert after.min() == quarter_of(last.start)


def crisis_x() -> np.ndarray:
    t = QUARTERS / 4
    return 2 * np.exp(-(((t - 2009.5) / 1.5) ** 2)) + 0.3 * np.sin(1.7 * t)


def design(x: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones(len(x)), x])


def scenarios(adverse_shift: float) -> dict[str, np.ndarray]:
    base = np.linspace(0.0, 0.2, 11)
    return {"baseline": design(base), "severely_adverse": design(base + adverse_shift)}


def run(z: np.ndarray, x: np.ndarray, shift: float = 1.0):
    return use_tests(QUARTERS, z, design(x), scenarios(shift), VALIDATION)


def test_u04_a_model_that_works_passes_the_three_tests():
    x = crisis_x()
    checks, blocks = run(0.5 + 2 * x, x)
    assert all(c.passed for c in checks)
    assert [c.criterion for c in checks] == ["U1", "U1", "U2", "U3"]
    assert [b.crisis for b in blocks] == [False, True, False, False]
    assert [b.test_quarters for b in blocks] == [20, 20, 29, 17]
    assert all(b.model_error < 1e-9 < b.reference_error for b in blocks)


def test_u04_blocks_fail_when_the_mean_predicts_better():
    """El signo de la relación cambia en un bloque: cada bloque fuera se predice peor que con la media."""
    alternate = np.where(np.arange(len(QUARTERS)) % 2 == 0, 1.0, -1.0)
    x = alternate * np.where(block_of(2), 5.0, 1.0)
    z = np.where(block_of(2), -x, x)
    checks, _ = run(z, x)
    assert not next(c for c in checks if c.check == "blocks").passed


def test_u04_crisis_direction_fails_with_the_wrong_sign():
    x = crisis_x()
    checks, _ = run(-2 * x, x)
    by_name = {c.check: c for c in checks}
    assert not by_name["crisis_direction"].passed
    assert not passed(checks, "U3")  # y el adverso sale mejor que el base


def test_u04_size_fails_when_the_model_misses_most_of_the_crisis():
    x = crisis_x()
    peak = (QUARTERS >= quarter_of(VALIDATION.rise_peak.start)) & (
        QUARTERS <= quarter_of(VALIDATION.rise_peak.end)
    )
    checks, _ = run(x + 10 * peak * (QUARTERS % 2), x)
    assert not passed(checks, "U2")


def test_u04_coherence_needs_every_quarter():
    x = crisis_x()
    ahead = scenarios(1.0)
    ahead["severely_adverse"][3, 1] = ahead["baseline"][3, 1] - 0.01
    checks, _ = use_tests(QUARTERS, 2 * x, design(x), ahead, VALIDATION)
    assert not passed(checks, "U3")


# --- Repliegue -----------------------------------------------------------------------------------------------------


def evaluator(failures: dict[tuple[str, str], str]):
    """`failures[segmento, especificación]` es el criterio que falla; anota las llamadas."""
    calls = []

    def evaluate(segment: str, specification: str) -> list[Check]:
        calls.append((segment, specification))
        failing = failures.get((segment, specification))
        criteria = ("C1", "U1") if specification == "no_price" else ("C1", "C2", "U1")
        return [Check(c, c, 0.0, 0.0, c != failing) for c in criteria]

    return evaluate, calls


def test_u05_price_sign_in_one_segment_drops_the_price_in_both():
    evaluate, calls = evaluator({("current", "main"): "C2"})
    verdicts, evaluations = ladder(evaluate)
    assert verdicts == {"current": ("no_price", 2), "delinquent": ("no_price", 2)}
    assert calls == [
        ("current", "main"), ("delinquent", "main"), ("current", "no_price"), ("delinquent", "no_price"),
    ]  # fmt: skip
    assert [e[:3] for e in evaluations][-1] == (2, "no_price", "delinquent")


def test_u06_only_the_segment_that_still_fails_falls_back():
    evaluate, _ = evaluator(
        {("current", "main"): "C2", ("delinquent", "no_price"): "U1"}
    )
    verdicts, _ = ladder(evaluate)
    assert verdicts == {"current": ("no_price", 2), "delinquent": ("fallback", 2)}


def test_u06_another_failure_does_not_touch_the_price():
    evaluate, calls = evaluator({("current", "main"): "C1"})
    verdicts, _ = ladder(evaluate)
    assert verdicts == {"current": ("fallback", 1), "delinquent": ("main", 1)}
    assert all(specification == "main" for _, specification in calls)


@pytest.mark.slow
def test_u07_a_rejection_is_published_with_the_same_detail(tmp_path, capsys):
    external, reports = fx.write_world(
        tmp_path, (1.5, -0.2, -0.1, -0.5)
    )  # el paro, al revés
    processed = str(tmp_path / "processed")
    assert (
        main(
            [
                "--external-dir",
                str(external),
                "--report-dir",
                str(reports),
                "--processed-dir",
                processed,
            ]
        )
        == 0
    )
    with (reports / "verdict.csv").open(encoding="utf-8", newline="") as f:
        verdict = {
            r["segment"]: (r["specification"], r["status"]) for r in csv.DictReader(f)
        }
    assert verdict == {
        "current": ("fallback", "rechazado"),
        "delinquent": ("fallback", "rechazado"),
    }
    coefficients = (reports / "coefficients.csv").read_text(encoding="utf-8")
    assert ",main," in coefficients and ",from_2013," in coefficients
    assert (
        ",strict," not in coefficients
    )  # sigue al repliegue (P10): no hay regresión que hacer
    assert (reports / "criteria.csv").exists() and (
        reports / "block_validation.csv"
    ).exists()
    assert "rechazado" in capsys.readouterr().out
