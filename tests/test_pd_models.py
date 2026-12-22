"""Scorecards logísticas (docs/SPEC_fase2.md §11.7; decisiones 46, 47, 49, 60, 62 y 63).

Los datos son sintéticos: o la tabla de `fixtures.pd_train` con el binning real, o tramos construidos a mano cuando el
test necesita controlar el WoE. K06-K08 (isotónica y LightGBM) llegarán con el retador.
"""

import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fixtures.pd_train import features_table, train_config

from mortgage_stress_test.pd import scorecard as scorecard_module
from mortgage_stress_test.pd import selection as selection_module
from mortgage_stress_test.pd.binning import (
    Bin,
    SegmentBinning,
    VariableBinning,
    fit_segment,
)
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.scorecard import (
    ScorecardError,
    fit_scorecard,
    grade,
    read_scorecard,
    score_points,
    scorecard_dict,
)
from mortgage_stress_test.pd.selection import fit_logit

REPO = Path(__file__).parents[1]
CONFIG = train_config(load_phase2_config(REPO / "configs" / "phase2.yaml"))
NAMES = ("ltv_indexed", "classic_fico", "orig_dti")


@pytest.fixture(scope="module")
def frame():
    table = features_table(n_loans=4_000).filter(pl.col("segment") == "current")
    return table.with_columns(num_units_group=pl.col("num_units").cast(pl.String))


@pytest.fixture(scope="module")
def binning(frame):
    return fit_segment(frame, CONFIG.binning, "current", names=NAMES)


@pytest.fixture(scope="module")
def card(binning, frame):
    return fit_scorecard(binning, frame, NAMES, CONFIG)


def by_hand(effects: dict[str, float], n: int = 4_000, seed: int = 0, twin=False):
    """Variables categóricas con WoE −1, 0 y 1 fijados a mano, y default con logit −1,5 + Σ efecto·WoE. Cada préstamo es
    una fila. Con `twin`, la segunda variable copia a la primera salvo un 5 % de las filas."""
    rng = np.random.default_rng(seed)
    woes = np.array([-1.0, 0.0, 1.0])
    index = {name: rng.integers(0, 3, n) for name in effects}
    if twin:
        first, second = list(effects)[:2]
        index[second] = np.where(rng.random(n) < 0.05, index[second], index[first])
    z = -1.5 + sum(e * woes[index[name]] for name, e in effects.items())
    frame = pl.DataFrame(
        {
            "loan_id": [f"L{i}" for i in range(n)],
            "default_12m": rng.random(n) < 1 / (1 + np.exp(-z)),
            **{name: [str(i) for i in index[name]] for name in effects},
        }
    )
    variables = {
        name: VariableBinning(
            name,
            "categorical",
            None,
            tuple(Bin(str(i), "regular", 0, 0, 0, w, 0.0) for i, w in enumerate(woes)),
            groups=(("0",), ("1",), ("2",)),
        )
        for name in effects
    }
    return SegmentBinning("current", n, n, 0, variables), frame


# --- Ajuste (K01, K02) ----------------------------------------------------------------------------------------------


def test_k01_mean_pd_equals_the_observed_rate(card, frame):
    observed = frame["default_12m"].cast(pl.Float64).mean()
    assert card.predict(frame).mean() == pytest.approx(observed, abs=1e-6)


def test_all_coefficients_are_negative(card):
    assert [c.name for c in card.coefficients] == list(NAMES)
    assert all(c.coefficient < 0 for c in card.coefficients)
    assert all(1 <= c.vif < 5 for c in card.coefficients)


def test_k02_repeated_loans_need_clustered_errors():
    """Cada préstamo repetido 4 veces no aporta información nueva. El error sin agrupar cree que sí y sale la mitad de lo
    que debe; el agrupado queda casi igual que con una sola fila por préstamo."""
    binning, single = by_hand({"a": -0.8, "b": -0.5})
    repeated = pl.concat([single] * 4)
    one = fit_scorecard(binning, single, ("a", "b"), CONFIG).coefficients
    four = fit_scorecard(binning, repeated, ("a", "b"), CONFIG).coefficients
    for c1, c4 in zip(one, four, strict=True):
        assert c4.coefficient == pytest.approx(c1.coefficient, abs=1e-6)
        assert c4.std_error > c4.std_error_naive
        assert c4.std_error_naive == pytest.approx(c1.std_error_naive / 2, rel=1e-3)
        assert c4.std_error == pytest.approx(c1.std_error, rel=1e-2)


