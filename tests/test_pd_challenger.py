"""Retador LightGBM (docs/SPEC_fase2.md §5.2, §6.3 y §11.7b; decisiones 68, 69, 71 y 72). Datos sintéticos."""

import json
import re
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb
import lightgbm as lgb
import numpy as np
import polars as pl
import pytest
from fixtures.pd_challenger import (
    CHALLENGER_BLOCK,
    challenger_config,
    panel,
    real_candidates_config,
    with_variables,
)
from fixtures.pd_schema import FEATURES_TYPES, parquet_types
from fixtures.pd_train import features_table, with_candidates, write_features
from fixtures.pd_validate import validation_table, write_variant
from sklearn.isotonic import IsotonicRegression

from mortgage_stress_test.pd.binning import fit_segment
from mortgage_stress_test.pd.challenger import (
    BINARY_VALUES,
    BOOLEAN_VALUES,
    ChallengerError,
    Encoder,
    GridRow,
    Hyperparameters,
    calibrate,
    choose,
    edges,
    fit_booster,
    grid_search,
    load_challengers,
    model_name,
    nulls_as_zero,
    raw_score,
    segments_of,
    variables_for,
)
from mortgage_stress_test.pd.config import GridConfig, load_phase2_config
from mortgage_stress_test.pd.explain import explain, interaction_values
from mortgage_stress_test.pd.sampling import (
    DERIVED_COLUMNS,
    DERIVED_FROM,
    cv_folds,
    hash_bucket,
    load_rows,
)
from mortgage_stress_test.pd.score import score
from mortgage_stress_test.pd.selection import fit_logit, gini
from mortgage_stress_test.pd.train import InputError, train
from mortgage_stress_test.pd.train_challenger import main, train_challenger
from mortgage_stress_test.pd.validate import load_models, validate

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
SLOW_FIXTURES = {"root", "trained", "rare_history", "xor", "wide"}
ONE = Hyperparameters(num_leaves=7, min_data_in_leaf=50, trees=20)


def small(config, **changes):
    return replace(config, challenger=replace(config.challenger, **changes))


TEST_CONFIG = challenger_config(CONFIG)


def mixed_frame(n=4_000, seed=3):
    """Numérica con nulos, numérica sin nulos, binaria y categórica con nulos."""
    rng = np.random.default_rng(seed)
    x, z = rng.normal(size=n), rng.normal(size=n)
    kind = rng.choice(["a", "b", "c", "d"], n)
    flag = rng.random(n) < 0.4
    logit = -1.5 + x + np.where(np.isin(kind, ["b", "d"]), 1.0, 0.0) * flag + 0.5 * z
    columns = {
        "x": pl.Series(np.where(rng.random(n) < 0.1, np.nan, x)).fill_nan(None),
        "z": z,
        "flag": flag,
        "kind": [k if u > 0.05 else None for k, u in zip(kind, rng.random(n), strict=True)],
    }  # fmt: skip
    return panel(columns, logit, seed)


MIXED = with_variables(TEST_CONFIG, trends=("x", "z"), categorical=("kind",), binary=("flag",))  # fmt: skip
NAMES = ("x", "z", "kind", "flag")


# --- Matriz (L01) ---------------------------------------------------------------------------------


def test_l01_matrix_codes_from_1_and_keeps_nulls():
    train = pl.DataFrame({"x": [1.5, None], "flag": [True, False], "kind": ["b", "a"]})
    encoder = Encoder.fit(train, ("x", "kind", "flag"), MIXED)
    new = pl.DataFrame({"x": [None, 2.0, 0.0], "flag": [None, True, False], "kind": ["a", "nunca vista", None]})  # fmt: skip
    matrix = encoder.matrix(new)
    assert matrix.dtype == np.float32
    np.testing.assert_array_equal(
        matrix, np.array([[np.nan, 1, np.nan], [2, np.nan, 1], [0, np.nan, 0]])
    )
    assert encoder.categories == {"kind": ("a", "b")}
    assert encoder.categorical_positions == [1]


