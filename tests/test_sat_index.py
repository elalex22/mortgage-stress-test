"""Celdas ampliadas y grupos de cosecha (docs/SPEC_fase3.md §2.1, §11.3 y §12). Datos sintéticos.

Después, la etapa 1 (§3): N04 a N09, las sensibilidades que la tocan y el comando.
"""

import csv
from datetime import date
from itertools import pairwise
from pathlib import Path

import numpy as np
import polars as pl
import pytest
import statsmodels.api as sm
from fixtures import satellite as fx
from scipy import sparse

from mortgage_stress_test.pd.score import (
    CELL_KEYS,
    SERIES_KEYS,
    STATE_CELL_KEYS,
    DataError,
    cells_of,
    check_cells,
    pd_band,
)
from mortgage_stress_test.satellite.cohorts import group_label, pair_label
from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.glm import FitError, fit_binomial, sum_to_zero
from mortgage_stress_test.satellite.index import estimate, main, prepare

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
UPPER = CONFIG.cells.cohort_group_upper_years
FIRST_VINTAGE = CONFIG.phase2.phase1.vintages_full[0]


def scored_rows(n: int = 5_000, seed: int = 3) -> pl.DataFrame:
    """Filas puntuadas como las de `score_part`, con todas las claves de las celdas y algún nulo."""
    rng = np.random.default_rng(seed)
    quarters = [date(2010, 3, 1), date(2010, 6, 1), date(2015, 9, 1)]
    pds = rng.beta(1, 20, n)
    aid = rng.choice([0, 1, 2], n)
    state = rng.choice(["CA", "TX", "PR", "-"], n)
    return pl.DataFrame(
        {
            "snapshot_date": [quarters[i] for i in rng.integers(0, 3, n)],
            "segment": rng.choice(["current", "delinquent"], n),
            "loan_age_months": pl.Series(rng.integers(1, 200, n), dtype=pl.Int16),
            "vintage": pl.Series(rng.integers(1999, 2016, n), dtype=pl.Int16),
            "property_state": [None if s == "-" else str(s) for s in state],
            "in_forbearance": pl.Series([None if a == 0 else bool(a == 1) for a in aid], dtype=pl.Boolean),
            "no_hpi": state == "PR",
            "default_12m": pl.Series(rng.random(n) < pds, dtype=pl.Int8),
            "pd_scorecard": pds,
            "pd_band": pd_band(np.log(pds / (1 - pds)), CONFIG.cells.pd_band_width_logit),
        }
    )  # fmt: skip


def totals(cells: pl.DataFrame) -> pl.DataFrame:
    keys = ["snapshot_date", "segment"]
    return cells.group_by(keys).agg(pl.col("rows", "defaults", "expected").sum()).sort(keys)  # fmt: skip


@pytest.mark.parametrize("keys", [CELL_KEYS, STATE_CELL_KEYS])
def test_n01_extended_cells_add_up_to_the_old_ones(keys):
    scored = scored_rows()
    old, new = cells_of(scored, SERIES_KEYS), cells_of(scored, keys)
    assert new.columns == [*keys, "rows", "defaults", "expected"]
    assert new.height > old.height
    a, b = totals(old), totals(new)
    assert a.select("snapshot_date", "segment", "rows", "defaults").equals(b.select("snapshot_date", "segment", "rows", "defaults"))  # fmt: skip
    np.testing.assert_allclose(a["expected"], b["expected"], rtol=1e-12)
    check_cells(old, new)


@pytest.mark.parametrize("column", ["rows", "defaults", "expected"])
def test_n01_a_mismatch_stops_the_run(column):
    scored = scored_rows()
    old, new = cells_of(scored, SERIES_KEYS), cells_of(scored, CELL_KEYS)
    broken = new.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.col(column) + 1).otherwise(pl.col(column)).alias(column))  # fmt: skip
    with pytest.raises(DataError, match="celdas"):
        check_cells(old, broken)
    with pytest.raises(DataError, match="celdas"):
        check_cells(old, new.filter(pl.col("snapshot_date") != date(2010, 3, 1)))


