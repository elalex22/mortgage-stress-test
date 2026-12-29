"""Sendas de los escenarios (docs/SPEC_fase3.md §7.1, §12 y §11.6: Y01 y Y02; Y03-Y05 llegan con el overlay)."""

import math
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from fixtures import satellite as fx

from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.macro import (
    load_macro,
    macro_variables,
    price_ratios,
    quarter_of,
    scenario_series,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
STATES = CONFIG.phase2.features.classified_states
JUMP = quarter_of(date(2025, 12, 1))
REPLAY = quarter_of(date(2006, 12, 1))


@pytest.fixture(scope="module")
def macro(tmp_path_factory):
    return load_macro(CONFIG, fx.write_external(tmp_path_factory.mktemp("ext"), STATES))


def row(frame: pl.DataFrame, qidx: int) -> dict:
    return frame.row(by_predicate=pl.col("qidx") == qidx, named=True)


def observed_unemployment(year: int, quarter: int) -> float:
    months = [m for m in range(3 * quarter - 2, 3 * quarter + 1) if (year, m) != fx.MISSING_MONTH]  # fmt: skip
    return sum(fx.unemployment(year, m) for m in months) / len(months)


def test_y01_z1_ratio_translated_to_fhfa(macro):
    ratios = price_ratios(CONFIG, macro, "severely_adverse")
    assert ratios["qidx"].to_list() == list(range(JUMP, JUMP + 14))
    assert row(ratios, JUMP)["ratio"] == 1.0
    z1_jump = fx.history_row(2025, 4)["House Price Index (Level)"]
    z1 = fx.scenario_row("severely_adverse")(2027, 1)["House Price Index (Level)"]
    assert row(ratios, JUMP + 5)["ratio"] == pytest.approx(z1 / z1_jump)
    # El índice del escenario es el de FHFA en 2025T4 por ese cociente, no el nivel de Z.1.
    path = scenario_series(CONFIG, macro, "severely_adverse")
    assert row(path, JUMP + 5)["hpi"] == pytest.approx(
        fx.fhfa_index(2025, 4) * z1 / z1_jump
    )


@pytest.mark.parametrize("name", ["baseline", "severely_adverse"])
def test_fed_paths_are_observed_until_the_jump_off(macro, name):
    path = scenario_series(CONFIG, macro, name)
    assert path["qidx"].max() == quarter_of(CONFIG.scenarios.last_quarter)
    # Antes del punto de partida, FRED; después, el escenario, aunque FRED ya tenga datos de 2026.
    assert row(path, JUMP)["unemp"] == pytest.approx(observed_unemployment(2025, 4))
    assert row(path, JUMP)["hpi"] == fx.fhfa_index(2025, 4)
    scenario = fx.scenario_row(name)(2026, 1)
    assert row(path, JUMP + 1)["unemp"] == scenario["Unemployment rate"]
    assert row(path, JUMP + 1)["mortgage_rate"] == scenario["Mortgage rate"]
    assert row(path, JUMP + 1)["gdp_growth"] == scenario["Real GDP growth"]
    assert row(path, JUMP)["mortgage_rate"] == fx.history_row(2025, 4)["Mortgage rate"]


def test_y02_replay_of_the_crisis(macro):
    path = scenario_series(CONFIG, macro, "replay")
    base = row(path, JUMP)
    assert base["unemp"] == pytest.approx(observed_unemployment(2025, 4))  # h = 0
    assert base["hpi"] == fx.fhfa_index(2025, 4)

    end = row(path, JUMP + 13)  # h = 13: el cambio desde 2006T4 hasta 2010T1
    change = observed_unemployment(2010, 1) - observed_unemployment(2006, 4)
    assert end["unemp"] == pytest.approx(base["unemp"] + change)
    assert end["hpi"] == pytest.approx(
        base["hpi"] * fx.fhfa_index(2010, 1) / fx.fhfa_index(2006, 4)
    )
    # P6: tipo y diferencial, aditivos; el PIB, sus tasas observadas en 2006T4+h.
    now, then, start = (fx.history_row(*q) for q in ((2025, 4), (2010, 1), (2006, 4)))
    assert end["mortgage_rate"] == pytest.approx(
        now["Mortgage rate"] + then["Mortgage rate"] - start["Mortgage rate"]
    )
    spread = lambda r: r["BBB corporate yield"] - r["10-year Treasury yield"]
    assert end["spread"] == pytest.approx(spread(now) + spread(then) - spread(start))
    assert end["gdp_growth"] == then["Real GDP growth"]


def test_scenario_variables_need_the_whole_window(macro):
    """P11: con la ventana t−1..t+3 y datos hasta h = 13, las variables llegan hasta h = 10."""
    out = macro_variables(scenario_series(CONFIG, macro, "baseline"), (-1, 3))
    assert row(out, JUMP + 10)["unemp_level"] is not None
    assert row(out, JUMP + 11)["unemp_level"] is None
    last = row(out, JUMP + 10)
    path = scenario_series(CONFIG, macro, "baseline")
    assert last["hpi_growth"] == pytest.approx(
        math.log(row(path, JUMP + 13)["hpi"] / row(path, JUMP + 9)["hpi"])
    )
    assert REPLAY + 13 == quarter_of(date(2010, 3, 1))