# --- Tipos de la tabla real (L16-L18) --------------------------------------------------------------------------------

REAL = real_candidates_config(CONFIG)


@pytest.mark.parametrize("variant", ["main", "strict"])
def test_l16_synthetic_tables_have_the_real_types(tmp_path, variant):
    """Un fixture con otros tipos oculta errores: con todas las binarias booleanas, el fallo solo salió en `dev`."""
    table = with_candidates(validation_table(400, 200, variant))
    found = parquet_types(write_variant(tmp_path, table, variant))
    assert found == {name: FEATURES_TYPES[name] for name in found}
    # Y tienen todas las columnas de las que salen las candidatas reales.
    needed = {DERIVED_FROM.get(name, name) for name in CONFIG.binning.candidates}
    assert needed <= set(found)


@pytest.fixture(scope="module")
def typed_rows(tmp_path_factory):
    """Filas del train leídas como en la ejecución real, con las columnas de A, B y C."""
    root = tmp_path_factory.mktemp("typed")
    path = write_features(root, with_candidates(features_table(3_000)))
    with duckdb.connect() as connection:
        return load_rows(connection, REAL, f"read_parquet('{path.as_posix()}')", REAL.binning.candidates, segment="current")  # fmt: skip


def test_l16_every_real_candidate_is_encoded(typed_rows):
    names = REAL.binning.candidates
    encoder = Encoder.fit(typed_rows, names, REAL)
    matrix = encoder.matrix(typed_rows)
    for i, name in enumerate(names):
        column = typed_rows[name]
        assert np.isnan(matrix[:, i]).sum() == column.null_count(), name
        if name in REAL.binning.binary:
            zero, one = BINARY_VALUES.get(name, BOOLEAN_VALUES)
            codes = column.cast(pl.String).replace_strict({zero: 0.0, one: 1.0})
            np.testing.assert_array_equal(matrix[:, i], codes.to_numpy())
        elif name not in REAL.binning.categorical:
            np.testing.assert_array_equal(matrix[:, i], column.cast(pl.Float32).to_numpy())  # fmt: skip


def test_l17_binary_codes_follow_the_scorecard_bins(typed_rows):
    """El 0 es el primer tramo de la scorecard y el 1, el segundo, con el mismo texto."""
    params = replace(REAL.binning, min_bin_n_event=0)
    text = {n for n in REAL.binning.binary if FEATURES_TYPES.get(n) != "BOOLEAN"}
    assert set(BINARY_VALUES) == text
    for name in REAL.binning.binary:
        if name == "in_forbearance_model":  # constante en el desarrollo sintético
            continue
        variable = fit_segment(typed_rows, params, "current", names=[name]).variables[name]  # fmt: skip
        found = tuple(c for group in variable.groups for c in group)
        assert found == BINARY_VALUES.get(name, BOOLEAN_VALUES), name


def test_l17_binary_codes_match_the_code_that_derives_them():
    for name in set(BINARY_VALUES) & set(DERIVED_COLUMNS):
        found = re.findall(r"THEN '([^']+)'", DERIVED_COLUMNS[name])
        assert tuple(found) == BINARY_VALUES[name]


def test_l18_unexpected_values_are_a_clear_error():
    encoder = Encoder.fit(
        pl.DataFrame({"first_time_homebuyer": ["N", None]}),
        ("first_time_homebuyer",),
        REAL,
    )
    good = pl.DataFrame({"first_time_homebuyer": ["Y", "N", None]})
    np.testing.assert_array_equal(encoder.matrix(good)[:, 0], [1, 0, np.nan])
    for bad in ("9", "y", ""):
        frame = pl.DataFrame({"first_time_homebuyer": ["Y", bad]})
        with pytest.raises(ChallengerError, match="first_time_homebuyer.*N.*Y"):
            encoder.matrix(frame)
    frame = pl.DataFrame({"classic_fico": ["700"]})
    with pytest.raises(ChallengerError, match="classic_fico.*String"):
        Encoder.fit(frame, ("classic_fico",), REAL).matrix(frame)


