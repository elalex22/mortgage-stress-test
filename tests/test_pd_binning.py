"""Binning con WoE (docs/SPEC_fase2.md §11.5; decisiones 40, 45, 47 y 55).

Comprueban los RESULTADOS de optbinning con datos sintéticos, sin fiarse de la librería: forma, mínimos, WoE e IV
recalculados a mano y el tratamiento de los nulos.
"""

import math
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from fixtures.pd_binning import (
    binary_flag,
    categorical_exact,
    categorical_with_rare,
    dti_with_relief_refinance,
    frame,
    monotone,
    peaked,
    with_missing,
    yearly,
)
from optbinning import OptimalBinning

from mortgage_stress_test.pd import binning as binning_module
from mortgage_stress_test.pd.binning import (
    MERGED_SUFFIX,
    MISSING,
    RELIEF_LABEL,
    BinningError,
    fit_segment,
    fit_variable,
    shape_holds,
)
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.sampling import cv_fold

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
PARAMS = CONFIG.binning


def fit(
    data: pl.DataFrame,
    name: str = "x",
    kind: str = "numeric",
    trend: str | None = "ascending",
):
    return fit_variable(data, name, kind, trend, PARAMS)


def rates(variable) -> list[float]:
    return [b.event_rate for b in variable.regular]


# --- Forma (B01-B03) ------------------------------------------------------------------------------------------------


def test_b01_ascending_with_noise_keeps_the_shape():
    variable = fit(monotone("ascending", noise=True))
    assert len(variable.regular) >= 3
    assert all(b <= 0 for b in -np.diff(rates(variable)))
    # Un WoE alto es un tramo seguro: con la tasa creciente, el WoE decrece.
    woes = [b.woe for b in variable.regular]
    assert woes == sorted(woes, reverse=True)


def test_b02_descending():
    variable = fit(monotone("descending"), trend="descending")
    r = rates(variable)
    assert len(r) >= 3
    assert np.all(np.diff(r) <= 0)


def test_b03_peak_rises_then_falls_with_one_maximum():
    variable = fit(peaked(), "loan_age_months", trend="peak")
    r = rates(variable)
    top = int(np.argmax(r))
    assert 0 < top < len(r) - 1  # el máximo no está en un extremo
    assert np.all(np.diff(r[: top + 1]) >= 0)
    assert np.all(np.diff(r[top:]) <= 0)


@pytest.mark.parametrize(
    "values, trend, expected",
    [
        ([1, 2, 2, 3], "ascending", True),
        ([1, 3, 2], "ascending", False),
        ([3, 2, 2, 1], "descending", True),
        ([1, 3, 2, 1], "peak", True),
        ([1, 2, 3], "peak", True),  # el máximo puede estar en un extremo
        ([1, 3, 1, 3, 1], "peak", False),  # dos máximos
    ],
)
def test_shape_holds(values, trend, expected):
    assert shape_holds(values, trend) is expected


# --- Mínimos (B04) --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data, name, trend",
    [
        (monotone("ascending", noise=True), "x", "ascending"),
        (monotone("descending"), "x", "descending"),
        (peaked(), "loan_age_months", "peak"),
    ],
)
def test_b04_every_bin_has_the_minimums(data, name, trend):
    variable = fit(data, name, trend=trend)
    for b in variable.regular:
        assert b.rows >= math.ceil(PARAMS.min_bin_size * data.height)
        assert b.events >= PARAMS.min_bin_n_event
        assert b.loans >= 10
    assert len(variable.regular) <= PARAMS.max_n_bins


def test_b04_fewer_than_10_loans_in_a_bin_is_an_error():
    """Ocho préstamos con 2.500 snapshots cada uno: los mínimos de filas y eventos se cumplen, el de préstamos no."""
    rng = np.random.default_rng(8)
    n = 20_000
    x = rng.uniform(0, 100, n)
    data = frame({"x": x}, rng.random(n) < 0.05 + 0.25 * x / 100, rows_per_loan=2_500)
    with pytest.raises(BinningError, match="préstamos distintos"):
        fit(data)


# --- WoE e IV (B05-B06) ---------------------------------------------------------------------------------------------