@pytest.mark.parametrize(
    ("vintage", "label"),
    [
        (1999, "<=2002"), (2002, "<=2002"), (2003, "2003-04"), (2004, "2003-04"), (2005, "2005-08"),
        (2012, "2009-12"), (2013, "2013-19"), (2019, "2013-19"), (2020, "2020+"), (2031, "2020+"),
    ],
)  # fmt: skip
def test_n02_cohort_groups_at_the_limits(vintage, label):
    assert group_label(vintage, UPPER) == label


def test_n10_vintage_pairs_of_the_real_cuts():
    assert FIRST_VINTAGE == 1999
    labels = dict.fromkeys(
        pair_label(v, UPPER, FIRST_VINTAGE) for v in range(1999, 2026)
    )
    assert list(labels) == [
        "1999-2000", "2001-02", "2003-04", "2005-06", "2007-08", "2009-10", "2011-12", "2013-14", "2015-16",
        "2017-18", "2019", "2020-21", "2022-23", "2024-25",
    ]  # fmt: skip


@pytest.mark.parametrize("upper", [UPPER, (2000, 2003, 2007), (1999, 2004), (2001,)])
def test_n10_no_pair_crosses_a_cut(upper):
    vintages = range(1999, 2035)
    members: dict[str, list[int]] = {}
    for vintage in vintages:
        members.setdefault(pair_label(vintage, upper, FIRST_VINTAGE), []).append(
            vintage
        )
    for label, own in members.items():
        assert len(own) <= 2, label
        assert all(b - a == 1 for a, b in pairwise(own)), label
        assert len({group_label(v, upper) for v in own}) == 1, label


@pytest.mark.parametrize(
    ("log_odds", "band"),
    [
        (-4.5, -18),  # en el límite: pertenece a la banda que empieza ahí
        (-4.5000001, -19), (-4.4999999, -18), (-0.1, -1), (0.0, 0), (0.2499999, 0), (0.25, 1),
        (float(np.log(0.01 / 0.99)), -19),  # PD del 1 %: logit -4,595
    ],
)  # fmt: skip
def test_n03_pd_band_is_the_floor(log_odds, band):
    assert pd_band(np.array([log_odds]), 0.25).tolist() == [band]


# --- El binomial ----------------------------------------------------------------------------------------------------


def test_glm_matches_statsmodels_with_offset():
    rng = np.random.default_rng(5)
    n = 400
    design = np.column_stack([np.ones(n), rng.normal(size=(n, 2))])
    offset = rng.normal(-3, 0.5, n)
    trials = rng.integers(20, 500, n).astype(float)
    eta = offset + design @ np.array([0.3, -0.5, 0.2])
    successes = rng.binomial(trials.astype(int), 1 / (1 + np.exp(-eta))).astype(float)

    ours = fit_binomial(successes, trials, offset, sparse.csr_array(design))
    theirs = sm.GLM(
        np.column_stack([successes, trials - successes]),
        design,
        family=sm.families.Binomial(),
        offset=offset,
    ).fit(tol=1e-12)
    np.testing.assert_allclose(ours.coefficients, theirs.params, rtol=1e-8)
    np.testing.assert_allclose(np.sqrt(np.diag(ours.covariance)), theirs.bse, rtol=1e-6)


def test_sum_to_zero_effects_have_weighted_mean_zero():
    codes = np.array([0, 1, 2, 2, 1])
    weights = np.array([1.0, 7.0, 2.0])
    design, back = sum_to_zero(codes, weights)
    assert design.shape == (5, 2) and back.shape == (3, 2)
    effects = back @ np.array([0.4, -1.3])
    assert weights @ effects == pytest.approx(0)
    np.testing.assert_allclose(design @ np.array([0.4, -1.3]), effects[codes])


def test_glm_rejects_a_rank_deficient_design():
    design = sparse.csr_array(np.array([[1.0, 1.0], [1.0, 1.0], [1.0, 1.0]]))
    with pytest.raises(FitError, match="rango"):
        fit_binomial(np.ones(3), np.full(3, 9.0), np.zeros(3), design)
    empty = sparse.csr_array(np.array([[1.0, 0.0], [1.0, 0.0]]))
    with pytest.raises(FitError, match="rango"):
        fit_binomial(np.ones(2), np.full(2, 9.0), np.zeros(2), empty)