@pytest.fixture(scope="module")
def wide(tmp_path_factory):
    """Los tres comandos con las 24 candidatas reales y los tipos de la tabla real."""
    root = tmp_path_factory.mktemp("wide")
    for variant in ("main", "strict"):
        table = with_candidates(validation_table(6_000, 2_500, variant))
        write_variant(root / "processed", table, variant)
    block = replace(REAL.validation, bootstrap_replicates=20)
    config = replace(REAL, validation=block)
    paths = (root / "processed", root / "reports", root / "models")
    train(config, *paths)
    train_challenger(config, *paths)
    return validate(config, *paths), root


def test_l16_the_three_commands_run_with_the_real_types(wide):
    report, root = wide
    published = json.loads((root / "reports" / "challenger_models.json").read_text(encoding="utf-8"))  # fmt: skip
    used = {(m["variant"], m["segment"]): m["variables"] for m in published["models"]}
    # El caso que falló: una binaria de texto en la scorecard de `current` y, por tanto, en A.
    assert "num_borrowers_group" in used["a", "current"]
    assert used["b", "current"] == used["b", "delinquent"] == list(CONFIG.binning.candidates)  # fmt: skip
    assert len(used["c", "current"]) == 22
    assert ("oot_normal", "current") in report.results.challengers["lgbm_b"]


def test_l16_pd_score_runs_with_the_real_types(wide):
    _, root = wide
    for variant in ("main", "strict"):
        report = score(REAL, variant, root / "processed", root / "reports", root / "models", band_width=0.25)  # fmt: skip
        path = root / "processed" / "pd_scores" / f"variant={variant}" / "data.parquet"
        assert parquet_types(path) == {
            "loan_id": "VARCHAR", "snapshot_date": "DATE", "segment": "VARCHAR", "hash_bucket": "INTEGER",
            "period": "VARCHAR", "split": "VARCHAR", "pd_scorecard": "DOUBLE", "score_points": "DOUBLE",
            "grade": "TINYINT", "pd_challenger": "DOUBLE",
        }  # fmt: skip
        assert report.rows == pl.scan_parquet(path).select(pl.len()).collect().item()


# --- Variables de cada variante (L02) --------------------------------------------------------------------------------


def fake_cards():
    variables = {
        "classic_fico": SimpleNamespace(neutral_flag=None),
        "orig_dti": SimpleNamespace(neutral_flag="is_relief_refinance"),
    }
    card = SimpleNamespace(binning=SimpleNamespace(variables=variables))
    return {"current": card, "delinquent": card}


def test_l02_variables_of_each_variant():
    cards = fake_cards()
    a, b, c = (variables_for(v, "current", cards, CONFIG) for v in "abc")
    # A recibe el indicador que la scorecard usa para neutralizar el DTI: misma información (decisión 68).
    assert a == ("classic_fico", "orig_dti", "is_relief_refinance")
    assert b == CONFIG.binning.candidates and len(b) == 24
    assert set(b) - set(c) == {"max_delinquency_12m", "months_delinquent_12m"}
    assert segments_of("a") == segments_of("b") == ("current", "delinquent")
    assert segments_of("c") == ("current",)
    assert [model_name(v) for v in "abc"] == ["lgbm_a", "lgbm_b", "lgbm_c"]


def test_l02_forbidden_predictors_are_an_error():
    broken = with_variables(CONFIG, trends=("classic_fico", "orig_upb"))
    with pytest.raises(ChallengerError, match="orig_upb"):
        variables_for("b", "current", fake_cards(), broken)


# --- Ajuste (K06-K08, L03-L06) --------------------------------------------------------------------------------------


