"""Filtros previos y selección forward (docs/SPEC_fase2.md §11.6; decisiones 43, 44, 56, 60 y 61).

Casi todos los tests construyen los tramos a mano (sin optbinning): así el IV, el PSI y la correlación de cada
variable son los que el test decide, y cada filtro se prueba aislado. El forward se prueba con matrices de WoE sintéticas: solo el test B10 y el de punta a
punta de los filtros usan el binning real.
"""

import math
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fixtures.pd_binning import yearly
from scipy.stats import spearmanr

from mortgage_stress_test.pd import selection as selection_module
from mortgage_stress_test.pd.binning import (
    Bin,
    SegmentBinning,
    VariableBinning,
    fit_segment,
)
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.filters import (
    CANDIDATE,
    FORCED,
    OUT_F1,
    OUT_F2,
    OUT_F3,
    PSI_FLOOR,
    apply_filters,
    psi,
    psi_by_year,
    spearman_matrix,
    vif,
)
from mortgage_stress_test.pd.selection import (
    ADDED,
    BELOW_GAIN,
    FORCED_STEP,
    NOT_BEST,
    OUT_SIGN,
    OUT_VIF,
    FoldData,
    SelectionData,
    SelectionError,
    fit_logit,
    forward,
    gini,
    selection_data,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
SELECTION = (
    CONFIG.selection
)  # min_iv 0,02; max_psi 0,25; max_abs_corr 0,7; forced [ltv_indexed]
YEARS = range(2003, 2013)


def variable(name: str, categories: list[str], iv: float) -> VariableBinning:
    """Variable con un tramo por categoría, WoE = posición del tramo (monótono) e IV total `iv`. Los recuentos no
    intervienen en los filtros."""
    bins = tuple(
        Bin(c, "regular", 0, 0, 0, float(i), iv / len(categories))
        for i, c in enumerate(categories)
    )
    return VariableBinning(
        name, "categorical", None, bins, groups=tuple((c,) for c in categories)
    )


def segment(*variables: VariableBinning) -> SegmentBinning:
    return SegmentBinning("current", 0, 0, 0, {v.name: v for v in variables})


def snapshot_dates(n_per_year: int) -> list[date]:
    return [date(y, 6, 1) for y in YEARS for _ in range(n_per_year)]


def two_categories(shares_a: dict[int, float], n_per_year: int = 1_000) -> list[str]:
    """Columna con A/B; en el año y, la proporción de A es `shares_a.get(y, 0.5)`."""
    values = []
    for y in YEARS:
        n_a = round(shares_a.get(y, 0.5) * n_per_year)
        values += ["A"] * n_a + ["B"] * (n_per_year - n_a)
    return values


def correlated(n: int, swap: float, seed: int) -> tuple[list[str], list[str]]:
    """Dos columnas con 5 categorías ordenadas: la segunda copia la primera salvo un `swap` de filas al azar."""
    rng = np.random.default_rng(seed)
    a = rng.integers(0, 5, n)
    b = np.where(rng.random(n) < swap, rng.integers(0, 5, n), a)
    return [str(v) for v in a], [str(v) for v in b]


CATS5 = ["0", "1", "2", "3", "4"]


# --- Medidas --------------------------------------------------------------------------------------------------------


def test_s02_psi_by_hand():
    # (0,25 − 0,5)·ln(0,25/0,5) + (0,75 − 0,5)·ln(0,75/0,5) = 0,25·ln 2 + 0,25·ln 1,5
    expected = 0.25 * math.log(2) + 0.25 * math.log(1.5)
    assert psi([0.5, 0.5], [0.25, 0.75]) == pytest.approx(expected, abs=1e-12)
    assert psi([0.3, 0.7], [0.3, 0.7]) == 0.0


def test_psi_floor_on_an_empty_bin():
    # Un tramo vacío en el año: se usa el suelo en lugar de ln(0).
    expected = (PSI_FLOOR - 0.1) * math.log(PSI_FLOOR / 0.1) + (1 - 0.9) * math.log(
        1 / 0.9
    )
    assert psi([0.1, 0.9], [0.0, 1.0]) == pytest.approx(expected, abs=1e-12)
    assert math.isfinite(psi([0.1, 0.9], [0.0, 1.0]))


def test_psi_by_year_uses_the_bin_distribution_of_each_year():
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(1_000), "v": two_categories({2005: 0.22})}
    )
    by_year = psi_by_year(variable("v", ["A", "B"], 0.1), data)
    assert sorted(by_year) == list(YEARS)
    overall_a = (9 * 500 + 220) / 10_000
    # Tercera posición: lo no visto, vacío en los dos (suelo en ambos, aporta 0).
    assert by_year[2005] == pytest.approx(
        psi([overall_a, 1 - overall_a, 0], [0.22, 0.78, 0]), abs=1e-12
    )
    assert by_year[2004] == pytest.approx(
        psi([overall_a, 1 - overall_a, 0], [0.5, 0.5, 0]), abs=1e-12
    )