def test_glm_rejects_a_level_without_defaults():
    """Sin ningún default, el efecto tiende a −infinito: no se publica un coeficiente a medias."""
    design = sparse.csr_array(np.eye(2))
    with pytest.raises(FitError, match="converge"):
        fit_binomial(np.array([3.0, 0.0]), np.full(2, 50.0), np.zeros(2), design)


# --- Etapa 1 --------------------------------------------------------------------------------------------------------

EXCLUDED = pl.col("snapshot_date").is_between(date(2019, 6, 1), date(2021, 3, 1))
AGE_LABELS = ["0", "1", "2", "3", "4", "5", "6", "7-9", "10+"]
COHORT_LABELS = ["<=2002", "2003-04", "2005-08", "2009-12", "2013-19", "2020+"]


def fit(cells: pl.DataFrame, specification: str = "main"):
    return estimate(prepare(cells, CONFIG), CONFIG, specification)


def truth(cells: pl.DataFrame, segment: str):
    """Los efectos verdaderos en la normalización del modelo: media ponderada cero con los defaults esperados de la
    muestra de estimación, y lo que sobra, al índice."""
    sample = cells.filter(
        (pl.col("segment") == segment) & ~pl.col("in_forbearance").fill_null(False) & ~EXCLUDED
    )  # fmt: skip
    weight_age, weight_cohort = np.zeros(9), np.zeros(6)
    for age_year, vintage, expected in sample.select(
        "age_year", "vintage", "expected"
    ).iter_rows():
        weight_age[fx.age_group(age_year)] += expected
        weight_cohort[COHORT_LABELS.index(group_label(vintage, UPPER))] += expected
    age_mean = weight_age @ np.array(fx.TRUE_AGE) / weight_age.sum()
    cohort_mean = weight_cohort @ np.array(fx.TRUE_COHORT) / weight_cohort.sum()
    index = [
        fx.true_index(segment, day) + age_mean + cohort_mean
        for day in fx.INDEX_QUARTERS
    ]
    return np.array(index), np.array(fx.TRUE_AGE) - age_mean, np.array(fx.TRUE_COHORT) - cohort_mean  # fmt: skip


def values(effects: pl.DataFrame, segment: str, effect: str) -> pl.DataFrame:
    return effects.filter(
        (pl.col("segment") == segment) & (pl.col("effect") == effect)
    )  # fmt: skip


@pytest.mark.parametrize(
    ("seed", "index_tolerance", "effect_tolerance"),
    [(None, 1e-7, 1e-7), (11, 0.1, 0.06)],
)
def test_n04_known_index_age_and_cohort_are_recovered(
    seed, index_tolerance, effect_tolerance
):
    cells = fx.make_cells(seed=seed)
    index, effects = fit(cells)
    for segment in fx.SEGMENTS:
        own = index.filter(pl.col("segment") == segment)
        assert own["snapshot_date"].to_list() == fx.INDEX_QUARTERS
        z, age, cohort = truth(cells, segment)
        np.testing.assert_allclose(own["z"], z, atol=index_tolerance)
        assert values(effects, segment, "age")["level"].to_list() == AGE_LABELS
        assert values(effects, segment, "cohort")["level"].to_list() == COHORT_LABELS
        np.testing.assert_allclose(
            values(effects, segment, "age")["value"], age, atol=effect_tolerance
        )
        np.testing.assert_allclose(
            values(effects, segment, "cohort")["value"], cohort, atol=effect_tolerance
        )
        assert (own["std_error"] > 0).all()