def booster_of(frame, config=MIXED, names=NAMES, hyper=ONE):
    encoder = Encoder.fit(frame, names, config)
    return encoder, fit_booster(encoder, frame, hyper, config, "test")


def test_k06_isotonic_is_monotone_and_matches_sklearn():
    rng = np.random.default_rng(1)
    score = np.round(rng.normal(-3, 1.5, 5_000), 3)
    y = (rng.random(5_000) < 1 / (1 + np.exp(-score * 0.7))).astype(int)
    calibration = calibrate(score, y, "test")
    grid = np.linspace(-12, 6, 500)  # también fuera del rango: se recorta
    pds = calibration.pd(grid)
    assert np.all(np.diff(pds) >= 0) and pds.min() >= 0 and pds.max() <= 1
    expected = IsotonicRegression(out_of_bounds="clip").fit(score, y).predict(grid)
    np.testing.assert_allclose(pds, expected, atol=1e-12)
    # La PD media de las filas con las que se calibra es su tasa de default.
    assert calibration.pd(score).mean() == pytest.approx(y.mean(), abs=1e-9)


def test_isotonic_needs_both_classes():
    with pytest.raises(ChallengerError, match="calibr"):
        calibrate(np.array([0.1, 0.2]), np.array([0, 0]), "test")


def test_k07_a_u_shape_is_learned():
    """Sin restricción monótona (decisión 69): el riesgo es alto en los dos extremos."""
    rng = np.random.default_rng(2)
    x = rng.uniform(-3, 3, 12_000)
    frame = panel({"x": x, "z": rng.normal(size=12_000)}, -3 + 0.6 * x**2)
    config = with_variables(TEST_CONFIG, trends=("x", "z"))
    encoder, booster = booster_of(frame, config, ("x", "z"))
    probe = pl.DataFrame({"x": [-2.8, 0.0, 2.8], "z": [0.0] * 3})
    low, middle, high = raw_score(booster, encoder, probe)
    assert low > middle + 1 and high > middle + 1


def test_k08_two_fits_are_identical():
    frame = mixed_frame()
    first, second = (booster_of(frame)[1].model_to_string() for _ in range(2))
    assert first == second


def test_l04_a_fold_does_not_see_its_test_year():
    frame = mixed_frame(12_000)
    fold = cv_folds(MIXED, [2012])[0]
    late = pl.col("snapshot_date") >= fold.test_from
    broken = frame.with_columns(
        default_12m=pl.when(late).then(1).otherwise(pl.col("default_12m")),
        x=pl.when(late).then(99.0).otherwise(pl.col("x")),
    )
    models = [booster_of(fold.split(f)[0])[1].model_to_string() for f in (frame, broken)]  # fmt: skip
    assert models[0] == models[1]


def test_l05_prefixes_equal_a_model_with_that_many_trees():
    frame = mixed_frame(12_000)
    config = small(MIXED, trees=(5, 20), grid={"current": GridConfig((3, 7), (50, 200))})  # fmt: skip
    rows = grid_search(frame, NAMES, "current", config, "test")
    assert len(rows) == 2 * 2 * 2
    fold = cv_folds(config, config.periods.cv_selection_years)[1]
    train, test = fold.split(frame)
    for row in rows:
        if (row.hyper.num_leaves, row.hyper.min_data_in_leaf) != (7, 50):
            continue
        encoder, booster = booster_of(train, config, NAMES, row.hyper)
        y = test["default_12m"].cast(pl.Int64).to_numpy()
        expected = gini(y, raw_score(booster, encoder, test))
        assert row.ginis[1] == pytest.approx(expected, abs=1e-6)