def test_spearman_with_ties_by_hand():
    # Rangos medios: x = [1, 2,5, 2,5, 4], y = [1,5, 1,5, 3,5, 3,5].
    # Pearson de los rangos: Σ dx·dy = 3; ‖dx‖ = √4,5; ‖dy‖ = 2 → ρ = 3 / (2·√4,5) = 1/√2.
    matrix = np.array([[1, 1], [2, 1], [2, 2], [3, 2]], dtype=float)
    rho = spearman_matrix(matrix)
    assert rho[0, 1] == pytest.approx(1 / math.sqrt(2), abs=1e-12)
    assert rho[0, 1] == pytest.approx(
        spearmanr(matrix[:, 0], matrix[:, 1]).statistic, abs=1e-12
    )
    assert np.allclose(np.diag(rho), 1.0)


def test_spearman_of_a_constant_column_is_zero():
    matrix = np.array([[1, 5], [2, 5], [3, 5]], dtype=float)
    assert spearman_matrix(matrix)[0, 1] == 0.0


def test_vif_by_hand_with_three_variables():
    rng = np.random.default_rng(0)
    x1 = rng.normal(size=2_000)
    x2 = x1 + 0.5 * rng.normal(size=2_000)
    x3 = rng.normal(size=2_000)
    matrix = np.column_stack([x1, x2, x3])
    by_hand = []
    for j in range(3):
        others = np.column_stack([np.ones(2_000), np.delete(matrix, j, axis=1)])
        coef, *_ = np.linalg.lstsq(others, matrix[:, j], rcond=None)
        residual = matrix[:, j] - others @ coef
        r2 = 1 - residual.var() / matrix[:, j].var()
        by_hand.append(1 / (1 - r2))
    assert vif(matrix) == pytest.approx(by_hand, rel=1e-9)
    assert vif(matrix)[0] > 4 and vif(matrix)[2] < 1.1  # x2 ≈ x1: VIF 1/(1 − 0,8) = 5


def test_vif_of_one_or_no_variable():
    assert vif(np.ones((5, 1))).tolist() == [1.0]
    assert vif(np.empty((5, 0))).size == 0


# --- F1-F3 ----------------------------------------------------------------------------------------------------------


def test_s01_low_iv_is_out_by_f1():
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(100), "weak": two_categories({}, 100)}
    )
    result = apply_filters(segment(variable("weak", ["A", "B"], 0.01)), data, SELECTION)
    v = result.variables["weak"]
    assert (v.f1, v.status, v.f3) == (False, OUT_F1, None)
    assert v.iv == pytest.approx(0.01)
    assert result.survivors == ()


def test_s03_psi_above_the_limit_in_one_year_is_out_by_f2():
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(1_000), "drift": two_categories({2005: 0.22})}
    )
    result = apply_filters(segment(variable("drift", ["A", "B"], 0.3)), data, SELECTION)
    v = result.variables["drift"]
    assert v.max_psi == pytest.approx(0.29, abs=0.01)  # ≈ 0,3 en 2005, ≈ 0 el resto
    assert (v.max_psi_year, v.f1, v.f2, v.status) == (2005, True, False, OUT_F2)