def test_b05_woe_recomputed_by_hand_matches():
    data = monotone("ascending", noise=True)
    variable = fit(data)
    total_events = int(data["default_12m"].sum())
    total_non_events = data.height - total_events
    for b in variable.regular:
        by_hand = math.log(
            (b.non_events / total_non_events) / (b.events / total_events)
        )
        assert b.woe == pytest.approx(by_hand, abs=1e-9)
    # Y coincide con la tabla de optbinning ajustada aparte con los mismos parámetros y la misma convención.
    direct = OptimalBinning(
        dtype="numerical",
        monotonic_trend="ascending",
        max_n_prebins=PARAMS.max_n_prebins,
        max_n_bins=PARAMS.max_n_bins,
        min_bin_size=PARAMS.min_bin_size,
        min_bin_n_event=PARAMS.min_bin_n_event,
        min_bin_n_nonevent=PARAMS.min_bin_n_event,
    )
    direct.fit(data["x"].to_numpy(), data["default_12m"].cast(pl.Int8).to_numpy())
    table = direct.binning_table.build(add_totals=False)
    table = table[~table["Bin"].astype(str).isin(["Special", "Missing"])]
    np.testing.assert_allclose(
        [b.woe for b in variable.regular], table["WoE"].to_numpy(), atol=1e-9, rtol=0
    )
    assert (
        variable.optbinning_sign == 1
    )  # optbinning usa ln(%no eventos / %eventos), como la spec


def test_b05_inverted_optbinning_sign_is_detected(monkeypatch):
    """Si una versión de optbinning usara el signo contrario, se detecta y el WoE publicado no cambia."""
    original = binning_module._table

    def inverted(model):
        return [(ne, e, -w) for ne, e, w in original(model)]

    data = monotone("ascending")
    expected = [b.woe for b in fit(data).regular]
    monkeypatch.setattr(binning_module, "_table", inverted)
    variable = fit(data)
    assert variable.optbinning_sign == -1
    assert [b.woe for b in variable.regular] == expected


def test_b05_unknown_optbinning_convention_is_an_error(monkeypatch):
    original = binning_module._table
    monkeypatch.setattr(
        binning_module,
        "_table",
        lambda m: [(ne, e, 2 * w + 1) for ne, e, w in original(m)],
    )
    with pytest.raises(BinningError, match="convención"):
        fit(monotone("ascending"))


def test_b06_iv_recomputed_by_hand_matches():
    data = monotone("descending")
    variable = fit(data, trend="descending")
    total_events = int(data["default_12m"].sum())
    total_non_events = data.height - total_events
    by_hand = sum(
        (b.non_events / total_non_events - b.events / total_events)
        * math.log((b.non_events / total_non_events) / (b.events / total_events))
        for b in variable.bins
    )
    assert variable.iv == pytest.approx(by_hand, abs=1e-9)
    direct = OptimalBinning(
        dtype="numerical",
        monotonic_trend="descending",
        max_n_prebins=PARAMS.max_n_prebins,
        max_n_bins=PARAMS.max_n_bins,
        min_bin_size=PARAMS.min_bin_size,
        min_bin_n_event=PARAMS.min_bin_n_event,
        min_bin_n_nonevent=PARAMS.min_bin_n_event,
    )
    direct.fit(data["x"].to_numpy(), data["default_12m"].cast(pl.Int8).to_numpy())
    direct.binning_table.build()
    assert variable.iv == pytest.approx(direct.binning_table.iv, abs=1e-9)


# --- DTI y Relief Refinance (B07-B08) -------------------------------------------------------------------------------


def test_b07_relief_refinance_gets_woe_0_and_does_not_move_the_cuts():
    data = dti_with_relief_refinance()
    variable = fit(data, "orig_dti")
    without_rr = fit(data.filter(~pl.col("is_relief_refinance")), "orig_dti")
    assert variable.splits == without_rr.splits
    assert [b.woe for b in variable.regular] == [b.woe for b in without_rr.regular]
    rr_bin = next(b for b in variable.bins if b.kind == "relief_refinance")
    assert rr_bin.label == RELIEF_LABEL
    assert rr_bin.woe == 0 and rr_bin.iv == 0
    assert rr_bin.rows == int(data["is_relief_refinance"].sum())
    woe = variable.transform(data)
    assert np.all(woe[data["is_relief_refinance"].to_numpy()] == 0)