def test_a_segment_too_small_to_split_gives_a_constant_model():
    """En los primeros folds de `delinquent` puede no haber ninguna división posible: Gini 0, no un error."""
    frame = mixed_frame(400)
    encoder, booster = booster_of(frame, hyper=Hyperparameters(7, 5_000, 20))
    score = raw_score(booster, encoder, frame)
    assert len(np.unique(score)) == 1
    rate = frame["default_12m"].mean()
    assert 1 / (1 + np.exp(-score[0])) == pytest.approx(rate, abs=1e-3)


GRID = GridConfig(num_leaves=(7, 31), min_data_in_leaf=(1000, 5000))
TREES = (50, 100, 200)


def grid_rows(best: Hyperparameters | None = None):
    rows = [
        GridRow(Hyperparameters(leaves, data, trees), (0.50,) * 5)
        for leaves in GRID.num_leaves
        for data in GRID.min_data_in_leaf
        for trees in TREES
    ]
    return [replace(r, ginis=(0.52,) * 5) if r.hyper == best else r for r in rows]


def test_l06_ties_go_to_the_simplest_model():
    assert choose(grid_rows()).hyper == Hyperparameters(7, 5000, 50)


@pytest.mark.parametrize(
    ("best", "found", "capacity"),
    [
        ((31, 1000, 200), {"num_leaves", "min_data_in_leaf", "trees"}, {"num_leaves", "min_data_in_leaf", "trees"}),
        ((7, 5000, 50), {"num_leaves", "min_data_in_leaf", "trees"}, set()),  # bordes simples: sin reserva
        ((7, 5000, 100), {"num_leaves", "min_data_in_leaf"}, set()),  # 100 árboles es interior
        ((7, 5000, 200), {"num_leaves", "min_data_in_leaf", "trees"}, {"trees"}),
        ((31, 5000, 100), {"num_leaves", "min_data_in_leaf"}, {"num_leaves"}),
        ((7, 1000, 100), {"num_leaves", "min_data_in_leaf"}, {"min_data_in_leaf"}),
    ],
)  # fmt: skip
def test_l06_edges_and_capacity(best, found, capacity):
    """Todo borde es un hallazgo; solo los que limitan la complejidad activan la reserva (decisiones 69 y 70)."""
    hyper = Hyperparameters(*best)
    result = edges(grid_rows(hyper), GRID, TREES)
    assert {e.parameter for e in result} == found
    assert {e.parameter for e in result if e.capacity} == capacity
    assert all(e.gain_pp == pytest.approx(2.0) for e in result)
    if "trees" in found:
        trees = next(e for e in result if e.parameter == "trees")
        assert trees.neighbour == 100


def test_nulls_where_the_model_has_none_are_reported():
    """LightGBM trata como 0 un nulo en una columna que no tenía nulos al ajustar (decisión 72)."""
    encoder, booster = booster_of(mixed_frame())
    assert nulls_as_zero(booster, encoder) == (
        "z",
        "flag",
    )  # x tenía nulos; kind es categórica
    probe = pl.DataFrame({"x": [0.0], "z": [None], "flag": [True], "kind": ["a"]}, schema_overrides={"z": pl.Float64})  # fmt: skip
    zero = probe.with_columns(z=pl.lit(0.0))
    assert raw_score(booster, encoder, probe) == raw_score(booster, encoder, zero)


# --- Forma e historial (L07 y L08) ----------------------------------------------------------------------------------


def scorecard_gini(frame, test, config, names):
    binning = fit_segment(frame, config.binning, "current", names)
    y = frame["default_12m"].cast(pl.Int64).to_numpy()
    fit = fit_logit(binning.woe_matrix(frame, names), y, "test")
    return gini(
        test["default_12m"].cast(pl.Int64).to_numpy(),
        fit.score(binning.woe_matrix(test, names)),
    ), binning


def challenger_gini(frame, test, config, names, hyper):
    encoder, booster = booster_of(frame, config, names, hyper)
    y = test["default_12m"].cast(pl.Int64).to_numpy()
    return gini(y, raw_score(booster, encoder, test)), encoder, booster