def test_clustered_error_is_the_sandwich_computed_by_hand(card, binning, frame):
    """V = A⁻¹·B·A⁻¹ con A = Σ p(1−p)·x·x' y B = Σ por préstamo de (Σ (y−p)·x)(Σ (y−p)·x)', con la corrección de muestra
    finita G/(G−1)·(N−1)/(N−K)."""
    x = np.column_stack([np.ones(frame.height), binning.woe_matrix(frame, NAMES)])
    y = frame["default_12m"].cast(pl.Float64).to_numpy()
    p = card.predict(frame)
    bread = np.linalg.inv((x * (p * (1 - p))[:, None]).T @ x)
    codes = np.unique(frame["loan_id"].to_numpy(), return_inverse=True)[1]
    sums = np.zeros((codes.max() + 1, x.shape[1]))
    np.add.at(sums, codes, x * (y - p)[:, None])
    (n, k), g = x.shape, len(sums)
    v = bread @ (sums.T @ sums) @ bread * g / (g - 1) * (n - 1) / (n - k)
    published = [card.intercept.std_error, *(c.std_error for c in card.coefficients)]
    np.testing.assert_allclose(published, np.sqrt(np.diag(v)), rtol=1e-6)
    naive = [
        card.intercept.std_error_naive,
        *(c.std_error_naive for c in card.coefficients),
    ]
    np.testing.assert_allclose(naive, np.sqrt(np.diag(bread)), rtol=1e-6)


def differences(card, binning, frame) -> float:
    """Mayor diferencia entre los coeficientes de statsmodels y los de scikit-learn."""
    y = frame["default_12m"].cast(pl.Int64).to_numpy()
    fit = fit_logit(binning.woe_matrix(frame, NAMES), y, "test")
    ours = np.array(
        [card.intercept.coefficient, *(c.coefficient for c in card.coefficients)]
    )
    return float(np.abs(ours - np.r_[fit.intercept, fit.coefficients]).max())


def test_selection_and_final_model_have_the_same_coefficients(card, binning, frame):
    """El forward (scikit-learn, `alpha=0.0`) y el modelo final (statsmodels) son el mismo logit sin penalización."""
    assert differences(card, binning, frame) < 1e-6


def test_that_comparison_fails_with_a_penalty(card, binning, frame, monkeypatch):
    """Control negativo: con el `alpha=1.0` que scikit-learn trae por defecto, la comparación anterior falla, y con
    holgura. Si alguien quitara el `alpha=0.0`, el test de arriba lo vería."""
    monkeypatch.setattr(selection_module, "NO_PENALTY", 1.0)
    assert differences(card, binning, frame) > 1e-4


# --- Lo que bloquea y lo que solo se informa (decisiones 60 y 62) ---------------------------------------------------


def test_not_significant_variable_stays_and_is_a_finding():
    binning, frame = by_hand({"strong": -0.9, "weak": -0.03}, n=2_000, seed=3)
    card = fit_scorecard(binning, frame, ("strong", "weak"), CONFIG)
    strong, weak = card.coefficients
    assert weak.coefficient < 0 and weak.p_value > 0.05
    assert weak.ci_low < 0 < weak.ci_high
    assert strong.p_value < 0.05
    assert len(card.findings) == 1
    assert "weak" in card.findings[0] and "decisión 62" in card.findings[0]


def test_wrong_sign_is_an_error():
    binning, frame = by_hand({"good": -0.9, "bad": 0.9})
    with pytest.raises(ScorecardError, match="signo.*bad"):
        fit_scorecard(binning, frame, ("good", "bad"), CONFIG)


def test_vif_above_the_limit_is_an_error():
    binning, frame = by_hand({"a": -0.6, "b": -0.6}, twin=True)
    with pytest.raises(ScorecardError, match="VIF"):
        fit_scorecard(binning, frame, ("a", "b"), CONFIG)


def test_non_convergence_is_an_error(monkeypatch):
    monkeypatch.setattr(scorecard_module, "MAX_ITER", 1)
    binning, frame = by_hand({"a": -0.8})
    with pytest.raises(ScorecardError, match="no converge"):
        fit_scorecard(binning, frame, ("a",), CONFIG)


# --- Escala y puntos (K03-K05) --------------------------------------------------------------------------------------


def test_k03_grades_at_the_limits_of_the_scale():
    pd_values = np.array([0.0, 0.0005, 0.00051, 0.001, 0.512, 0.5121, 1.0])
    assert grade(pd_values, CONFIG.master_scale).tolist() == [1, 1, 2, 2, 11, 12, 12]


def test_k04_points_at_known_odds():
    log_odds = np.array([-math.log(50), -math.log(100), -math.log(25)])
    points = score_points(log_odds, CONFIG.scorecard_points)
    np.testing.assert_allclose(points, [600, 620, 580], atol=1e-9)


def test_k05_bin_points_add_up_to_the_score(card, frame):
    """También para el DTI de las Relief Refinance (WoE 0) y para un valor no visto al ajustar."""
    extra = frame.head(2).with_columns(ltv_indexed=pl.lit(None, dtype=pl.Float64))
    rows = pl.concat([frame, extra])
    total = np.zeros(rows.height)
    for name in NAMES:
        points = np.array([*card.bin_points(name), card.neutral_points])
        total += points[card.binning.variables[name].bin_index(rows)]  # −1: el neutro
    expected = score_points(card.log_odds(rows), CONFIG.scorecard_points)
    np.testing.assert_allclose(total, expected, atol=1e-9)
    rr = card.binning.variables["orig_dti"].bins[-1]
    assert rr.kind == "relief_refinance"
    assert card.bin_points("orig_dti")[-1] == pytest.approx(card.neutral_points)