def test_b08_null_dti_without_relief_refinance_is_its_own_category():
    data = dti_with_relief_refinance()
    variable = fit(data, "orig_dti")
    missing = next(b for b in variable.bins if b.kind == "missing")
    assert missing.label == MISSING
    assert missing.note == ""  # tramo propio, no fusionado
    assert missing.woe != 0
    # Tasa del 25 % frente a ~8 % de media: WoE negativo (tramo arriesgado).
    assert missing.woe < 0
    nulls = (data["orig_dti"].is_null() & ~data["is_relief_refinance"]).to_numpy()
    assert np.all(variable.transform(data)[nulls] == missing.woe)


# --- Categóricas, binarias y Missing (B09 y decisión 55) ------------------------------------------------------------


def categorical(counts: dict[str, tuple[int, int]], params=None):
    data = categorical_exact(counts)
    return fit_variable(data, "num_units_group", "categorical", None, params or PARAMS)


def test_rare_categories_with_enough_events_keep_their_own_bins():
    """El caso de num_units_group (decisión 55): 2 viviendas (3 % de las filas) y 3-4 (2 %) están por debajo del 5 %,
    pero tienen eventos de sobra. Cada una conserva su tramo y su WoE propio; el 5 % solo rige las numéricas."""
    variable = categorical({"1": (9_500, 475), "2": (300, 90), "3-4": (200, 80)})
    assert variable.status == "categories"
    assert variable.groups == (
        ("1",),
        ("2",),
        ("3-4",),
    )  # orden: tasa creciente (5 %, 30 %, 40 %)
    rows = [b.rows for b in variable.regular]
    assert rows == [9_500, 300, 200] and max(rows[1:]) < 0.05 * sum(rows)
    assert variable.iv > 0.02


def test_b09_rare_category_without_enough_events_merges_with_the_nearest_woe():
    """S tiene 24 eventos (< 50): se fusiona con el grupo de WoE más cercano. Su tasa (6 %) está más cerca de la de P
    (5 %) que de la de I (12 %), así que va con P. I tampoco llega al 5 % de las filas, pero tiene 96 eventos."""
    variable = categorical({"P": (8_000, 400), "I": (800, 96), "S": (400, 24)})
    assert variable.status == "grouped"
    assert variable.groups == (("P", "S"), ("I",))
    merged = variable.regular[0]
    assert (merged.rows, merged.events) == (8_400, 424)


def test_merging_is_by_smoothed_woe_and_starts_with_the_fewest_events():
    """Dos grupos sin mínimos: primero se fusiona el de menos eventos (B, 10) con el de WoE más cercano (C, 40 eventos,
    tampoco llega). El grupo B+C ya tiene 50 eventos y no eventos: se queda. A, con 5 %, no se toca."""
    variable = categorical({"A": (8_000, 400), "B": (100, 10), "C": (400, 40)})
    assert variable.groups == (("A",), ("B", "C"))
    totals = {"ne": 8_000 - 400 + 90 + 360, "e": 450}
    smoothed = {
        k: math.log(((r - e + 0.5) / totals["ne"]) / ((e + 0.5) / totals["e"]))
        for k, (r, e) in {"A": (8_000, 400), "B": (100, 10), "C": (400, 40)}.items()
    }
    assert abs(smoothed["B"] - smoothed["C"]) < abs(smoothed["B"] - smoothed["A"])


def test_categories_above_max_n_bins_merge_the_closest_woe():
    params = replace(PARAMS, max_n_bins=2)
    variable = categorical(
        {"A": (4_000, 200), "B": (4_000, 220), "C": (2_000, 600)}, params
    )
    assert variable.groups == (("A", "B"), ("C",))


def test_category_failing_everything_leaves_a_single_bin():
    variable = categorical({"A": (400, 20), "B": (400, 30)})
    assert variable.groups == (("A", "B"),)
    assert variable.iv == 0


def test_categorical_unseen_category_gets_woe_0():
    data = categorical_with_rare()
    variable = fit(data, "occupancy_status", "categorical", None)
    new = pl.DataFrame({"occupancy_status": ["P", "Z"]})
    woe = variable.transform(new)
    assert woe[1] == 0
    assert woe[0] == next(
        b.woe
        for b, g in zip(variable.regular, variable.groups, strict=True)
        if "P" in g
    )


def test_rare_binary_with_enough_events_keeps_its_own_bin():
    """2 % de las filas (400) y una tasa del 50 %: ~200 eventos. Con el 5 % de filas desaparecería (decisión 55)."""
    variable = fit(binary_flag(), "in_forbearance_model", "binary", None)
    assert variable.status == "binary"
    assert variable.groups == (("false",), ("true",))
    assert variable.iv > 0.02