def test_s04_forced_variable_stays_with_high_psi_and_low_iv():
    data = pl.DataFrame(
        {
            "snapshot_date": snapshot_dates(1_000),
            "ltv_indexed": two_categories({2005: 0.1}),
        }
    )
    result = apply_filters(
        segment(variable("ltv_indexed", ["A", "B"], 0.01)), data, SELECTION
    )
    v = result.variables["ltv_indexed"]
    assert v.max_psi > 0.4
    assert (v.forced, v.f1, v.f2, v.status) == (True, False, False, FORCED)
    assert "IV" in v.finding and "PSI" in v.finding
    assert result.survivors == ("ltv_indexed",)
    assert result.findings and result.findings[0].startswith("ltv_indexed:")


def test_s04b_forced_wins_the_correlation_even_with_less_iv():
    a, b = correlated(10_000, swap=0.1, seed=1)
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(1_000), "ltv_indexed": a, "orig_ltv": b}
    )
    binning = segment(
        variable("ltv_indexed", CATS5, 0.10), variable("orig_ltv", CATS5, 0.50)
    )
    result = apply_filters(binning, data, SELECTION)
    ltv, orig = result.variables["ltv_indexed"], result.variables["orig_ltv"]
    assert orig.max_corr > 0.85
    assert (orig.status, orig.f3, orig.max_corr_with) == (OUT_F3, False, "ltv_indexed")
    assert (ltv.status, ltv.f3, ltv.finding) == (FORCED, True, "")
    assert result.correlated == ("ltv_indexed", "orig_ltv")


def test_s05_correlated_pair_keeps_the_higher_iv():
    a, b = correlated(10_000, swap=0.1, seed=2)
    _, c = correlated(10_000, swap=1.0, seed=3)  # independiente
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(1_000), "low": a, "high": b, "other": c}
    )
    binning = segment(
        variable("low", CATS5, 0.2),
        variable("high", CATS5, 0.4),
        variable("other", CATS5, 0.1),
    )
    result = apply_filters(binning, data, no_forced())
    assert result.variables["high"].status == CANDIDATE
    assert (result.variables["low"].status, result.variables["low"].max_corr_with) == (
        OUT_F3,
        "high",
    )
    assert result.variables["other"].status == CANDIDATE
    assert result.correlated == (
        "high",
        "low",
        "other",
    )  # orden del recorrido: IV descendente
    # VIF solo de las supervivientes, y casi 1 porque son independientes.
    assert result.variables["low"].vif is None
    assert result.variables["high"].vif == pytest.approx(1.0, abs=0.05)
    assert result.survivors == ("high", "other")


def no_forced():
    return replace(SELECTION, forced_variables=())


def test_correlation_matrix_is_symmetric_with_unit_diagonal():
    a, b = correlated(10_000, swap=0.5, seed=4)
    data = pl.DataFrame({"snapshot_date": snapshot_dates(1_000), "p": a, "q": b})
    result = apply_filters(
        segment(variable("p", CATS5, 0.3), variable("q", CATS5, 0.2)), data, no_forced()
    )
    assert np.allclose(result.correlation, result.correlation.T)
    assert np.allclose(np.diag(result.correlation), 1.0)


def test_filters_end_to_end_with_the_real_binning():
    """Binning real (optbinning) + filtros: la estable no predice (F1), la que deriva no es estable (F2) y `x`
    pasa. Mismas filas para el binning y los filtros, como en pd.train."""
    data = yearly()
    params = replace(
        CONFIG.binning,
        trends={"x": "ascending", "stable": "ascending", "drifting": "ascending"},
        categorical=(),
        binary=(),
    )
    result = apply_filters(fit_segment(data, params, "current"), data, no_forced())
    status = {n: v.status for n, v in result.variables.items()}
    assert status == {"x": CANDIDATE, "stable": OUT_F1, "drifting": OUT_F2}
    assert result.variables["drifting"].max_psi_year in (
        min(range(2003, 2011)),
        max(range(2003, 2011)),
    )