def test_more_points_is_less_risk(card, frame):
    points = score_points(card.log_odds(frame), CONFIG.scorecard_points)
    pd_values = card.predict(frame)
    order = np.argsort(points)
    assert np.all(np.diff(pd_values[order]) <= 1e-12)


# --- JSON -----------------------------------------------------------------------------------------------------------


def test_json_has_woe_and_points_for_every_bin(card):
    """Publicada completa cuando no queda ninguna celda pequeña (decisión 63)."""
    content = json.loads(json.dumps(scorecard_dict(card, "full"), allow_nan=False))
    assert [v["name"] for v in content["variables"]] == list(NAMES)
    for variable in content["variables"]:
        vb = card.binning.variables[variable["name"]]
        assert [b["label"] for b in variable["bins"]] == [b.label for b in vb.bins]
        assert all(b["woe"] is not None for b in variable["bins"])
        assert all(b["points"] is not None for b in variable["bins"])
    assert len(content["master_scale"]) == 12
    assert content["master_scale"][0]["grade"] == 1
    assert content["mode"] == "full"


def test_json_hides_the_woe_and_points_of_the_hidden_bins(card):
    content = scorecard_dict(card, "full", hidden={"classic_fico": {0, 2}})
    for variable in content["variables"]:
        for i, b in enumerate(variable["bins"]):
            is_hidden = variable["name"] == "classic_fico" and i in (0, 2)
            assert (b["woe"] is None) == (b["points"] is None) == is_hidden
            assert b["hidden"] == is_hidden


def test_json_is_enough_to_score(card, binning, frame):
    """`pd.score` solo tendrá el JSON completo: con sus tramos y coeficientes se recupera la PD."""
    content = json.loads(json.dumps(scorecard_dict(card, "full")))
    z = np.full(frame.height, content["intercept"]["coefficient"])
    for v in content["variables"]:
        rebuilt = VariableBinning(
            v["name"],
            v["kind"],
            v["trend"],
            tuple(
                Bin(b["label"], b["kind"], 0, 0, 0, b["woe"], 0.0) for b in v["bins"]
            ),
            splits=tuple(v["splits"]),
            groups=tuple(tuple(g) for g in v["groups"]),
            neutral_flag=v["neutral_flag"],
            missing_in=v["missing_in"],
        )
        z += v["coefficient"] * rebuilt.transform(frame)
    np.testing.assert_allclose(1 / (1 + np.exp(-z)), card.predict(frame), atol=1e-9)


def test_small_samples_are_masked_in_the_json(card):
    tiny = replace(
        card, binning=replace(card.binning, rows=20, loans=5, events=8, event_loans=2)
    )
    sample = scorecard_dict(tiny, "full")["sample"]
    assert sample == {"rows": "<10", "loans": "<10", "defaults": "<10"}


# --- Lectura de `models/` -------------------------------------------------------------------------------------------


def test_saved_scorecard_gives_the_same_pd(tmp_path):
    """Con el FICO nulo fusionado (decisión 63) y las Relief Refinance con WoE 0 en el DTI."""
    table = features_table(n_loans=6_000).filter(pl.col("segment") == "current")
    binning = fit_segment(table, CONFIG.binning, "current", names=NAMES)
    assert binning.variables["classic_fico"].missing_in is not None
    assert table["is_relief_refinance"].any()
    model = fit_scorecard(binning, table, NAMES, CONFIG)
    path = tmp_path / "card.json"
    path.write_text(json.dumps(scorecard_dict(model, "full")), encoding="utf-8")
    loaded, mode = read_scorecard(path)
    assert (mode, loaded.segment, loaded.names) == ("full", "current", NAMES)
    assert loaded.master_scale == CONFIG.master_scale
    assert loaded.points == CONFIG.scorecard_points
    np.testing.assert_allclose(
        loaded.predict(table), model.predict(table), atol=1e-9, rtol=0
    )


def test_unseen_category_is_neutral_after_reading(tmp_path):
    binning, table = by_hand({"a": -0.8, "b": -0.5})
    model = fit_scorecard(binning, table, ("a", "b"), CONFIG)
    path = tmp_path / "card.json"
    path.write_text(json.dumps(scorecard_dict(model, "dev")), encoding="utf-8")
    loaded, mode = read_scorecard(path)
    assert mode == "dev"
    row = pl.DataFrame({"a": ["nueva", None], "b": ["nueva", None]})
    neutral = 1 / (1 + math.exp(-model.intercept.coefficient))
    assert loaded.predict(row) == pytest.approx([neutral, neutral], abs=1e-9)


@pytest.mark.parametrize("damage", ["no es json", "{}", "hidden"])
def test_a_scorecard_that_cannot_be_used_is_an_error(tmp_path, card, damage):
    """Una scorecard publicada con tramos ocultos no sirve para puntuar: para eso está la de `models/`."""
    if damage == "hidden":
        damage = json.dumps(scorecard_dict(card, "full", {"orig_dti": {0}}))
    path = tmp_path / "card.json"
    path.write_text(damage, encoding="utf-8")
    with pytest.raises(ScorecardError, match="card.json"):
        read_scorecard(path)
