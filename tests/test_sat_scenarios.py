"""Escenarios, anclaje y overlay (docs/SPEC_fase3.md §7, §12 y §11.6). Solo datos sintéticos."""

import csv
import math
import shutil
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fixtures import satellite as fx
from scipy.special import expit

from mortgage_stress_test.satellite import fit, scenarios
from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.macro import (
    load_macro,
    macro_variables,
    price_ratios,
    quarter_of,
    scenario_series,
)
from mortgage_stress_test.satellite.overlay import pd_with_aid, solve_shift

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


# --- Y03: el anclaje -----------------------------------------------------------------------------------------------


def test_y03_the_anchor_halves_every_two_quarters():
    found = [scenarios.anchor_term(0.4, h, "decay", 2) for h in (0, 2, 8)]
    assert found == pytest.approx([0.4, 0.4 / 2, 0.4 / 16])
    assert scenarios.anchor_term(0.4, 8, "constant", 2) == 0.4
    assert scenarios.anchor_term(0.4, 0, "none", 2) == 0.0


def test_dynamic_paths_start_from_the_last_observed_index():
    x = {
        q: np.array([v])
        for q, v in zip(range(10, 14), (1.0, 3.0, 4.0, 4.0), strict=True)
    }
    lagged = scenarios.dynamic_path(
        {"const": 1.0, "lagged_z": 0.5, "x": 2.0}, ("x",), x, 2.0, 10, 13
    )
    assert lagged == {11: 1 + 1 + 6, 12: 1 + 4 + 8, 13: 1 + 6.5 + 8}
    # Diferencias: el x del punto de partida es el publicado (10), y el resto, el del escenario.
    differences = scenarios.dynamic_path({"x": 2.0}, ("x",), x, 2.0, 10, 13)
    assert differences == {11: 6.0, 12: 8.0, 13: 8.0}


def test_fallback_uses_the_observed_crisis():
    config = CONFIG
    replay, last = REPLAY, quarter_of(date(2025, 6, 1))
    index = {
        q: float(q - replay - 3) for q in range(quarter_of(date(2002, 3, 1)), last + 1)
    }
    sample = {q: v for q, v in index.items() if q != replay}
    paths = scenarios.fallback_paths(config, index, set(sample))
    assert set(paths) == {"none", "decay"}
    crisis = [float(h - 3) for h in range(11)]  # 2006T4 a 2009T2
    assert paths["none"]["severely_adverse"] == paths["none"]["replay"] == crisis
    recent = np.mean([index[q] for q in range(quarter_of(date(2024, 9, 1)), last + 1)])
    mean = np.mean(list(sample.values()))
    base = paths["none"]["baseline"]
    assert base[0] == pytest.approx(recent)
    assert base[2] == pytest.approx(mean + (recent - mean) / 2)
    assert len(base) == 11


def test_p21_the_corrected_fallback_starts_at_the_current_level():
    """P21 (posterior a los resultados): al adverso se le suma el salto con hoy, que se desvanece como en §7.3."""
    replay, last = REPLAY, quarter_of(date(2025, 6, 1))
    index = {
        q: float(q - replay - 3) for q in range(quarter_of(date(2002, 3, 1)), last + 1)
    }
    paths = scenarios.fallback_paths(CONFIG, index, set(index))
    prerregistered, corrected = paths["none"], paths["decay"]
    adverse, crisis = corrected["severely_adverse"], prerregistered["severely_adverse"]
    start_gap = prerregistered["baseline"][0] - crisis[0]  # nivel reciente − 2006T4
    assert adverse[0] == pytest.approx(corrected["baseline"][0])
    np.testing.assert_allclose(
        np.subtract(adverse, crisis), [start_gap * 0.5 ** (h / 2) for h in range(11)]
    )
    assert adverse == corrected["replay"]
    assert corrected["baseline"] == prerregistered["baseline"]  # el base no cambia


# --- Y04 e Y05: el overlay -----------------------------------------------------------------------------------------


def test_y04_the_shift_reproduces_the_defaults():
    rng = np.random.default_rng(0)
    log_odds = rng.normal(-4, 1, 5000)
    for defaults in (7, 400, 4000):
        delta = solve_shift(log_odds, defaults)
        assert expit(log_odds + delta).sum() == pytest.approx(defaults, rel=1e-9)