# --- Ajustes tras la primera ejecución en dev (decisiones 57 y 59) ----------------------------------------------


def dti_binning(neutral: bool) -> VariableBinning:
    bins = (
        Bin("(-inf, 30)", "regular", 0, 0, 0, 0.5, 0.05),
        Bin("[30, inf)", "regular", 0, 0, 0, -0.5, 0.05),
        Bin("Relief Refinance (WoE 0)", "relief_refinance", 0, 0, 0, 0.0, 0.0),
    )
    return VariableBinning(
        "orig_dti",
        "numeric",
        "ascending",
        bins,
        splits=(30.0,),
        neutral_flag="is_relief_refinance" if neutral else None,
    )


def relief_refinance_wave() -> pl.DataFrame:
    """El DTI se reparte igual todos los años; las Relief Refinance (DTI nulo) son el 0 % hasta 2009 y el 30 % desde
    2010, como el programa en los datos reales."""
    dates, dti, rr = [], [], []
    for year in YEARS:
        n_rr = 300 if year >= 2010 else 0
        dates += [date(year, 6, 1)] * 1_000
        rr += [True] * n_rr + [False] * (1_000 - n_rr)
        rest = 1_000 - n_rr
        dti += [None] * n_rr + [20.0] * (rest // 2) + [40.0] * (rest - rest // 2)
    return pl.DataFrame(
        {"snapshot_date": dates, "orig_dti": dti, "is_relief_refinance": rr}
    )


def test_dti_psi_excludes_relief_refinance_rows():
    """Decisión 57: el programa cambia el peso de las RR, no el DTI. Sin las filas RR, el PSI del DTI es 0; con ellas
    (lo que pasaba antes) superaría el 0,25 desde 2010."""
    data = relief_refinance_wave()
    with_rr = psi_by_year(dti_binning(neutral=False), data)
    without_rr = psi_by_year(dti_binning(neutral=True), data)
    assert max(with_rr.values()) > 0.25
    assert max(without_rr.values()) == pytest.approx(0.0, abs=1e-12)


def test_dti_with_relief_refinance_passes_f2():
    data = relief_refinance_wave()
    result = apply_filters(segment(dti_binning(neutral=True)), data, no_forced())
    assert result.variables["orig_dti"].f2


def test_psi_exempt_variable_is_not_out_by_f2_and_keeps_its_psi():
    """Decisión 59: un PSI de composición no saca la variable; el informe sigue mostrando su PSI, si lo habría pasado
    y el motivo. La exención no depende del IV: la misma variable con IV bajo cae igual por F1."""
    data = pl.DataFrame(
        {
            "snapshot_date": snapshot_dates(1_000),
            "loan_age_months": two_categories({2005: 0.22}),
        }
    )
    selection = replace(
        no_forced(), psi_exempt={"loan_age_months": "composición de la cartera"}
    )
    result = apply_filters(
        segment(variable("loan_age_months", ["A", "B"], 0.3)), data, selection
    )
    v = result.variables["loan_age_months"]
    assert (v.f2, v.psi_exempt, v.status) == (False, True, CANDIDATE)
    assert v.max_psi == pytest.approx(0.29, abs=0.01) and v.max_psi_year == 2005
    assert "exenta de F2" in v.finding and "composición de la cartera" in v.finding
    assert result.correlated == (
        "loan_age_months",
    )  # entra en F3 como cualquier candidata

    weak = apply_filters(
        segment(variable("loan_age_months", ["A", "B"], 0.01)), data, selection
    )
    assert weak.variables["loan_age_months"].status == OUT_F1


def test_variable_not_exempt_still_falls_by_f2():
    data = pl.DataFrame(
        {"snapshot_date": snapshot_dates(1_000), "drift": two_categories({2005: 0.22})}
    )
    selection = replace(no_forced(), psi_exempt={"loan_age_months": "composición"})
    result = apply_filters(segment(variable("drift", ["A", "B"], 0.3)), data, selection)
    assert (result.variables["drift"].status, result.variables["drift"].psi_exempt) == (
        OUT_F2,
        False,
    )


# --- Forward (S06-S09; decisiones 44, 60 y 61) ----------------------------------------------------------------------

FOLD_YEARS = (2006, 2009, 2012, 2015, 2018)


def draw(
    columns, effects: dict[str, float], n: int, rng
) -> tuple[np.ndarray, np.ndarray]:
    """Matriz con las columnas de `columns(rng, n)` y un default con logit −2 + Σ efecto·columna."""
    data = columns(rng, n)
    z = -2.0 + sum(effect * data[name] for name, effect in effects.items())
    y = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(np.int64)
    return np.column_stack(list(data.values())), y


def make_data(columns, effects, n: int = 6_000, years=FOLD_YEARS, seed: int = 0):
    rng = np.random.default_rng(seed)
    names = tuple(columns(rng, 2))
    x, y = draw(columns, effects, n, rng)
    folds = tuple(
        FoldData(year, *draw(columns, effects, n, rng), *draw(columns, effects, n, rng))
        for year in years
    )
    return SelectionData("current", names, x, y, folds)


def independent(*names: str):
    return lambda rng, n: {name: rng.normal(size=n) for name in names}


def with_forced(*names: str, **changes):
    return replace(SELECTION, forced_variables=names, **changes)


def rows_of(result, step: int) -> dict:
    return {r.variable: r for r in result.steps if r.step == step}


def test_gini_by_hand():
    y = np.array([0, 0, 1, 1])
    assert gini(y, np.array([1.0, 2.0, 3.0, 4.0])) == 1.0
    assert gini(y, np.array([4.0, 3.0, 2.0, 1.0])) == -1.0
    assert gini(y, np.zeros(4)) == 0.0  # todo empatado
    # Pares (evento, no evento): 1,5 aciertos de 4 (un empate cuenta 0,5)... AUC = 0,625 -> Gini 0,25.
    assert gini(y, np.array([1.0, 3.0, 2.0, 3.0])) == pytest.approx(0.25)


def test_gini_ignores_floating_point_noise_in_ties():
    y = np.array([0, 1, 0, 1])
    exact = np.array([0.3, 0.3, 0.1, 0.1])
    noisy = exact + np.array([0.0, 4e-17, 1e-16, 0.0])
    assert gini(y, noisy) == gini(y, exact)


def test_forced_variable_is_first_even_if_another_has_more_gini():
    data = make_data(
        independent("ltv_indexed", "strong"), {"ltv_indexed": -0.3, "strong": -1.5}
    )
    result = forward(data, with_forced("ltv_indexed"))
    assert result.selected == ("ltv_indexed", "strong")
    start = rows_of(result, 0)
    assert list(start) == ["ltv_indexed"]
    assert start["ltv_indexed"].decision == FORCED_STEP
    assert start["ltv_indexed"].gain_pp is None
    added = rows_of(result, 1)["strong"]
    assert added.decision == ADDED
    assert added.gain_pp == pytest.approx(
        100 * (added.gini_mean - start["ltv_indexed"].gini_mean)
    )
    assert added.gini_mean == pytest.approx(np.mean(list(added.gini_by_fold.values())))
    assert tuple(added.gini_by_fold) == FOLD_YEARS
    assert added.folds_improved == 5


def suppressor(rng, n):
    """`twin` acompaña a `ltv_indexed` (ρ ≈ 0,8) pero, dado `ltv_indexed`, su efecto va al revés."""
    ltv = rng.normal(size=n)
    return {
        "ltv_indexed": ltv,
        "twin": 0.8 * ltv + 0.6 * rng.normal(size=n),
        "good": rng.normal(size=n),
    }


def test_s06_positive_coefficient_is_discarded_in_that_step_only():
    data = make_data(suppressor, {"ltv_indexed": -1.5, "twin": 0.8, "good": -0.8})
    # Sola, `twin` tiene el signo correcto: el problema solo se ve en el modelo conjunto.
    alone = fit_logit(data.x[:, [1]], data.y, "twin")
    assert alone.coefficients[0] < 0
    result = forward(data, with_forced("ltv_indexed"))
    assert result.selected == ("ltv_indexed", "good")
    first = rows_of(result, 1)["twin"]
    assert first.decision == OUT_SIGN
    assert "twin" in first.reason
    assert first.max_vif < SELECTION.max_vif
    assert (
        first.gain_pp > SELECTION.min_gini_gain_pp
    )  # lo que cuesta la regla, a la vista
    assert rows_of(result, 2)["twin"].decision == OUT_SIGN  # se vuelve a probar


def collinear(rng, n):
    a, b = rng.normal(size=n), rng.normal(size=n)
    return {"a": a, "b": b, "sum": (a + b) / np.sqrt(2) + 0.447 * rng.normal(size=n)}


def test_s07_vif_of_6_is_discarded_even_with_pairwise_correlations_below_the_limit():
    data = make_data(collinear, {"a": -0.8, "b": -0.8, "sum": -0.8})
    corr = np.corrcoef(data.x.T)
    assert (
        np.max(np.abs(corr - np.eye(3))) < SELECTION.max_abs_corr
    )  # F3 no la habría visto
    result = forward(data, with_forced("a", "b"))
    row = rows_of(result, 1)["sum"]
    assert row.decision == OUT_VIF
    assert row.max_vif == pytest.approx(6.0, abs=0.5) and row.max_vif_variable == "sum"
    assert result.selected == ("a", "b")
    assert "admisible" in result.stop_reason


@pytest.mark.slow
def test_s08_forward_picks_the_3_useful_and_stops():
    useful = {"ltv_indexed": -0.9, "u1": -0.7, "u2": -0.5}
    noise = [f"noise{i}" for i in range(5)]
    data = make_data(independent(*useful, *noise), useful, n=15_000)
    result = forward(data, with_forced("ltv_indexed"))
    assert result.selected == ("ltv_indexed", "u1", "u2")
    last = rows_of(result, 3)
    assert {r.decision for r in last.values()} <= {BELOW_GAIN, NOT_BEST, OUT_SIGN}
    best = [r for r in last.values() if r.decision == BELOW_GAIN]
    assert len(best) == 1 and best[0].gain_pp < 0.5
    assert "0.5" in result.stop_reason


@pytest.mark.slow
def test_s09_stops_at_15_variables_counting_the_forced():
    names = [f"v{i:02d}" for i in range(20)]
    data = make_data(
        independent(*names), dict.fromkeys(names, -0.5), n=8_000, years=(2009, 2015)
    )
    result = forward(data, with_forced("v00"))
    assert len(result.selected) == 15 and result.selected[0] == "v00"
    assert "15" in result.stop_reason


def test_wrong_sign_only_in_a_fold_is_reported_but_does_not_block():
    """Decisión 60: bloquea el ajuste con el desarrollo completo; los folds solo informan."""
    columns = independent("ltv_indexed", "x")
    data = make_data(columns, {"ltv_indexed": -0.8, "x": -0.8})
    rng = np.random.default_rng(9)
    flipped = draw(columns, {"ltv_indexed": -0.8, "x": 0.5}, 6_000, rng)
    first = data.folds[0]
    odd = FoldData(first.year, *flipped, first.x_test, first.y_test)
    result = forward(
        replace(data, folds=(odd, *data.folds[1:])), with_forced("ltv_indexed")
    )
    row = rows_of(result, 1)["x"]
    assert (row.decision, row.folds_wrong_sign, row.folds_improved) == (ADDED, 1, 4)


def test_constant_in_a_fold_is_neutral_there():
    """Decisión 61: en ese fold el Gini es el del modelo sin ella y no cuenta como signo incorrecto."""
    data = make_data(independent("ltv_indexed", "x"), {"ltv_indexed": -0.8, "x": -0.8})
    first = data.folds[0]
    x_train, x_test = first.x_train.copy(), first.x_test.copy()
    x_train[:, 1] = x_test[:, 1] = 0.0
    single_bin = FoldData(first.year, x_train, first.y_train, x_test, first.y_test)
    result = forward(
        replace(data, folds=(single_bin, *data.folds[1:])), with_forced("ltv_indexed")
    )
    start, row = rows_of(result, 0)["ltv_indexed"], rows_of(result, 1)["x"]
    assert row.decision == ADDED
    assert row.gini_by_fold[first.year] == start.gini_by_fold[first.year]
    assert (row.folds_constant, row.folds_wrong_sign, row.folds_improved) == (1, 0, 4)


def test_ties_are_broken_by_name_and_a_duplicate_has_infinite_vif():
    def columns(rng, n):
        same = rng.normal(size=n)
        return {"ltv_indexed": rng.normal(size=n), "zeta": same, "alfa": same}

    data = make_data(columns, {"ltv_indexed": -0.8, "zeta": -0.8})
    result = forward(data, with_forced("ltv_indexed"))
    assert result.selected == ("ltv_indexed", "alfa")
    duplicate = rows_of(result, 2)["zeta"]
    assert duplicate.decision == OUT_VIF and math.isinf(duplicate.max_vif)
    assert duplicate.gini_mean is None  # no se puede ajustar: no hay Gini que enseñar


def test_wrong_sign_in_the_forced_variables_is_an_error():
    data = make_data(independent("ltv_indexed"), {"ltv_indexed": 0.8})
    with pytest.raises(SelectionError, match="ltv_indexed"):
        forward(data, with_forced("ltv_indexed"))


def test_fold_without_defaults_is_named_in_the_error():
    data = make_data(independent("ltv_indexed"), {"ltv_indexed": -0.8}, n=500)
    bad = replace(data.folds[1], y_test=np.zeros(500, dtype=np.int64))
    folds = (data.folds[0], bad, *data.folds[2:])
    with pytest.raises(SelectionError, match="2009"):
        forward(replace(data, folds=folds), with_forced("ltv_indexed"))


def test_non_convergence_is_an_error(monkeypatch):
    monkeypatch.setattr(selection_module, "MAX_ITER", 1)
    data = make_data(independent("ltv_indexed"), {"ltv_indexed": -0.8}, n=500)
    with pytest.raises(SelectionError, match="no converge"):
        forward(data, with_forced("ltv_indexed"))


def yearly_config():
    """El desarrollo de `yearly()` empieza en 2003; dos folds de selección."""
    development = replace(CONFIG.periods.development, start=date(2003, 3, 1))
    return replace(
        CONFIG,
        periods=replace(
            CONFIG.periods, development=development, cv_selection_years=(2006, 2009)
        ),
        binning=replace(
            CONFIG.binning,
            trends={"x": "ascending", "stable": "ascending"},
            categorical=(),
            binary=(),
        ),
    )


def test_b10_the_bins_of_a_fold_only_depend_on_its_train():
    """Cambiar todas las filas posteriores al train del fold 2006 no cambia el WoE de su train, y sí el del
    desarrollo completo."""
    config = yearly_config()
    data = yearly()
    later = pl.col("snapshot_date") > date(2005, 3, 1)
    altered = data.with_columns(
        x=pl.when(later).then(100 - pl.col("x")).otherwise(pl.col("x"))
    )
    results = []
    for frame in (data, altered):
        binning = fit_segment(frame, config.binning, "current")
        results.append(selection_data(binning, frame, config, ("x",)))
    before, after = results
    assert [f.year for f in before.folds] == [2006, 2009]
    assert np.array_equal(before.folds[0].x_train, after.folds[0].x_train)
    assert not np.array_equal(before.x, after.x)
    n_train = data.filter(pl.col("snapshot_date") <= date(2005, 3, 1)).height
    n_test = data.filter(pl.col("snapshot_date").dt.year() == 2006).height
    fold = before.folds[0]
    assert (len(fold.y_train), len(fold.y_test)) == (n_train, n_test)
