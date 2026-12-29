"""Etapa 2 del satélite e inferencia (docs/SPEC_fase3.md §4 y §11.4). Solo datos sintéticos."""

import csv
import math
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
import statsmodels.api as sm
from fixtures import satellite as fx
from scipy.stats import t as student

from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.fit import (
    Specification,
    build_design,
    main,
    specifications,
)
from mortgage_stress_test.satellite.glm import FitError
from mortgage_stress_test.satellite.index import estimate as estimate_index
from mortgage_stress_test.satellite.index import prepare
from mortgage_stress_test.satellite.inference import (
    Estimate,
    Interval,
    block_bootstrap,
    estimate,
    moving_blocks,
    newey_west,
    ols,
)
from mortgage_stress_test.satellite.macro import macro_variables

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
# β0, nivel del paro, cambio del paro, precio.
ACCEPTED = (-1.2, 0.2, 0.1, -0.5)
FILES = (
    "anchor.csv", "block_validation.csv", "coefficients.csv", "criteria.csv", "residuals.csv", "verdict.csv",
    "state_contrast.csv", "satellite_report.md", "index_fit.png",
)  # fmt: skip


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def data(seed: int, quarters: np.ndarray):
    rng = np.random.default_rng(seed)
    n = len(quarters)
    X = np.column_stack([np.ones(n), rng.normal(size=n), rng.normal(size=n)])
    noise = np.convolve(rng.normal(size=n + 5), np.ones(6) / 3, mode="valid")
    return X @ np.array([0.5, 1.0, -2.0]) + noise, X


# --- T01 a T05: la regresión y sus intervalos ----------------------------------------------------------------------


def test_t01_regression_by_hand():
    X = np.column_stack([np.ones(4), np.arange(4.0)])
    beta, residuals = ols(np.array([1.0, 2.0, 2.0, 3.0]), X)
    np.testing.assert_allclose(beta, [1.1, 0.6])
    np.testing.assert_allclose(residuals, [-0.1, 0.3, -0.3, 0.1])


def test_t01_collinear_regressors_are_an_error():
    X = np.column_stack([np.ones(5), np.arange(5.0), 2 * np.arange(5.0)])
    with pytest.raises(FitError, match="rango"):
        ols(np.arange(5.0), X)


@pytest.mark.parametrize("lag", [4, 8, 12])
def test_t02_newey_west_matches_statsmodels_without_gaps(lag):
    quarters = np.arange(60)
    y, X = data(3, quarters)
    _, residuals = ols(y, X)
    reference = sm.OLS(y, X).fit(
        cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": True}
    )
    np.testing.assert_allclose(newey_west(X, residuals, quarters, lag), reference.cov_params(), rtol=1e-10)  # fmt: skip


def test_t02_intervals_use_student_t_with_n_minus_k():
    quarters = np.arange(30)
    y, X = data(4, quarters)
    found = estimate(y, X, quarters, ("const", "a", "b"), CONFIG.satellite)
    interval = found.newey_west[8][1]
    half = student.ppf(0.975, 27) * interval.error
    assert interval.low == pytest.approx(found.coefficients[1] - half)
    assert interval.high == pytest.approx(found.coefficients[1] + half)


def test_t03_newey_west_measures_calendar_distance():
    quarters = np.concatenate(
        [np.arange(12), np.arange(20, 32)]
    )  # hueco de 8 trimestres
    y, X = data(5, quarters)
    _, residuals = ols(y, X)
    n, k = X.shape
    meat = np.zeros((k, k))
    for i in range(n):
        for j in range(n):
            weight = max(0.0, 1 - abs(quarters[i] - quarters[j]) / 9)
            meat += weight * residuals[i] * residuals[j] * np.outer(X[i], X[j])
    bread = np.linalg.inv(X.T @ X)
    expected = n / (n - k) * bread @ meat @ bread
    np.testing.assert_allclose(
        newey_west(X, residuals, quarters, 8), expected, rtol=1e-10
    )
    assert not np.allclose(newey_west(X, residuals, np.arange(n), 8), expected)