def test_y05_aid_only_mixes_in_the_first_six_quarters():
    x = np.array([-3.0, -1.0])
    aided = np.array([True, False])
    plain, shifted = expit(x), expit(x + 0.8)
    for h in (1, 6):
        found = pd_with_aid(x, aided, h, 0.8, share=0.7, aid_quarters=6)
        np.testing.assert_allclose(
            found, [shifted[0], 0.3 * plain[1] + 0.7 * shifted[1]]
        )
    for h in (0, 7, 10):  # como el adverso: solo las filas que ya están en ayuda
        found = pd_with_aid(x, aided, h, 0.8, share=0.7, aid_quarters=6)
        np.testing.assert_allclose(found, pd_with_aid(x, aided, h, 0.8))
        np.testing.assert_allclose(found, [shifted[0], plain[1]])


# --- El comando ----------------------------------------------------------------------------------------------------

OUTPUTS = ("overlay.csv", "scenario_index.csv", "scenario_index.png")


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def build_world(directory: Path, beta) -> Path:
    """Índice, series, resultados de `satellite.fit` y la moratoria."""
    external, reports = fx.write_world(directory, beta)
    assert (
        fit.main(
            [
                "--external-dir",
                str(external),
                "--report-dir",
                str(reports),
                "--processed-dir",
                str(directory / "processed"),
            ]
        )
        == 0
    )
    fx.write_moratorium(directory / "processed", directory / "pd_model")
    return directory


def run(world: Path) -> int:
    return scenarios.main(
        [
            "--external-dir", str(world / "external"), "--report-dir", str(world / "reports"),
            "--processed-dir", str(world / "processed"), "--pd-report-dir", str(world / "pd_model"),
        ]
    )  # fmt: skip


@pytest.fixture(scope="module")
def accepted(tmp_path_factory):
    world = build_world(tmp_path_factory.mktemp("accepted"), (-1.2, 0.2, 0.1, -0.5))
    assert run(world) == 0
    return world


def copy(world: Path, to: Path) -> Path:
    shutil.copytree(world, to, dirs_exist_ok=True)
    for name in OUTPUTS:
        (to / "reports" / name).unlink()
    return to


def path_of(rows, specification, segment, scenario, anchor) -> list[float]:
    wanted = (specification, segment, scenario, anchor)
    return [
        float(r["z"]) for r in rows
        if (r["specification"], r["segment"], r["scenario"], r["anchor"]) == wanted
    ]  # fmt: skip


@pytest.mark.slow
def test_command_publishes_the_paths_and_is_deterministic(accepted):
    reports = accepted / "reports"
    before = {name: (reports / name).read_bytes() for name in OUTPUTS}
    assert run(accepted) == 0
    assert {name: (reports / name).read_bytes() for name in OUTPUTS} == before

    rows = read(reports / "scenario_index.csv")
    none = path_of(rows, "main", "current", "severely_adverse", "none")
    decay = path_of(rows, "main", "current", "severely_adverse", "decay")
    constant = path_of(rows, "main", "current", "severely_adverse", "constant")
    assert len(none) == len(decay) == 11  # h = 0 a 10 (P11)
    r0 = next(
        float(r["r0"]) for r in read(reports / "anchor.csv")
        if (r["specification"], r["segment"]) == ("main", "current")
    )  # fmt: skip
    np.testing.assert_allclose(
        np.subtract(decay, none), [r0 * 0.5 ** (h / 2) for h in range(11)], atol=2e-6
    )
    np.testing.assert_allclose(np.subtract(constant, none), r0, atol=2e-6)
    baseline = path_of(rows, "main", "current", "baseline", "decay")
    assert all(a >= b for a, b in zip(decay, baseline, strict=True))

    lengths = {
        s: len(path_of(rows, s, "current", "baseline", "none"))
        for s in ("window_t_t4", "window_t2_t2")
    }
    assert lengths == {"window_t_t4": 10, "window_t2_t2": 12}
    for dynamic in ("lagged_index", "differences"):
        assert len(path_of(rows, dynamic, "current", "replay", "none")) == 11
        assert not path_of(rows, dynamic, "current", "replay", "decay")
    assert path_of(rows, "strict", "delinquent", "baseline", "decay")
    used = {
        (r["segment"], r["specification"], r["anchor"])
        for r in rows
        if r["used"] == "true"
    }
    assert used == {("current", "main", "decay"), ("delinquent", "main", "decay")}
    assert [r["snapshot_date"] for r in rows[:2]] == ["2025-12-01", "2026-03-01"]