def test_rare_binary_without_50_events_is_merged():
    variable = fit(
        binary_flag(rare_share=0.002, rare_rate=0.3),
        "in_forbearance_model",
        "binary",
        None,
    )
    assert variable.status == "binary_merged"
    assert len(variable.regular) == 1
    assert variable.iv == pytest.approx(0, abs=1e-12)


def woe_from_counts(b, data: pl.DataFrame) -> float:
    """WoE a mano con los recuentos del tramo y los totales del segmento."""
    events = int(data["default_12m"].sum())
    non_events = data.height - events
    return math.log((b.non_events / non_events) / (b.events / events))


def merged_bin(variable):
    """El único tramo regular que incluye el Missing."""
    merged = [b for b in variable.regular if b.label.endswith(MERGED_SUFFIX)]
    assert len(merged) == 1
    return merged[0]


def test_small_missing_is_merged_with_the_nearest_bin():
    """Decisión 63: 30 nulos con pocos eventos no tienen tramo propio. Se unen al tramo de WoE más cercano (con +0,5) y
    el WoE sale de los recuentos conjuntos."""
    full = monotone("ascending")
    data = with_missing(full, "x", rows=30, rate=0.05)
    variable = fit(data)
    assert not any(b.kind == "missing" for b in variable.bins)
    assert sum(b.rows for b in variable.bins) == data.height
    assert sum(b.events for b in variable.bins) == int(data["default_12m"].sum())

    # Recuentos del tramo anfitrión sin los nulos, contados aparte.
    known = data.filter(pl.col("x").is_not_null())
    index = np.searchsorted(variable.splits, known["x"].to_numpy(), side="right")
    target = known["default_12m"].cast(pl.Int64).to_numpy()
    rows = np.bincount(index)
    events = np.bincount(index, weights=target).astype(int)
    merged = merged_bin(variable)
    host = variable.regular.index(merged)
    head = data.head(30)
    missing_events = int(head["default_12m"].sum())
    assert merged.rows == rows[host] + 30
    assert merged.events == events[host] + missing_events
    assert merged.woe == pytest.approx(woe_from_counts(merged, data), abs=1e-12)
    assert "decisión 63" in merged.note

    # El anfitrión es el de WoE más cercano al del Missing, los dos sin fusionar.
    e, ne = int(data["default_12m"].sum()), int((1 - data["default_12m"]).sum())
    smoothed = math.log(
        ((30 - missing_events + 0.5) / ne) / ((missing_events + 0.5) / e)
    )
    alone = [
        math.log(((r - d) / ne) / (d / e)) for r, d in zip(rows, events, strict=True)
    ]
    assert host == int(np.argmin([abs(w - smoothed) for w in alone]))


def test_null_gets_the_woe_of_the_merged_bin():
    data = with_missing(monotone("ascending"), "x", rows=30, rate=0.05)
    variable = fit(data)
    merged = merged_bin(variable)
    nulls = data["x"].is_null().to_numpy()
    assert np.all(variable.transform(data)[nulls] == merged.woe)
    assert np.all(variable.bin_index(data)[nulls] == variable.bins.index(merged))


def test_small_missing_of_a_category_is_merged_and_labelled():
    """El caso de channel_group: `retail, incluye Missing`."""
    data = with_missing(
        categorical_exact(
            {"retail": (6_000, 300), "tpo": (4_000, 400)}, "channel_group"
        ),
        "channel_group",
        rows=20,
        rate=0.0,
    )
    variable = fit(data, "channel_group", "binary", None)
    assert [b.label for b in variable.bins] == ["retail, incluye Missing", "tpo"]
    assert variable.groups == (("retail",), ("tpo",))
    assert variable.regular[0].rows == 6_000  # 5.980 retail + 20 nulos


def test_published_woe_adds_nothing_to_the_published_counts():
    """Sin fuga (decisión 63): el WoE de TODOS los tramos sale de sus propios recuentos. Si el del tramo fusionado se
    calculara sin los nulos, comparar los dos permitiría despejar cuántos nulos y defaults hay."""
    data = with_missing(monotone("ascending"), "x", rows=30, rate=0.05)
    variable = fit(data)
    for b in variable.bins:
        assert b.woe == pytest.approx(woe_from_counts(b, data), abs=1e-12)
    by_hand = sum(
        (
            b.non_events / int((1 - data["default_12m"]).sum())
            - b.events / int(data["default_12m"].sum())
        )
        * b.woe
        for b in variable.bins
    )
    assert variable.iv == pytest.approx(by_hand, abs=1e-12)