@pytest.fixture(scope="module")
def xor():
    """El riesgo depende solo de la combinación de `x` y `z`; `w` es ruido."""

    def table(seed, interaction):
        rng = np.random.default_rng(seed)
        x, z, w = rng.uniform(-1, 1, (3, 40_000))
        logit = 2.5 * np.sign(x * z) if interaction else 1.5 * x + 1.5 * z
        return panel({"x": x, "z": z, "w": w}, -2 + logit, seed)

    config = with_variables(TEST_CONFIG, trends=("x", "z", "w"))
    return config, {k: (table(1, k), table(2, k)) for k in (True, False)}


def test_l07_an_interaction_is_form_the_scorecard_lacks(xor):
    config, tables = xor
    names, hyper = ("x", "z", "w"), Hyperparameters(15, 200, 100)
    train, test = tables[True]
    card, _ = scorecard_gini(train, test, config, names)
    value, encoder, booster = challenger_gini(train, test, config, names, hyper)
    assert value > card + 0.30
    result = explain(booster, encoder, train, small(config, shap=replace(config.challenger.shap, top_pairs=3)))  # fmt: skip
    assert result.pairs[0][:2] == ("x", "z")
    assert result.pairs[0][2] > 5 * result.pairs[1][2]
    # Sin interacción, las mismas variables no dan ventaja apreciable.
    train, test = tables[False]
    card, _ = scorecard_gini(train, test, config, names)
    value, *_ = challenger_gini(train, test, config, names, hyper)
    assert abs(value - card) < 0.03


@pytest.fixture(scope="module")
def rare_history():
    def table(seed):
        rng = np.random.default_rng(seed)
        x = rng.normal(size=60_000)
        months = np.where(rng.random(60_000) < 0.03, rng.integers(1, 4, 60_000), 0)
        return panel(
            {"x": x, "months": months.astype(float)},
            -3.5 + 0.5 * x + np.where(months > 0, 3.0, 0.0),
            seed,
        )

    return table(1), table(2)


def test_l08_rare_history_is_lost_in_one_bin_but_not_by_the_challenger(rare_history):
    """El hallazgo de la decisión 71: con menos del 5 % de filas distintas de 0, el binning numérico deja un tramo."""
    train, test = rare_history
    config = with_variables(TEST_CONFIG, trends=("x", "months"))
    _, binning = scorecard_gini(train, test, config, ("x", "months"))
    values = [b for b in binning.variables["months"].bins if b.label != "Missing"]
    assert len(values) == 1
    hyper = Hyperparameters(7, 200, 60)
    b, *_ = challenger_gini(train, test, config, ("x", "months"), hyper)
    c, *_ = challenger_gini(train, test, config, ("x",), hyper)
    assert b - c > 0.05


# --- SHAP (L09) -----------------------------------------------------------------------------------------------------


def test_l09_interactions_add_up_with_categories_and_nulls():
    frame = mixed_frame()
    encoder, booster = booster_of(frame)
    result = explain(booster, encoder, frame, MIXED)
    assert {name for name, _ in result.importance} == set(NAMES)
    values = [v for _, v in result.importance]
    assert values == sorted(values, reverse=True) and values[-1] > 0
    assert len(result.pairs) == 3
    assert explain(booster, encoder, frame, MIXED) == result  # submuestra fija


def test_l09_code_zero_breaks_the_sum_and_is_detected():
    """`shap` calcula 1 << (código − 1): con el código 0, las interacciones saldrían mal sin avisar."""
    frame = mixed_frame()
    encoder = Encoder.fit(frame, NAMES, MIXED)
    x = encoder.matrix(frame)
    x[:, 2] -= 1
    y = frame["default_12m"].cast(pl.Int64).to_numpy()
    params = {"objective": "binary", "num_leaves": 7, "min_data_in_leaf": 50, "verbosity": -1}  # fmt: skip
    data = lgb.Dataset(x, label=y, categorical_feature=[2], params=params)
    booster = lgb.train(params, data, 20)
    with pytest.raises(ChallengerError, match="SHAP"):
        interaction_values(booster, x[:200])