def test_n06_aided_rows_do_not_enter_and_unknown_ones_do():
    plain, aided = fx.make_cells(seed=2), fx.make_cells(seed=2, aided=True)
    assert aided.filter(pl.col("in_forbearance")).height > 0
    (index, effects), (with_aid, same_effects) = fit(plain), fit(aided)
    # También en los trimestres excluidos, cuyo índice se calcula aparte (§12, P15).
    np.testing.assert_array_equal(index["z"], with_aid["z"])
    np.testing.assert_array_equal(effects["value"], same_effects["value"])
    # Antes de 2014 el estado de la ayuda es nulo y esas filas sí entran: sin ellas no habría índice.
    assert (
        plain.filter(pl.col("snapshot_date") < date(2014, 1, 1))[
            "in_forbearance"
        ].null_count()
        > 0
    )
    assert index.filter(pl.col("snapshot_date") < date(2014, 1, 1)).height == 2 * 48


def test_n07_excluded_quarters_do_not_move_the_effects():
    cells = fx.make_cells()
    shocked = cells.with_columns(
        pl.when(EXCLUDED).then(pl.col("defaults") * 0.2).otherwise(pl.col("defaults")).alias("defaults")
    )  # fmt: skip
    (index, effects), (moved, same_effects) = fit(cells), fit(shocked)
    np.testing.assert_array_equal(effects["value"], same_effects["value"])
    outside = index.filter(~pl.col("excluded")), moved.filter(~pl.col("excluded"))
    np.testing.assert_array_equal(outside[0]["z"], outside[1]["z"])
    excluded = moved.filter(pl.col("excluded"))
    assert excluded.height == 2 * 8 and excluded["z"].null_count() == 0
    assert (excluded["z"] < index.filter(pl.col("excluded"))["z"] - 1).all()


def test_n08_effects_have_weighted_mean_zero():
    _, effects = fit(fx.make_cells(seed=4))
    sums = effects.group_by("segment", "effect").agg(
        mean=(pl.col("value") * pl.col("weight_share")).sum(), share=pl.col("weight_share").sum()
    )  # fmt: skip
    assert sums.height == 4
    assert sums["mean"].abs().max() < 1e-12
    np.testing.assert_allclose(sums["share"], 1)


def test_n09_cells_give_the_same_index_as_row_by_row():
    """Cada fila con su PD, frente a las mismas filas agregadas por tramo de 0,25 en logit."""
    rng = np.random.default_rng(8)
    per_quarter = 1500
    days = fx.INDEX_QUARTERS
    n = per_quarter * len(days)
    day = np.repeat(np.arange(len(days)), per_quarter)
    age_year = rng.integers(0, 4, n)
    year = np.array([d.year for d in days])[day]
    vintage = np.maximum(1999, year - age_year - rng.integers(0, 2, n))
    log_odds = rng.normal(-2.5, 0.8, n)
    shift = np.array([fx.true_index("current", d) for d in days])[day] + np.array(fx.TRUE_AGE)[age_year]  # fmt: skip
    default = rng.random(n) < 1 / (1 + np.exp(-(log_odds + shift)))
    rows = pl.DataFrame(
        {
            "snapshot_date": [days[i] for i in day],
            "segment": "current",
            "age_year": age_year,
            "vintage": vintage,
            "pd_band": np.arange(n),  # cada fila, su propio tramo: no se agrega nada
            "in_forbearance": pl.Series([None] * n, dtype=pl.Boolean),
            "rows": 1,
            "defaults": default.astype(float),
            "expected": 1 / (1 + np.exp(-log_odds)),
        }
    )  # fmt: skip
    banded = rows.with_columns(pd_band=pl.Series(pd_band(log_odds, CONFIG.cells.pd_band_width_logit)))  # fmt: skip
    exact, _ = fit(rows)
    cells, _ = fit(banded)
    assert np.abs(exact["z"] - cells["z"]).max() < 0.01


# --- Sensibilidades de la etapa 1 -----------------------------------------------------------------------------------


def test_sensitivity_without_cohort():
    cells = fx.make_cells()
    index, effects = fit(cells, "no_cohort")
    assert effects["effect"].unique().to_list() == ["age"]
    assert not np.allclose(index["z"], fit(cells)[0]["z"], atol=0.01)