def test_t04_no_block_crosses_the_gap():
    quarters = np.concatenate(
        [np.arange(69), np.arange(77, 94)]
    )  # la forma de la muestra real
    blocks = moving_blocks(quarters, 8)
    assert len(blocks) == (69 - 8 + 1) + (17 - 8 + 1)
    assert all(len(b) == 8 and (np.diff(quarters[b]) == 1).all() for b in blocks)
    # Un tramo más corto que el bloque entra entero.
    short = moving_blocks(np.array([0, 1, 2, 10, 11]), 8)
    assert [b.tolist() for b in short] == [[0, 1, 2], [3, 4]]


def test_t04_two_bootstraps_are_identical():
    quarters = np.concatenate([np.arange(30), np.arange(40, 60)])
    y, X = data(6, quarters)
    first = block_bootstrap(y, X, quarters, 8, 200, 42)
    assert first.shape == (200, 3)
    np.testing.assert_array_equal(first, block_bootstrap(y, X, quarters, 8, 200, 42))
    assert not np.array_equal(first, block_bootstrap(y, X, quarters, 8, 200, 7))


@pytest.mark.parametrize(
    "newey, boot, method",
    [(1.0, 2.0, "bootstrap"), (2.0, 1.0, "newey_west"), (1.0, 1.0, "newey_west")],
)
def test_t05_the_wider_interval_decides(newey, boot, method):
    def interval(half):
        return (Interval(half / 2, 3 - half, 3 + half),)

    found = Estimate(
        ("a",), np.array([3.0]), 20, 8, {8: interval(newey)}, interval(boot)
    )
    decided, name = found.decision(0)
    assert name == method
    assert decided.high - decided.low == 2 * max(newey, boot)


# --- T06: dinámica y diferencias -----------------------------------------------------------------------------------


