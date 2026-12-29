"""Contraste por estado (docs/SPEC_fase3.md §5, decisión 80). Solo datos sintéticos."""

from pathlib import Path

import numpy as np
import pytest
import statsmodels.api as sm
from fixtures import satellite as fx
from scipy import sparse

from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.glm import clustered_covariance, fit_binomial
from mortgage_stress_test.satellite.state import (
    MissingStateInputError,
    StateDataError,
    load_state_inputs,
    state_contrast,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
VARIABLES = list(CONFIG.satellite.variables)


def world(directory: Path, *, time_effects: bool) -> tuple[Path, Path, Path]:
    external, processed, reports = (
        directory / n for n in ("external", "processed", "reports")
    )
    fx.write_state_inputs(external, processed, reports, time_effects=time_effects)
    return processed, external, reports


def coefficients(rows: list[dict], segment: str, version: str) -> list[float]:
    own = {
        r["term"]: r["coefficient"]
        for r in rows
        if (r["segment"], r["version"]) == (segment, version)
    }
    return [own[v] for v in VARIABLES]


def test_cluster_errors_match_statsmodels():
    rng = np.random.default_rng(1)
    groups = np.repeat(np.arange(12), 30)
    X = np.column_stack([np.ones(360), rng.normal(size=360), rng.normal(size=360)])
    trials = rng.integers(20, 60, 360).astype(float)
    shock = rng.normal(0, 0.4, 12)[groups]
    successes = rng.binomial(
        trials.astype(int), 1 / (1 + np.exp(-(X @ [-2.0, 0.5, -0.3] + shock)))
    ).astype(float)
    design = sparse.csr_array(X)
    fit = fit_binomial(successes, trials, np.zeros(360), design)
    p = 1 / (1 + np.exp(-(X @ fit.coefficients)))
    found = clustered_covariance(design, successes - trials * p, groups, fit.covariance)
    reference = sm.GLM(
        np.column_stack([successes, trials - successes]),
        X,
        family=sm.families.Binomial(),
    ).fit(
        cov_type="cluster",
        cov_kwds={"groups": groups, "use_correction": False},
        tol=1e-12,
    )
    np.testing.assert_allclose(found, reference.cov_params() * 12 / 11, rtol=1e-6)


@pytest.mark.slow
def test_state_and_quarter_effects_recover_the_coefficients(tmp_path):
    """Con efectos de trimestre ajenos a la macro, solo la versión que los incluye recupera los coeficientes."""
    processed, external, reports = world(tmp_path, time_effects=True)
    rows = state_contrast(
        CONFIG, load_state_inputs(CONFIG, processed, external, reports)
    )
    assert len(rows) == 2 * 2 * 3
    for segment in fx.SEGMENTS:
        np.testing.assert_allclose(
            coefficients(rows, segment, "state_quarter"), fx.STATE_BETA, atol=1e-6
        )
    assert not np.allclose(
        coefficients(rows, "current", "state"), fx.STATE_BETA, atol=1e-3
    )
    for r in rows:
        assert r["low"] <= r["coefficient"] <= r["high"]


@pytest.mark.slow
def test_without_time_effects_both_versions_agree(tmp_path):
    processed, external, reports = world(tmp_path, time_effects=False)
    rows = state_contrast(
        CONFIG, load_state_inputs(CONFIG, processed, external, reports)
    )
    for version in ("state", "state_quarter"):
        np.testing.assert_allclose(
            coefficients(rows, "delinquent", version), fx.STATE_BETA, atol=1e-6
        )


@pytest.mark.slow
def test_aided_rows_excluded_quarters_and_territories_do_not_enter(tmp_path):
    processed, external, reports = world(tmp_path, time_effects=True)
    cells = load_state_inputs(CONFIG, processed, external, reports).cells
    assert (
        cells["property_state"].n_unique() == 51 and "PR" not in cells["property_state"]
    )
    assert cells["snapshot_date"].n_unique() == 86
    # Cada celda del fixture tiene 2.000 filas; las filas en ayuda, con las mismas claves, la engordarían.
    assert cells["rows"].unique().to_list() == [2000.0]


@pytest.mark.parametrize(
    "file, error, message",
    [
        (
            "processed/oe_cells_state/variant=main/data.parquet",
            MissingStateInputError,
            "pd.score",
        ),
        (
            "reports/age_cohort_effects_main.csv",
            MissingStateInputError,
            "satellite.index",
        ),
    ],
)
def test_missing_inputs_name_the_command(tmp_path, file, error, message):
    processed, external, reports = world(tmp_path, time_effects=True)
    (tmp_path / file).unlink()
    with pytest.raises(error, match=message):
        load_state_inputs(CONFIG, processed, external, reports)


def test_a_group_without_a_stage_one_effect_is_an_error(tmp_path):
    processed, external, reports = world(tmp_path, time_effects=True)
    path = reports / "age_cohort_effects_main.csv"
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if ",age,4," not in line
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(StateDataError, match="satellite.index"):
        state_contrast(CONFIG, load_state_inputs(CONFIG, processed, external, reports))