def test_sensitivity_with_cohort_pairs():
    cells = fx.make_cells()
    index, effects = fit(cells, "cohort_pairs")
    levels = values(effects, "current", "cohort")["level"].to_list()
    assert levels == [
        "1999-2000", "2001-02", "2003-04", "2005-06", "2007-08", "2009-10", "2011-12", "2013-14", "2015-16",
        "2017-18", "2019", "2020-21", "2022-23", "2024-25",
    ]  # fmt: skip
    # Los datos sintéticos tienen efectos iguales dentro de cada grupo: las parejas los recuperan igual.
    np.testing.assert_allclose(index["z"], fit(cells)[0]["z"], atol=1e-3)


def test_sensitivity_without_2021():
    cells = fx.make_cells(seed=6)
    index, _ = fit(cells, "without_2021")
    excluded = index.filter(pl.col("excluded") & (pl.col("segment") == "current"))
    assert excluded.height == 11
    assert excluded["snapshot_date"].to_list()[-3:] == [date(2021, 6, 1), date(2021, 9, 1), date(2021, 12, 1)]  # fmt: skip
    assert index.height == 2 * len(fx.INDEX_QUARTERS)


# --- El comando -----------------------------------------------------------------------------------------------------


def run(tmp_path: Path, variant: str = "main") -> int:
    return main(
        [
            "--variant", variant,
            "--config", str(REPO / "configs" / "phase3.yaml"),
            "--processed-dir", str(tmp_path / "processed"),
            "--report-dir", str(tmp_path / "reports"),
        ]
    )  # fmt: skip


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.slow
def test_command_writes_the_outputs_and_is_deterministic(tmp_path):
    fx.write_cells(tmp_path / "processed", fx.make_cells(seed=1, aided=True))
    assert run(tmp_path) == 0
    out = tmp_path / "reports"
    index = read_csv(out / "index_by_quarter_main.csv")
    assert list(index[0]) == [
        "specification",
        "segment",
        "snapshot_date",
        "z",
        "std_error",
        "excluded",
    ]
    specifications = ["main", "no_cohort", "cohort_pairs", "without_2021"]
    assert list(dict.fromkeys(r["specification"] for r in index)) == specifications
    assert len(index) == 4 * 2 * len(fx.INDEX_QUARTERS)
    main_rows = [
        r for r in index if r["specification"] == "main" and r["segment"] == "current"
    ]
    assert sum(r["excluded"] == "false" for r in main_rows) == 86
    assert sum(r["excluded"] == "true" for r in main_rows) == 8
    effects = read_csv(out / "age_cohort_effects_main.csv")
    assert list(effects[0]) == [
        "specification", "segment", "effect", "level", "value", "std_error", "weight_share",
    ]  # fmt: skip
    assert (out / "age_effects.png").stat().st_size > 0
    first = {p.name: p.read_bytes() for p in out.iterdir()}
    assert run(tmp_path) == 0
    assert {p.name: p.read_bytes() for p in out.iterdir()} == first


def test_command_for_strict_has_only_the_main_specification(tmp_path):
    fx.write_cells(tmp_path / "processed", fx.make_cells(), "strict")
    assert run(tmp_path, "strict") == 0
    out = tmp_path / "reports"
    rows = read_csv(out / "index_by_quarter_strict.csv")
    assert {r["specification"] for r in rows} == {"main"}
    assert not (out / "age_effects.png").exists()


def test_n05_rank_deficient_design_writes_nothing(tmp_path, capsys):
    # Cada trimestre con una sola edad: la edad no se puede separar del trimestre.
    number = (
        pl.col("snapshot_date").dt.year() * 4 + pl.col("snapshot_date").dt.month() // 3
    ) % 3
    fx.write_cells(
        tmp_path / "processed", fx.make_cells().filter(pl.col("age_year") == number)
    )
    assert run(tmp_path) == 1
    assert "rango" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_missing_quarter_is_a_data_error(tmp_path, capsys):
    cells = fx.make_cells().filter(
        ~((pl.col("snapshot_date") == date(2010, 3, 1)) & (pl.col("segment") == "delinquent"))
    )  # fmt: skip
    fx.write_cells(tmp_path / "processed", cells)
    assert run(tmp_path) == 1
    assert "2010-03" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_missing_cells_name_the_command(tmp_path, capsys):
    assert run(tmp_path) == 2
    assert "pd.score" in capsys.readouterr().err