@pytest.mark.slow
def test_command_overlay_has_shifts_but_no_counts(accepted):
    rows = {r["segment"]: r for r in read(accepted / "reports" / "overlay.csv")}
    assert set(rows["current"]) == {
        "segment",
        "delta_aided",
        "delta_other",
        "overlay",
        "share",
        "from_h",
        "to_h",
    }
    assert float(rows["current"]["share"]) == pytest.approx(500 / 4500, abs=1e-6)
    assert float(rows["delinquent"]["share"]) == pytest.approx(1500 / 2100, abs=1e-6)
    assert float(rows["current"]["overlay"]) > 0 > float(rows["delinquent"]["overlay"])
    assert (rows["current"]["from_h"], rows["current"]["to_h"]) == ("1", "6")
    # Los desplazamientos, contra los datos: reproducen los defaults de cada grupo.
    scores = pl.read_parquet(
        accepted / "processed" / "pd_scores" / "variant=main" / "data.parquet"
    )
    features = pl.read_parquet(
        accepted / "processed" / "features" / "variant=main" / "data.parquet"
    )
    joined = scores.join(features, on=["loan_id", "snapshot_date"]).filter(
        pl.col("period") == "oot_moratorium"
    )
    for segment, row_ in rows.items():
        for aided, name in ((True, "delta_aided"), (False, "delta_other")):
            own = joined.filter(
                pl.col("segment") == segment,
                pl.col("in_forbearance").fill_null(False) == aided,
            )
            pds = own["pd_scorecard"].to_numpy()
            found = expit(np.log(pds / (1 - pds)) + float(row_[name])).sum()
            assert found == pytest.approx(own["default_12m"].sum(), rel=1e-5)
    text = "".join(
        (accepted / "reports" / n).read_text(encoding="utf-8") for n in OUTPUTS[:2]
    )
    assert "loan_id" not in text and "L000" not in text


@pytest.mark.slow
def test_command_for_a_rejected_segment_uses_the_observed_crisis(tmp_path):
    world = build_world(tmp_path, (1.5, -0.2, -0.1, -0.5))
    assert run(world) == 0
    rows = read(world / "reports" / "scenario_index.csv")
    used = {
        (r["segment"], r["specification"], r["anchor"])
        for r in rows
        if r["used"] == "true"
    }
    # P21: se aplica la versión corregida; la prerregistrada se publica al lado, sin aplicar.
    assert used == {
        ("current", "fallback", "decay"),
        ("delinquent", "fallback", "decay"),
    }
    index = {
        (r["segment"], r["snapshot_date"]): float(r["z"])
        for r in read(world / "reports" / "index_by_quarter_main.csv") if r["specification"] == "main"
    }  # fmt: skip
    registered = path_of(rows, "fallback", "current", "severely_adverse", "none")
    assert registered == path_of(rows, "fallback", "current", "replay", "none")
    assert (
        registered[0] == index["current", "2006-12-01"]
        and registered[10] == index["current", "2009-06-01"]
    )
    adverse = path_of(rows, "fallback", "current", "severely_adverse", "decay")
    baseline = path_of(rows, "fallback", "current", "baseline", "decay")
    assert adverse == path_of(rows, "fallback", "current", "replay", "decay")
    assert adverse[0] == pytest.approx(baseline[0], abs=2e-6)
    assert adverse[8] - registered[8] == pytest.approx(
        (adverse[0] - registered[0]) / 16, abs=2e-6
    )
    for anchor in ("none", "decay"):  # P10: `strict` sigue a `main`
        assert len(path_of(rows, "strict", "current", "baseline", anchor)) == 11
    assert path_of(
        rows, "main", "current", "baseline", "decay"
    )  # la sensibilidad se sigue publicando


@pytest.mark.slow
@pytest.mark.parametrize(
    "file, old, new, code, message",
    [
        ("pd_model/overlay.csv", "current,true,500,500,", "current,true,501,501,", 1, "overlay.csv"),
        ("reports/index_by_quarter_main.csv", "main,current,2010-03-01,", "main,current,2010-03-01,9", 1, "satellite.fit"),
        ("reports/coefficients.csv", None, None, 2, "satellite.fit"),
        ("processed/pd_scores/variant=main/data.parquet", None, None, 2, "pd.score"),
    ],
)  # fmt: skip
def test_command_stops_on_missing_or_stale_inputs(
    accepted, tmp_path, capsys, file, old, new, code, message
):
    world = copy(accepted, tmp_path)
    path = world / file
    if old is None:
        path.unlink()
    else:
        text = path.read_text(encoding="utf-8")
        assert old in text
        path.write_text(text.replace(old, new), encoding="utf-8")
    capsys.readouterr()
    assert run(world) == code
    assert message in capsys.readouterr().err
    assert not any((world / "reports" / name).exists() for name in OUTPUTS)