# --- Comando (L03 y L15) --------------------------------------------------------------------------------------------

OUTPUTS = {
    "challenger_models.json", "challenger_grid.csv", "challenger_shap.csv", "challenger_interactions.csv",
    "challenger_shap.png", "challenger_summary.md",
}  # fmt: skip
MODELS = {
    f"challenger_{v}_{s}{end}"
    for v in "abc"
    for s in segments_of(v)
    for end in (".txt", "_isotonic.json")
}


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = tmp_path_factory.mktemp("challenger")
    write_features(root / "processed", features_table())
    for mode in ("full", "dev"):
        config = challenger_config(CONFIG, mode)
        train(config, root / "processed", root / "reports", root / "models")
    return root


@pytest.fixture(scope="module")
def trained(root, tmp_path_factory):
    out = tmp_path_factory.mktemp("trained")
    messages = []
    run(root, out, progress=messages.append)
    return out, messages


def run(root, out, processed=None, mode="full", **options):
    for name in ("reports", "models"):
        shutil.copytree(root / name, out / name, dirs_exist_ok=True)
    return train_challenger(
        challenger_config(CONFIG, mode),
        processed or root / "processed",
        out / "reports",
        out / "models",
        **options,
    )


def test_outputs_without_ids_or_counts(root, trained):
    out, _ = trained
    before = {p.name for p in (root / "reports").iterdir()}
    assert {p.name for p in (out / "reports").iterdir()} - before == OUTPUTS
    models = {p.name for p in (out / "models").glob("challenger_*")}
    assert models == MODELS
    ids = re.compile(r"F\d{2}Q\d\d{7}")
    for name in OUTPUTS - {"challenger_shap.png"}:
        text = (out / "reports" / name).read_text(encoding="utf-8")
        assert not ids.search(text), name
    grid = (out / "reports" / "challenger_grid.csv").read_text(encoding="utf-8")
    header, *rows = grid.splitlines()
    assert len(rows) == 5 * 8  # 5 modelos, 2 × 2 × 2 combinaciones
    assert header.startswith("variant,segment,num_leaves,min_data_in_leaf,trees,gini_mean")  # fmt: skip
    assert sum(r.endswith("true") for r in rows) == 5


def test_progress_names_variant_segment_combination_and_fold(trained):
    """La ejecución real dura horas: la terminal tiene que decir por dónde va."""
    _, messages = trained
    fits = [m for m in messages if "fold" in m]
    assert len(fits) == 5 * 4 * 5  # modelos × combinaciones × folds
    assert re.search(
        r"ajuste 1/105.*LGBM-A, current.*fold 2006 \(1/5\).*combinacion 1/4 \(num_leaves=3, min_data_in_leaf=50\)",
        fits[0],
    )
    assert "ajuste 104/105" in fits[-1]
    final = [m for m in messages if "ajuste final" in m]
    assert len(final) == 5 and "ajuste 105/105" in final[-1]
    "\n".join(messages).encode("cp1252")