def test_missing_with_the_minimums_keeps_its_own_bin():
    data = with_missing(monotone("ascending"), "x", rows=1_000, rate=0.4)
    variable = fit(data)
    missing = next(b for b in variable.bins if b.kind == "missing")
    assert (missing.label, missing.rows, missing.note) == (MISSING, 1_000, "")
    assert not any(b.label.endswith(MERGED_SUFFIX) for b in variable.regular)


def test_small_missing_of_a_constant_variable_leaves_one_bin():
    data = monotone("ascending").with_columns(pl.lit(0.0).alias("constant"))
    variable = fit(with_missing(data, "constant", rows=30, rate=0.05), "constant")
    assert len(variable.bins) == 1
    assert variable.iv == pytest.approx(0, abs=1e-12)


def test_shape_broken_only_by_the_merge_is_noted_not_an_error(monkeypatch):
    """La forma se exige a los tramos sin nulos. Si la fusión la rompiera, el binning sigue y queda anotado."""
    data = with_missing(monotone("ascending"), "x", rows=30, rate=0.05)
    original = binning_module.shape_holds
    calls = []

    def fails_after_the_merge(rates, trend):
        calls.append(rates)
        return original(rates, trend) if len(calls) == 1 else False

    monkeypatch.setattr(binning_module, "shape_holds", fails_after_the_merge)
    assert "rompe la forma" in merged_bin(fit(data)).note


def test_fit_segment_can_fit_only_some_variables():
    """El forward solo reajusta en cada fold las variables que pasaron los filtros."""
    params = replace(
        PARAMS,
        trends={"x": "ascending", "stable": "ascending"},
        categorical=(),
        binary=(),
    )
    segment = fit_segment(yearly(), params, "current", names=("x",))
    assert list(segment.variables) == ["x"]


def test_null_not_seen_when_fitting_gets_woe_0():
    variable = fit(monotone("ascending"))
    assert not any(b.kind == "missing" for b in variable.bins)
    woe = variable.transform(
        pl.DataFrame({"x": [None, 50.0]}, schema={"x": pl.Float64})
    )
    assert woe[0] == 0 and woe[1] != 0


def test_constant_variable_has_one_bin_and_iv_0():
    """delinquency_months vale 0 en todo el segmento al corriente."""
    data = monotone("ascending").with_columns(pl.lit(0).alias("delinquency_months"))
    variable = fit(data, "delinquency_months")
    assert variable.status == "constant"
    assert len(variable.regular) == 1
    assert variable.iv == pytest.approx(0, abs=1e-12)


def test_transform_assigns_the_cut_value_to_the_upper_bin():
    """Los tramos de optbinning son [a, b): un valor igual al corte va al tramo superior."""
    variable = fit(monotone("ascending"))
    cut = variable.splits[0]
    woe = variable.transform(pl.DataFrame({"x": [cut - 1e-9, cut]}))
    assert woe[0] == variable.regular[0].woe
    assert woe[1] == variable.regular[1].woe


# --- Fold (B10) ---------------------------------------------------------------------------------------------------


def test_b10_fold_binning_only_sees_its_train():
    data = yearly()
    fold = cv_fold(replace(CONFIG, periods=replace(CONFIG.periods, development=replace(
        CONFIG.periods.development, start=date(2003, 3, 1)))), 2008)  # fmt: skip
    train, test = fold.split(data)
    params = replace(PARAMS, trends={"x": "ascending"}, categorical=(), binary=())
    segment = fit_segment(train, params, "current")
    assert segment.rows == train.height
    assert all(train["snapshot_date"] <= date(2007, 3, 1))
    # Cambiar por completo el test no cambia el binning del fold.
    altered = pl.concat(
        [
            train,
            test.with_columns(
                pl.lit(99.0).alias("x"), pl.lit(1, pl.Int8).alias("default_12m")
            ),
        ]
    )
    refit = fit_segment(fold.split(altered)[0], params, "current")
    assert refit.variables["x"].splits == segment.variables["x"].splits