def toy_data() -> pl.DataFrame:
    quarters = list(range(10))
    return pl.DataFrame(
        {
            "qidx": quarters,
            "snapshot_date": [
                date(2000 + q // 4, 3 * (q % 4) + 3, 1) for q in quarters
            ],
            "z": [float(q * q) for q in quarters],
            "excluded": [q in (4, 5) for q in quarters],
            "x": [float(2 * q + q % 3) for q in quarters],
        }
    )


@pytest.mark.parametrize("dynamics", ["lagged", "differences"])
def test_t06_the_first_observation_after_a_gap_is_dropped(dynamics):
    specification = Specification("s", ("x",), (-1, 3), dynamics=dynamics)
    design = build_design(toy_data(), specification)
    assert design.quarters[design.in_sample].tolist() == [1, 2, 3, 7, 8, 9]
    # El ajuste a un paso sí existe en los excluidos y en el primero tras el hueco.
    assert design.quarters.tolist() == list(range(1, 10))


def test_t06_lagged_index_and_differences_by_hand():
    lagged = build_design(
        toy_data(), Specification("s", ("x",), (-1, 3), dynamics="lagged")
    )
    assert lagged.terms == ("const", "lagged_z", "x")
    assert lagged.X[0].tolist() == [1.0, 0.0, 3.0] and lagged.y[0] == 1.0
    differences = build_design(toy_data(), Specification("s", ("x",), (-1, 3), dynamics="differences"))  # fmt: skip
    assert differences.terms == ("x",)  # sin constante (P16)
    assert differences.X[0].tolist() == [3.0] and differences.y[0] == 1.0
    assert differences.base[0] == 0.0 and differences.base[1] == 1.0  # el z anterior


def test_sensitivities_of_the_spec_are_all_there():
    names = [s.name for s in specifications(CONFIG)]
    assert names == [
        "main", "no_cohort", "cohort_pairs", "without_2021", "window_t_t4", "window_t2_t2", "lagged_index",
        "differences", "only_change", "only_level", "gdp_growth", "mortgage_rate_change", "bbb_spread", "from_2013",
    ]  # fmt: skip
    by_name = {s.name: s for s in specifications(CONFIG)}
    assert by_name["gdp_growth"].variables == ("gdp_growth", "hpi_growth")
    assert by_name["mortgage_rate_change"].variables == (
        *CONFIG.satellite.variables,
        "mortgage_rate_change",
    )
    assert by_name["from_2013"].start == date(2013, 3, 1)


# --- T07: el doble conteo (§6.5) -----------------------------------------------------------------------------------


def price(q: int) -> float:
    """Un ciclo largo de precios: el LTV indexado sube cuando los precios vienen de caer."""
    return 100 * math.exp(0.25 * math.sin(2 * math.pi * q / 64))


def ltv_cells(seed: int) -> pl.DataFrame:
    """Celdas donde el default depende SOLO del LTV indexado, y la PD de la scorecard lo sabe."""
    rng = np.random.default_rng(seed)
    records = []
    for day in fx.INDEX_QUARTERS:
        q = day.year * 4 + day.month // 3 - 1
        for age in range(1, 4):  # préstamos jóvenes: su LTV refleja el precio reciente
            for vintage in (day.year - age - 1, day.year - age):
                if vintage < 1999:
                    continue
                ltv = 0.8 * price(q - 4 * age) / price(q)
                p = 1 / (1 + math.exp(-(-9 + 6 * ltv)))
                records.append(
                    {
                        "snapshot_date": day, "segment": "current", "age_year": age, "vintage": vintage,
                        "pd_band": math.floor(math.log(p / (1 - p)) / 0.25), "in_forbearance": False,
                        "no_hpi": False, "rows": 100_000, "defaults": float(rng.binomial(100_000, p)),
                        "expected": 100_000 * p,
                    }
                )  # fmt: skip
    return pl.DataFrame(records)


def test_t07_no_double_counting_of_house_prices():
    cells = ltv_cells(7)
    index, _ = estimate_index(prepare(cells, CONFIG), CONFIG, "main")
    index = index.filter(~pl.col("excluded")).sort("snapshot_date")
    kept = index["snapshot_date"]
    prices = pl.DataFrame({"qidx": range(1998 * 4, 2028 * 4), "hpi": [price(q) for q in range(1998 * 4, 2028 * 4)]})  # fmt: skip
    growth = macro_variables(prices.cast({"qidx": pl.Int32}), CONFIG.satellite.window)
    quarters = [d.year * 4 + d.month // 3 - 1 for d in kept]
    x = growth.filter(pl.col("qidx").is_in(quarters))["hpi_growth"].to_numpy()
    X = np.column_stack([np.ones(len(x)), x])
    raw = (
        cells.filter(pl.col("snapshot_date").is_in(kept.implode()))
        .group_by("snapshot_date")
        .agg(pl.col("defaults").sum(), pl.col("rows").sum())
        .sort("snapshot_date")
    )
    rate = (raw["defaults"] / raw["rows"]).to_numpy()
    on_index, _ = ols(index["z"].to_numpy(), X)
    on_raw, _ = ols(np.log(rate / (1 - rate)), X)
    assert abs(on_index[1]) < 0.05
    assert abs(on_raw[1]) > 1


# --- El comando ----------------------------------------------------------------------------------------------------


def run(external: Path, reports: Path) -> int:
    processed = reports.parent / "processed"
    return main(
        [
            "--external-dir",
            str(external),
            "--report-dir",
            str(reports),
            "--processed-dir",
            str(processed),
        ]
    )


@pytest.mark.slow
def test_command_recovers_the_coefficients_and_is_deterministic(tmp_path):
    external, reports = fx.write_world(tmp_path, ACCEPTED)
    assert run(external, reports) == 0
    before = {name: (reports / name).read_bytes() for name in FILES}
    assert run(external, reports) == 0
    assert {name: (reports / name).read_bytes() for name in FILES} == before

    rows = read(reports / "coefficients.csv")
    main_current = {r["term"]: float(r["coefficient"]) for r in rows if r["specification"] == "main" and r["segment"] == "current"}  # fmt: skip
    np.testing.assert_allclose(
        [main_current[t] for t in ("unemp_level", "unemp_change", "hpi_growth")], ACCEPTED[1:], atol=0.05
    )  # fmt: skip
    # Las tres especificaciones de cosecha, juntas para leerlas de un vistazo.
    level = [
        r["specification"]
        for r in rows
        if r["segment"] == "current" and r["term"] == "unemp_level"
    ]
    assert level[:4] == ["main", "no_cohort", "cohort_pairs", "without_2021"]
    size = {r["specification"]: int(r["n"]) for r in rows if r["segment"] == "current"}
    assert size["main"] == 86 and size["without_2021"] == 83 and size["from_2013"] == 42
    assert size["lagged_index"] == size["differences"] == 84
    assert (
        size["gdp_growth"] == size["mortgage_rate_change"] == size["bbb_spread"] == 85
    )  # P14
    assert "strict" in size and "no_price" not in size
    decided = [r for r in rows if r["decided_by"] not in ("newey_west", "bootstrap")]
    assert not decided and {"nw4_low", "nw12_high"} <= set(rows[0])

    residuals = read(reports / "residuals.csv")
    mine = [
        r
        for r in residuals
        if r["specification"] == "main" and r["segment"] == "current"
    ]
    assert len(mine) == 94 and sum(r["in_sample"] == "true" for r in mine) == 86
    anchors = {
        (r["specification"], r["segment"]): float(r["r0"])
        for r in read(reports / "anchor.csv")
    }
    recent = [
        float(r["residual"])
        for r in mine
        if "2024-09-01" <= r["snapshot_date"] <= "2025-06-01"
    ]
    assert anchors["main", "current"] == pytest.approx(sum(recent) / 4, abs=1e-5)
    assert ("lagged_index", "current") not in anchors and (
        "differences",
        "current",
    ) not in anchors
    verdict = {
        r["segment"]: (r["specification"], r["status"])
        for r in read(reports / "verdict.csv")
    }
    assert verdict == {
        "current": ("main", "aceptado"),
        "delinquent": ("main", "aceptado"),
    }


@pytest.mark.slow
def test_command_drops_the_price_when_its_sign_fails(tmp_path):
    external, reports = fx.write_world(tmp_path, (-1.2, 0.2, 0.1, 5.0))
    assert run(external, reports) == 0
    rows = read(reports / "coefficients.csv")
    without = [r for r in rows if r["specification"] == "no_price"]
    assert {r["segment"] for r in without} == {"current", "delinquent"}
    assert "hpi_growth" not in {r["term"] for r in without}
    assert {r["step"] for r in read(reports / "verdict.csv")} == {"2"}
    assert any(
        r["criterion"] == "C2" and r["passed"] == "false"
        for r in read(reports / "criteria.csv")
    )


def test_command_without_the_index_says_which_step_is_missing(tmp_path, capsys):
    external = fx.write_crisis_external(tmp_path / "external")
    assert run(external, tmp_path / "reports") == 2
    assert "satellite.index --variant main" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_command_without_the_series_says_how_to_download_them(tmp_path, capsys):
    reports = tmp_path / "reports"
    fx.write_index(reports, "main", fx.linear_index(ACCEPTED))
    fx.write_index(reports, "strict", fx.linear_index(ACCEPTED))
    assert run(tmp_path / "external", reports) == 2
    assert "satellite.external" in capsys.readouterr().err
    assert sorted(p.name for p in reports.iterdir()) == ["index_by_quarter_main.csv", "index_by_quarter_strict.csv"]  # fmt: skip


@pytest.mark.parametrize(
    "old, new, message",
    [
        ("main,current,2010-03-01", "main,other,2010-03-01", "2010-03"),
        ("2019-06-01,", "2019-05-01,", "2019-05"),
    ],
)
def test_command_rejects_an_index_that_does_not_fit_the_config(
    tmp_path, capsys, old, new, message
):
    external, reports = fx.write_world(tmp_path, ACCEPTED)
    path = reports / "index_by_quarter_main.csv"
    path.write_text(
        path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8"
    )
    assert run(external, reports) == 1
    assert message in capsys.readouterr().err
    assert not (reports / "coefficients.csv").exists()