@pytest.mark.slow
def test_l03_only_train_and_calibration_are_used(root, trained, tmp_path):
    """Corromper el test, el OOT y los buckets sin usar no cambia nada; corromper la calibración, solo la isotónica."""
    out, _ = trained
    table = features_table()
    roles = challenger_config(CONFIG).sampling.roles
    bucket = pl.col("loan_id").map_elements(hash_bucket, return_dtype=pl.Int64)

    def corrupt(where):
        return table.with_columns(
            # Invertido donde `where`.
            default_12m=pl.when(where)
            .then(1 - pl.col("default_12m"))
            .otherwise(pl.col("default_12m"))
            .cast(pl.Int8),
            ltv_indexed=pl.when(where).then(999.0).otherwise(pl.col("ltv_indexed")),
        )

    def inside(role):
        low, high = roles[role]
        return (bucket >= low) & (bucket < high)

    late = pl.DataFrame(table.head(400)).with_columns(
        loan_id=pl.lit("X") + pl.col("loan_id"),
        snapshot_date=pl.lit(date(2022, 3, 1)),
        ltv_indexed=pl.lit(500.0),
    )
    unused = pl.concat([corrupt(~(inside("train") | inside("calibration"))), late])
    write_features(tmp_path / "a" / "processed", unused)
    run(root, tmp_path / "a", processed=tmp_path / "a" / "processed")
    for name in OUTPUTS:
        assert (tmp_path / "a" / "reports" / name).read_bytes() == (
            out / "reports" / name
        ).read_bytes(), name

    write_features(tmp_path / "b" / "processed", corrupt(inside("calibration")))
    run(root, tmp_path / "b", processed=tmp_path / "b" / "processed")
    for name in MODELS:
        same = (tmp_path / "b" / "models" / name).read_bytes() == (
            out / "models" / name
        ).read_bytes()
        assert same == name.endswith(".txt"), name


def loaded(out, config=None):
    config = config or challenger_config(CONFIG)
    cards, _ = load_models(config, out / "reports", out / "models")
    return load_challengers(config, out / "reports", out / "models", cards)


def test_models_survive_the_round_trip(root, trained):
    out, _ = trained
    models = loaded(out)
    assert set(models) == {(v, s) for v in "abc" for s in segments_of(v)}
    model = models["b", "current"]
    frame = features_table(2_000, seed=9).with_columns(
        num_units_group=pl.when(pl.col("num_units") == 1).then(pl.lit("1")).otherwise(pl.lit("2-4"))
    )  # fmt: skip
    score = model.score(frame)
    assert np.array_equal(score, np.round(score, 3))
    pds = model.pd(score)
    assert pds.min() >= 0 and pds.max() <= 1
    assert model.explanation.importance and model.edges
    published = json.loads((out / "reports" / "challenger_models.json").read_text(encoding="utf-8"))  # fmt: skip
    assert published["libraries"]["lightgbm"] == lgb.__version__
    assert published["settings"]["trees"] == CHALLENGER_BLOCK["trees"]


@pytest.mark.parametrize("name", ["challenger_b_current.txt", "challenger_a_delinquent_isotonic.json"])  # fmt: skip
def test_l15_only_the_published_challenger_is_accepted(trained, tmp_path, name):
    out, _ = trained
    shutil.copytree(out, tmp_path / "x")
    path = tmp_path / "x" / "models" / name
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(InputError, match=name):
        loaded(tmp_path / "x")
    path.unlink()
    with pytest.raises(InputError, match=name):
        loaded(tmp_path / "x")


def test_l15_other_grid_or_other_scorecard_is_rejected(trained):
    out, _ = trained
    config = challenger_config(CONFIG)
    with pytest.raises(InputError, match="configuración"):
        loaded(out, small(config, trees=(5, 10)))
    # Con otros hilos el resultado es el mismo: no obliga a reentrenar.
    assert loaded(out, small(config, num_threads=1))
    cards, _ = load_models(config, out / "reports", out / "models")
    with pytest.raises(InputError, match="variables"):
        load_challengers(
            config, out / "reports", out / "models", {**cards, "current": fake_cards()["current"]}
        )  # fmt: skip


def test_missing_scorecard_returns_2_and_writes_nothing(root, tmp_path, capsys):
    argv = [
        "--config", str(REPO / "configs" / "phase2.yaml"), "--mode", "dev", "--processed-dir",
        str(root / "processed"), "--report-dir", str(tmp_path / "r"), "--models-dir", str(tmp_path / "m"),
    ]  # fmt: skip
    assert main(argv) == 2
    assert "pd.train" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()
