"""Métricas, bootstrap, muestras, veredicto y comparación con el retador (docs/SPEC_fase2.md §7, §11.7b y §11.8; decisiones
50 y 64-72). Datos sintéticos."""

import csv
import json
import re
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
import pytest
import yaml
from fixtures.pd_challenger import CHALLENGER_BLOCK, challenger_config
from fixtures.pd_validate import validation_table, write_variant
from scipy.stats import beta

from mortgage_stress_test.pd.config import Band, load_phase2_config
from mortgage_stress_test.pd.metrics import (
    AMBER,
    GREEN,
    RED,
    LoanCells,
    brier,
    gini,
    interval,
    jeffreys,
    ks,
    light,
    loan_bootstrap,
    observed_expected,
)
from mortgage_stress_test.pd.sampling import hash_bucket
from mortgage_stress_test.pd.score import score
from mortgage_stress_test.pd.scorecard import read_scorecard
from mortgage_stress_test.pd.selection import gini as gini_by_rows
from mortgage_stress_test.pd.train import train
from mortgage_stress_test.pd.train_challenger import train_challenger
from mortgage_stress_test.pd.validate import load_models, main, validate
from mortgage_stress_test.pd.validation import (
    ABOVE,
    BETWEEN,
    SAME,
    WORSE,
    Difference,
    Group,
    Metric,
    NullRows,
    compare,
    compute_metrics,
    conclusion,
    evaluate,
    grade_light,
    mask_groups,
    reading,
    verdict,
)
from mortgage_stress_test.pd.validation_report import (
    comparison_table,
    gap_findings,
    markdown,
    verdict_table,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
# Entrenar y validar tarda unos segundos: los tests que lo usan van marcados como `slow` (conftest.py).
SLOW_FIXTURES = {"root", "full", "dev", "tables", "rivals"}

# --- Métricas (V01-V06) ---------------------------------------------------------------------------------------------


def grouped(score, y):
    """Filas y defaults por valor del score, de menor a mayor riesgo."""
    values, index = np.unique(score, return_inverse=True)
    return (
        np.bincount(index, minlength=len(values)).astype(float),
        np.bincount(index, weights=y, minlength=len(values)),
    )


def test_v01_gini_of_perfect_reversed_and_random_scores():
    y = np.array([0, 0, 0, 1, 1])
    assert gini(*grouped(np.arange(5), y)) == 1
    assert gini(*grouped(-np.arange(5), y)) == -1
    assert gini(*grouped(np.zeros(5), y)) == 0  # todo empates
    rng = np.random.default_rng(0)
    assert gini(*grouped(rng.random(50_000), rng.integers(0, 2, 50_000))) == (
        pytest.approx(0, abs=0.02)
    )


def test_gini_by_groups_equals_gini_by_rows():
    """Agrupar por PD no es una aproximación: da lo mismo que ordenar todas las filas."""
    rng = np.random.default_rng(1)
    score = rng.integers(0, 40, 5_000) / 7
    y = (rng.random(5_000) < 0.05 + 0.01 * score).astype(int)
    assert gini(*grouped(score, y)) == pytest.approx(gini_by_rows(y, score), abs=1e-12)


def test_gini_works_by_columns_and_is_nan_without_events():
    rows = np.array([[10.0, 10], [10, 10]])
    events = np.array([[1.0, 0], [5, 0]])
    result = gini(rows, events)
    assert result[0] == pytest.approx(gini(rows[:, 0], events[:, 0]))
    assert np.isnan(result[1])


def test_v02_ks_by_hand():
    # No defaults: 60 %, 30 %, 10 %. Defaults: 10 %, 30 %, 60 %. Acumuladas: 0,6 - 0,1 = 0,5 y 0,9 - 0,4 = 0,5.
    events = np.array([10.0, 30, 60])
    assert ks(events + np.array([60, 30, 10]), events) == pytest.approx(0.5)


def test_v03_observed_expected():
    assert observed_expected(100, 80) == 1.25
    assert observed_expected(0, 0) is None


def test_brier_by_hand():
    pds, rows, events = np.array([0.1, 0.5]), np.array([10.0, 4]), np.array([1.0, 2])
    by_rows = (9 * 0.1**2 + 0.9**2 + 4 * 0.5**2) / 14
    assert brier(pds, rows, events) == pytest.approx(by_rows)


@pytest.mark.parametrize(
    ("value", "band", "expected"),
    [
        ((0.65 - 0.60) * 100, Band(5, 10), GREEN),  # 5,000000000000004 en coma flotante
        (5.01, Band(5, 10), AMBER),
        (10, Band(5, 10), AMBER),
        (10.01, Band(5, 10), RED),
        (-3, Band(5, 10), GREEN),  # mejorar no es una caída
        (abs(1.2 - 1), Band(0.2, 0.5), GREEN),
        (abs(0.5 - 1), Band(0.2, 0.5), AMBER),
        (0.501, Band(0.2, 0.5), RED),
        (0.10, Band(0.1, 0.25), GREEN),
        (0.25, Band(0.1, 0.25), AMBER),
        (0.26, Band(0.1, 0.25), RED),
        (None, Band(0.1, 0.25), None),
    ],
)
def test_v04_lights_include_the_edge_in_the_better_colour(value, band, expected):
    assert light(value, band) == expected


def test_v05_jeffreys():
    """Con 10 defaults en 1.000 filas, una PD del 1 % es creíble; una del 0,3 % se queda corta y una del 3 % sobra."""
    assert jeffreys(10, 1000, 0.01) == pytest.approx(beta.cdf(0.01, 10.5, 990.5))
    assert 0.3 < jeffreys(10, 1000, 0.01) < 0.7
    assert jeffreys(10, 1000, 0.003) < 0.01
    assert jeffreys(10, 1000, 0.03) > 0.99


# --- Bootstrap por préstamos (V13-V15) ------------------------------------------------------------------------------


def panel(n=600, repeat=1, seed=3):
    """`n` préstamos con un score y un default cada uno, repetidos `repeat` veces."""
    rng = np.random.default_rng(seed)
    score = rng.integers(0, 12, n)
    y = (rng.random(n) < 0.05 + 0.03 * score).astype(np.int64)
    loan = np.arange(n)
    return tuple(np.repeat(v, repeat) for v in (loan, score, y))


def gini_replicates(loan, score, y, replicates=400, seed=42):
    cells = LoanCells.build(loan, score * 2 + y, int(loan.max()) + 1, 24)

    def statistic(sums):
        return gini(sums[0::2] + sums[1::2], sums[1::2])[None, :]

    return loan_bootstrap(cells, statistic, replicates, seed)[0]


def test_v13_repeated_loans_do_not_add_information():
    """Cada préstamo repetido 4 veces: por préstamos el error no cambia; por filas sale cerca de la mitad."""
    single = gini_replicates(*panel()).std(ddof=1)
    loan, score, y = panel(repeat=4)
    by_loan = gini_replicates(loan, score, y).std(ddof=1)
    by_row = gini_replicates(np.arange(len(loan)), score, y).std(ddof=1)
    assert by_loan == pytest.approx(single, rel=1e-9)
    assert by_row / by_loan == pytest.approx(0.5, abs=0.07)


def test_bootstrap_error_matches_the_real_sampling_error():
    """El error del bootstrap de una muestra se parece a la dispersión del Gini entre muestras distintas."""
    ginis = [
        gini(*grouped(score, y))
        for _, score, y in (panel(seed=s) for s in range(100, 400))
    ]
    estimated = np.mean(
        [gini_replicates(*panel(seed=s), replicates=150).std(ddof=1) for s in range(5)]
    )
    assert estimated == pytest.approx(np.std(ginis, ddof=1), rel=0.15)


def test_v14_same_seed_same_result():
    data = panel()
    first = gini_replicates(*data, replicates=100)
    np.testing.assert_array_equal(first, gini_replicates(*data, replicates=100))
    assert not np.array_equal(first, gini_replicates(*data, replicates=100, seed=43))


def test_v15_same_loans_in_two_samples_share_the_draw():
    """Si las dos muestras son iguales, la caída es 0 en todas las réplicas: la extracción es común."""
    loan, score, y = panel()
    cells = LoanCells.build(
        np.concatenate([loan, loan]),
        np.concatenate([score * 2 + y, 24 + score * 2 + y]),
        600,
        48,
    )

    def drop(sums):
        a, b = (gini(s[0::2] + s[1::2], s[1::2]) for s in (sums[:24], sums[24:]))
        return (a - b)[None, :]

    replicates = loan_bootstrap(cells, drop, 100, 42)
    np.testing.assert_allclose(replicates, 0, atol=1e-12)


def test_interval_uses_percentiles():
    values = np.arange(1001.0)
    error, low, high = interval(values)
    assert (low, high) == (25.0, 975.0)
    assert error == pytest.approx(values.std(ddof=1))
    assert interval(np.array([np.nan, np.nan])) == (None, None, None)


# --- Veredicto (V06-V10) --------------------------------------------------------------------------------------------


def metric(sample, segment, **changes) -> Metric:
    """Una muestra que cumple todo: Gini 70 % (75 % en el train), O/E 1 y PSI 0,05."""
    values = {
        "rows": 10_000, "loans": 3_000, "defaults": 500, "default_loans": 200, "expected": 500.0,
        "gini": 0.70, "gini_ci": (0.01, 0.68, 0.72), "drop": 5.0, "drop_ci": (1.0, 3.0, 7.0),
        "ks": 0.5, "brier": 0.04, "psi": 0.05,
    }  # fmt: skip
    return Metric(sample, segment, **{**values, **changes})


def good_metrics(**changes) -> dict:
    """`changes` asocia (muestra, segmento) con los valores que cambian."""
    samples = ("train", "cv_2008", "test_in_time", "oot_moratorium", "oot_normal")
    changes = {tuple(k.split("/")): v for k, v in changes.items()}
    return {
        (sample, segment): metric(sample, segment, **changes.get((sample, segment), {}))
        for sample in samples
        for segment in ("current", "delinquent", "total")
    }


def grade_row(defaults, expected, sample="test_in_time") -> Group:
    return Group(sample, "current", 5, 1_000, 400, defaults, defaults, expected)


def failed(checks) -> set:
    return {c.condition for c in checks if not c.passed}


def test_a_good_model_is_accepted():
    checks = verdict(good_metrics(), [grade_row(50, 50.0)], CONFIG.validation)
    assert not failed(checks)
    a3 = [c for c in checks if c.condition == "A3"]
    assert [(c.sample, c.segment) for c in a3] == [
        ("test_in_time", "current"),
        ("oot_normal", "current"),
    ]


def test_v06_a_grade_with_few_defaults_has_no_colour():
    band = CONFIG.validation
    assert grade_light(grade_row(12, 5.0), band) is None
    assert grade_light(grade_row(12, 31.0), band) == RED  # esperados suficientes
    checks = verdict(good_metrics(), [grade_row(12, 5.0)], band)
    assert not failed(checks)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"test_in_time/delinquent": {"expected": 300.0}}, {"A1"}),  # V07: O/E 1,67
        ({"test_in_time/total": {"drop": 10.5}}, {"A1"}),
        ({"test_in_time/current": {"psi": 0.3}}, {"A1"}),
        # V08: calibración en la crisis y cualquier rojo en la moratoria no bloquean
        ({"cv_2008/total": {"expected": 100.0}, "oot_moratorium/current": {"expected": 100.0, "drop": 30.0, "psi": 0.9, "gini": 0.3}}, set()),
        ({"oot_normal/total": {"expected": 100.0}}, set()),  # calibración en el OOT normal: evidencia
        ({"oot_normal/total": {"psi": 0.26}}, {"A2"}),  # V09
        ({"oot_normal/delinquent": {"drop": 11.0}}, {"A2"}),
        ({"oot_normal/current": {"gini": 0.58}}, {"A3"}),  # V10
        ({"test_in_time/current": {"gini": 0.58}}, {"A3"}),
        ({"cv_2008/current": {"gini": 0.40}}, set()),  # decisión 64: la CV no cuenta para A3
        ({"oot_normal/delinquent": {"gini": 0.41}}, set()),  # A3 es solo de current
        ({"oot_normal/current": {"gini": 0.60}}, set()),  # el límite cumple
    ],
)  # fmt: skip
def test_verdict_conditions(changes, expected):
    checks = verdict(good_metrics(**changes), [grade_row(50, 50.0)], CONFIG.validation)
    assert failed(checks) == expected


def test_a1_includes_the_grades():
    checks = verdict(good_metrics(), [grade_row(80, 50.0)], CONFIG.validation)
    assert failed(checks) == {"A1"}
    outside = [grade_row(80, 50.0, sample="oot_normal")]
    assert not failed(verdict(good_metrics(), outside, CONFIG.validation))


# --- Supresión ------------------------------------------------------------------------------------------------------


def test_small_cells_are_hidden_with_a_complement():
    def group(segment, key, loans):
        return Group("s", segment, key, loans * 4, loans, 20, 20, 9.0)

    loans = {
        "current": (5, 40, 90),
        "delinquent": (50, 60, 70),
        "total": (55, 100, 160),
    }
    shown = mask_groups(
        [group(s, k, n) for s, ns in loans.items() for k, n in enumerate(ns)]
    )
    assert shown["current", 0].rows == "<10" and shown["current", 1].rows == "*"
    assert shown["current", 2].rows == 360 and not shown["current", 2].hidden
    # El total de esas dos celdas también se oculta: si no, bastaría restarle el otro segmento.
    assert shown["total", 0].hidden and shown["total", 1].hidden
    assert not shown["delinquent", 0].hidden and not shown["total", 2].hidden


# --- Punta a punta --------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tables():
    return {v: validation_table(variant=v) for v in ("main", "strict")}


@pytest.fixture(scope="module")
def root(tables, tmp_path_factory):
    """Tablas de variables, scorecards y retadores de los dos modos, como los dejan los comandos de entrenamiento."""
    root = tmp_path_factory.mktemp("validate")
    for variant, table in tables.items():
        write_variant(root / "processed", table, variant)
    for mode in ("full", "dev"):
        config = challenger_config(CONFIG, mode=mode)
        paths = (root / "processed", root / "reports", root / "models")
        train(config, *paths)
        train_challenger(config, *paths)
    return root


def small(mode="full", **changes):
    """Configuración del test: pocas réplicas, que no cambian lo que se comprueba."""
    config = challenger_config(CONFIG, mode=mode)
    block = replace(config.validation, bootstrap_replicates=60, **changes)
    return replace(config, validation=block)


def run(root, out, mode="full", processed=None, **changes):
    """Copia los informes de `pd.train` a `out` y valida allí, para no mezclar ejecuciones."""
    shutil.copytree(root / "reports", out / "reports")
    return validate(
        small(mode, **changes),
        processed or root / "processed",
        out / "reports",
        root / "models",
    )


@pytest.fixture(scope="module")
def full(root, tmp_path_factory):
    out = tmp_path_factory.mktemp("full")
    return run(root, out), out / "reports"


@pytest.fixture(scope="module")
def dev(root, tmp_path_factory):
    out = tmp_path_factory.mktemp("dev")
    return run(root, out, mode="dev"), out / "reports" / "dev"


def rows_of(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def new_files(out, root, sub=""):
    before = {p.name for p in (root / "reports" / sub).iterdir()}
    return {p.name for p in out.iterdir()} - before


DEV_FILES = {
    "metrics.csv", "calibration_by_year.csv", "calibration_by_grade.csv", "calibration_by_age.csv",
    "validation_report.md", "gini_by_year.png", "calibration_by_year.png", "woe_current.png", "woe_delinquent.png",
    "model_comparison.csv", "challenger_gap.png",
}  # fmt: skip
FULL_FILES = DEV_FILES | {
    "verdict.csv", "csi.csv", "overlay.csv", "strict_vs_main.csv", "calibration_by_grade.png",
    "score_distribution.png", "strict_vs_main_oot.png",
}  # fmt: skip


def test_r01_validation_outputs(full, dev, root):
    assert new_files(full[1], root) == FULL_FILES
    assert new_files(dev[1], root, "dev") == DEV_FILES


def test_samples_and_metrics(full, tables):
    report, out = full
    rows = rows_of(out / "metrics.csv")
    samples = list(dict.fromkeys(r["sample"] for r in rows))
    assert samples == [
        "train", *(f"cv_{y}" for y in range(2005, 2019)), "test_in_time", "oot_moratorium", "oot_normal",
        *(f"oot_{y}" for y in range(2019, 2026)),
    ]  # fmt: skip
    # Primero la scorecard; cada retador, en las mismas muestras y con los mismos recuentos.
    models = list(dict.fromkeys(r["model"] for r in rows))
    assert models == ["scorecard", "lgbm_a", "lgbm_b", "lgbm_c"]
    counts = {m: {} for m in models}
    for r in rows:
        key = (r["sample"], r["segment"])
        counts[r["model"]][key] = (r["rows"], r["loans"], r["defaults"])
    assert counts["lgbm_a"] == counts["lgbm_b"] == counts["scorecard"]
    assert {s for _, s in counts["lgbm_c"]} == {
        "current"
    }  # sin total: solo cubre un segmento
    assert counts["lgbm_c"].items() <= counts["scorecard"].items()
    # El OOT se evalúa con todos los préstamos; la separación de 2019 no aparece.
    oot = tables["main"].filter(pl.col("snapshot_date") >= date(2021, 6, 1))
    total = report.metrics["oot_normal", "total"]
    assert (total.rows, total.loans) == (oot.height, oot["loan_id"].n_unique())
    assert total.defaults == oot["default_12m"].sum()
    # Con intercepto, la PD media del train es la tasa observada (K01), también tras leer el JSON.
    for segment in ("current", "delinquent", "total"):
        assert report.metrics["train", segment].oe == pytest.approx(1, abs=1e-6)
    assert report.metrics["train", "current"].psi == pytest.approx(0, abs=1e-12)


def test_gini_equals_the_one_computed_by_rows(full, root, tables):
    report, _ = full
    card, _ = read_scorecard(root / "models" / "scorecard_current.json")
    rows = tables["main"].filter(
        (pl.col("snapshot_date") >= date(2021, 6, 1)) & (pl.col("segment") == "current")
    )
    y = rows["default_12m"].cast(pl.Int64).to_numpy()
    expected = gini_by_rows(y, card.log_odds(rows))
    m = report.metrics["oot_normal", "current"]
    assert m.gini == pytest.approx(expected, abs=1e-12)
    error, low, high = m.gini_ci
    assert error > 0 and low < m.gini < high
    assert m.drop == pytest.approx(
        100 * (report.metrics["train", "current"].gini - m.gini)
    )


def test_cv_refits_with_the_past_only(full):
    """El fold de 2006 no puede coincidir con puntuar 2006 con la scorecard final: sus tramos y coeficientes son otros."""
    report, _ = full
    assert report.metrics["cv_2006", "current"].oe != pytest.approx(1, abs=1e-6)
    assert all(report.metrics[f"cv_{y}", "current"].rows > 0 for y in range(2005, 2019))


def test_calibration_tables_add_up(full):
    report, out = full
    for name, samples in (
        ("calibration_by_grade", ("train", "test_in_time", "oot_normal")),
        ("calibration_by_age", ("train", "test_in_time", "oot_normal")),
    ):
        rows = rows_of(out / f"{name}.csv")
        assert set(samples) <= {r["sample"] for r in rows}
        for sample in samples:
            own = [r for r in rows if r["sample"] == sample and r["segment"] == "total"]
            if all(r["rows"].isdigit() for r in own):
                total = report.metrics[sample, "total"].rows
                assert sum(int(r["rows"]) for r in own) == total
    ages = {r["age_year"] for r in rows}
    assert "10+" in ages and "0" in ages


def test_v12_overlay_and_strict(full, tables):
    _report, out = full
    rows = {
        (r["segment"], r["in_forbearance"]): r for r in rows_of(out / "overlay.csv")
    }
    helped, others = rows["delinquent", "true"], rows["delinquent", "false"]
    assert float(helped["oe"]) < 0.4 < float(others["oe"])
    assert float(helped["oe"]) == pytest.approx(
        int(helped["defaults"]) / float(helped["expected"]), abs=1e-3
    )
    strict = rows_of(out / "strict_vs_main.csv")
    assert strict[0]["snapshot_date"] == "2019-12-01"
    first, last = strict[1], strict[-1]
    assert float(first["default_rate_strict"]) > float(first["default_rate_main"])
    assert last["default_rate_strict"] == last["default_rate_main"]


def test_pd_score_adds_up_to_the_validation(full, root, tmp_path):
    """La serie del satélite y `strict_vs_main.csv` cuentan lo mismo por dos caminos: toda la tabla y solo el OOT."""
    shutil.copytree(root / "reports", tmp_path / "reports")
    shutil.copytree(root / "processed", tmp_path / "processed")
    for variant in ("main", "strict"):
        score(small(), variant, tmp_path / "processed", tmp_path / "reports", root / "models", band_width=0.25)  # fmt: skip
        quarters = {}
        for r in rows_of(tmp_path / "reports" / f"oe_by_quarter_{variant}.csv"):
            quarters.setdefault(r["snapshot_date"], []).append(r)
        compared = 0
        for r in rows_of(full[1] / "strict_vs_main.csv"):
            own = quarters[r["snapshot_date"]]
            if not (r[f"mean_pd_{variant}"] and all(q["oe"] for q in own)):
                continue
            compared += 1
            for name in ("rows", "defaults"):
                assert sum(int(q[name]) for q in own) == int(r[f"{name}_{variant}"])
            mean = sum(float(q["expected"]) for q in own) / int(r[f"rows_{variant}"])
            assert mean == pytest.approx(float(r[f"mean_pd_{variant}"]), abs=2e-6)
        assert compared > 10


def test_v16_dev_never_opens_the_test_or_the_oot(dev, root, tables, tmp_path):
    """Se corrompen las filas que `dev` no debe usar: nada cambia. Tampoco hace falta que exista `strict`."""
    report, out = dev
    config = small("dev")
    low, high = config.sampling.roles["train"]
    train_loan = pl.col("loan_id").map_elements(
        lambda i: low <= hash_bucket(i) < high, return_dtype=pl.Boolean
    )
    used = train_loan & (pl.col("snapshot_date") <= date(2018, 12, 1))
    broken = tables["main"].with_columns(
        default_12m=pl.when(used).then(pl.col("default_12m")).otherwise(1),
        ltv_indexed=pl.when(used).then(pl.col("ltv_indexed")).otherwise(999.0),
    )
    write_variant(tmp_path / "processed", broken, "main")
    run(root, tmp_path, mode="dev", processed=tmp_path / "processed")
    for name in DEV_FILES:
        again = tmp_path / "reports" / "dev" / name
        assert again.read_bytes() == (out / name).read_bytes(), name
    samples = {s for s, _ in report.metrics}
    assert samples == {"train", *(f"cv_{y}" for y in range(2005, 2019))}
    assert report.checks == ()
    text = (out / "validation_report.md").read_text(encoding="utf-8")
    assert "sin veredicto" in text and "sin veredicto" in report.summary()


def test_v07_v10_a_rejected_model_is_published_and_returns_0(root, tmp_path, capsys):
    """Un rechazo es un resultado (decisión 64): informe completo, con el intervalo de A3 y el plan de análisis."""
    shutil.copytree(root / "reports", tmp_path / "reports")
    path = yaml_config(tmp_path, min_gini_current=0.99)
    assert main(argv(root, tmp_path, path)) == 0
    out = tmp_path / "reports"
    assert new_files(out, root) == FULL_FILES
    assert "RECHAZADO" in capsys.readouterr().out
    checks = [r for r in rows_of(out / "verdict.csv") if r["condition"] == "A3"]
    assert [r["passed"] for r in checks] == ["false", "false"]
    text = (out / "validation_report.md").read_text(encoding="utf-8")
    assert re.search(r"RECHAZADO \(.*A3\)", text)
    for row in rows_of(out / "metrics.csv"):
        key = (row["model"], row["sample"], row["segment"])
        if key == ("scorecard", "oot_normal", "current"):
            value, low, high = (
                100 * float(row[c]) for c in ("gini", "gini_ci_low", "gini_ci_high")
            )
            assert (
                f"OOT normal: {value:.1f} % [{low:.1f}, {high:.1f}], NO cumple" in text
            )
    for phrase in ("LightGBM", "forma del modelo", "información disponible"):
        assert phrase in text


def test_the_verdict_does_not_reveal_a_hidden_grade(full):
    """40 filas con default de 5 préstamos: el grado se oculta en la tabla. Su O/E en el veredicto lo delataría."""
    report, _ = full
    own = [
        Group("test_in_time", "current", 3, 9_000, 900, 40, 5, 20.0),
        Group("test_in_time", "current", 4, 9_000, 900, 60, 30, 50.0),
        Group("test_in_time", "current", 5, 9_000, 900, 90, 50, 80.0),
    ]
    checks = verdict(report.metrics, own, CONFIG.validation)
    changed = replace(report.results, grades=own, checks=checks)
    table = verdict_table(changed)
    rows = [dict(zip(table.header, r, strict=True)) for r in table.rows]
    values = {r["grade"]: (r["value"], r["passed"]) for r in rows if r["grade"]}
    assert values[3] == (None, "false")  # O/E = 2: se sabe que no cumple, no cuánto
    assert values[4][0] is None  # complemento: si no, se despejaría restando
    assert values[5] == (0.125, "true")
    assert "grado 3 = oculto" in markdown(
        changed, small(), {"current": (), "delinquent": ()}
    )


def test_folds_have_no_psi(full):
    report, _ = full
    assert report.metrics["cv_2010", "current"].psi is None
    assert report.metrics["oot_normal", "current"].psi is not None


def test_r03_r04_no_ids_and_identical_runs(full, root, tables, tmp_path):
    report, out = full
    run(root, tmp_path)
    ids = re.compile(r"X?F\d{2}Q\d\d{7}")
    assert ids.fullmatch(tables["main"]["loan_id"][0])
    for name in FULL_FILES:
        content = (out / name).read_bytes()
        assert content == (tmp_path / "reports" / name).read_bytes(), name
        if not name.endswith(".png"):
            assert not ids.search(content.decode("utf-8")), name
    assert not ids.search(report.summary())
    report.summary().encode("cp1252")  # consola de Windows


# --- Comparación con el retador (§7.6; L10-L14 y V11) ----------------------------------------------------------------


def toy(score, y, loan, segment="current"):
    """Filas ya puntuadas de dos muestras: la primera mitad, train; la segunda, OOT normal."""
    n = len(y)
    return [
        pl.DataFrame(
            {"loan": loan[part], "y": y[part], "score": np.round(score[part], 3)}
        )
        .with_columns(
            sample=pl.lit(name, pl.Categorical),
            segment=pl.lit(segment, pl.Enum(["current", "delinquent", "total"])),
            year=pl.lit(year, pl.Int32),
            grade=pl.lit(1, pl.Int32),
            pd=1 / (1 + (-pl.col("score")).exp()),
        )
        .select("loan", "y", "sample", "segment", "year", "score", "grade", "pd")
        for part, name, year in (
            (slice(0, n // 2), "train", 2010),
            (slice(n // 2, n), "oot_normal", 2023),
        )
    ]


@pytest.fixture(scope="module")
def rivals():
    """Cuatro modelos con el mismo riesgo de fondo y distinto ruido, en las mismas filas."""
    rng = np.random.default_rng(7)
    n, n_loans = 16_000, 4_000
    loan = np.tile(np.repeat(np.arange(n_loans), 2), 2)
    risk = rng.normal(size=n)
    y = (rng.random(n) < 1 / (1 + np.exp(3 - 1.5 * risk))).astype(int)
    shared = rng.normal(size=n)
    levels = {"scorecard": 1.0, "lgbm_a": 0.9, "lgbm_b": 0.5, "lgbm_c": 0.7}
    metrics, draws = {}, {}
    for name, noise in levels.items():
        frames = toy(risk + noise * shared, y, loan)
        found = compute_metrics(frames, n_loans, small(), ("current",))
        metrics[name], draws[name] = found
    return metrics, draws


def test_l10_a_model_against_itself_is_exactly_zero(rivals):
    metrics, draws = rivals
    same = dict.fromkeys(metrics, metrics["scorecard"])
    result = compare(same, dict.fromkeys(draws, draws["scorecard"]))
    assert result and all((d.diff_pp, d.ci) == (0, (0, 0, 0)) for d in result)


def test_l11_paired_error_is_smaller_and_the_parts_add_up(rivals):
    metrics, draws = rivals
    key = ("oot_normal", "current")
    found = {
        d.contrast: d
        for d in compare(metrics, draws)
        if (d.sample, d.segment) == key
    }  # fmt: skip
    assert set(found) == {"A-S", "B-S", "B-A", "C-S", "C-A", "B-C"}
    parts = sum(found[c].diff_pp for c in ("A-S", "C-A", "B-C"))
    assert parts == pytest.approx(found["B-S"].diff_pp, abs=1e-9)
    # También en cada réplica: todos los modelos ven la misma extracción de préstamos.
    s, a, b, c = (draws[m][key] for m in ("scorecard", "lgbm_a", "lgbm_b", "lgbm_c"))
    np.testing.assert_allclose((a - s) + (c - a) + (b - c), b - s, atol=1e-12)
    errors = [metrics[m][key].gini_ci[0] for m in ("lgbm_a", "scorecard")]
    unpaired = 100 * np.hypot(*errors)
    assert 0 < found["A-S"].ci[0] < unpaired / 3


def difference(diff, low, high, contrast="B-S"):
    return Difference("oot_normal", "current", contrast, diff, (0.5, low, high))


@pytest.mark.parametrize(
    ("diff", "low", "high", "expected"),
    [
        (1.0, -0.2, 2.2, SAME),
        (0.5, 0.0, 1.0, SAME),  # el borde contiene el 0
        (6.0, -0.1, 12.0, SAME),  # el 0 se mira antes que los 5 puntos
        (-2.0, -3.0, -1.0, WORSE),
        (5.0, 4.0, 6.0, BETWEEN),  # exactamente 5 no lo supera
        ((0.65 - 0.60) * 100, 4.0, 6.0, BETWEEN),  # 5,000000000000004
        (5.1, 4.0, 6.2, ABOVE),  # vale el puntual, aunque el intervalo baje de 5
        (2.0, 1.0, 3.0, BETWEEN),
        (None, None, None, None),
        (2.0, None, None, None),
    ],
)
def test_l12_readings_and_their_edges(diff, low, high, expected):
    assert reading(difference(diff, low, high), 5) == expected


@pytest.mark.parametrize(
    ("a", "b", "title"),
    [
        (SAME, SAME, "información"),
        (SAME, ABOVE, "proceso de tramos y selección"),
        (ABOVE, ABOVE, "forma"),
        (ABOVE, SAME, "forma, según A"),
        (ABOVE, WORSE, "forma, según A"),
        (SAME, BETWEEN, "Mixto"),
        (BETWEEN, ABOVE, "Mixto"),
        (WORSE, WORSE, "Mixto"),
        (WORSE, ABOVE, "Mixto"),
        (ABOVE, BETWEEN, "Mixto"),
    ],
)
def test_l12_combined_conclusion(a, b, title):
    found = conclusion(a, b, False, False)
    assert found.title.endswith(title) and not found.reserve


def test_l12_the_reserve_follows_the_tie_it_rests_on():
    assert conclusion(SAME, SAME, True, False).reserve
    assert conclusion(SAME, SAME, False, True).reserve
    assert conclusion(SAME, ABOVE, True, False).reserve
    assert not conclusion(SAME, ABOVE, False, True).reserve  # B no empata
    assert not conclusion(ABOVE, SAME, True, True).reserve  # se apoya en A, que gana


def test_l13_rounding_the_score_does_not_change_the_gini():
    rng = np.random.default_rng(3)
    score = rng.normal(-5, 1.2, 200_000)
    y = (rng.random(200_000) < 1 / (1 + np.exp(-score))).astype(int)
    exact, rounded = (gini(*grouped(s, y)) for s in (score, np.round(score, 3)))
    assert abs(exact - rounded) < 1e-4  # 0,01 puntos


def test_l14_the_scorecard_does_not_change_with_the_challenger(full, root):
    report, _ = full
    config = small()
    cards, _ = load_models(config, root / "reports", root / "models")
    features = root / "processed" / "features"
    sources = [
        f"read_parquet('{(features / f'variant={v}' / 'data.parquet').as_posix()}')"
        for v in ("main", "strict")
    ]
    with duckdb.connect() as connection:
        alone = evaluate(connection, config, cards, *sources, lambda message: None)
    together = report.results
    assert alone.metrics == together.metrics and alone.checks == together.checks
    assert (alone.grades, alone.csi) == (together.grades, together.csi)
    assert alone.overlay == together.overlay
    assert alone.challengers == {} and alone.comparison == []


def with_decisive(results, a, b):
    """Los resultados de `full`, con otras diferencias donde se lee la comparación."""
    kept = [
        d
        for d in results.comparison
        if (d.sample, d.segment) != ("oot_normal", "current")
        or d.contrast not in ("A-S", "B-S")
    ]
    return replace(results, comparison=[*kept, a, b])


def test_v11_a_challenger_6_points_better_is_a_finding_not_a_verdict(full):
    report, _ = full

    def decisive_findings(results):
        found = gap_findings(results, small())
        return [f for f in found if "al corriente" in f and "OOT normal" in f]

    a = difference(0.3, -0.5, 1.1, "A-S")
    results = with_decisive(report.results, a, difference(6.0, 5.0, 7.0))
    findings = decisive_findings(results)
    assert len(findings) == 1 and "LGBM-B" in findings[0] and "6.0" in findings[0]
    assert results.checks == report.checks
    text = markdown(results, small(), {"current": (), "delinquent": ()})
    assert "Límite en el proceso de tramos y selección" in text
    exact = with_decisive(report.results, a, difference(5.0, 4.0, 6.0))
    assert decisive_findings(exact) == []


def test_the_samples_table_is_not_repeated_per_model(full, dev):
    """Los retadores añaden filas a metrics.csv, pero las muestras son las mismas."""
    for (_, out), samples in ((full, 4), (dev, 1)):
        text = (out / "validation_report.md").read_text(encoding="utf-8")
        section = text.partition("## 2. Muestras")[2].partition("\n## ")[0]
        rows = [r for r in section.splitlines() if r.startswith("| ")][1:]
        assert len(rows) == len(set(rows)) == samples * 3  # current, delinquent y total


def test_the_reading_is_only_given_where_it_decides(full, dev):
    report, out = full
    rows = rows_of(out / "model_comparison.csv")
    read = {(r["sample"], r["segment"], r["contrast"]) for r in rows if r["reading"]}
    assert read == {
        ("oot_normal", "current", "A-S"),
        ("oot_normal", "current", "B-S"),
    }
    text = (out / "validation_report.md").read_text(encoding="utf-8")
    for phrase in ("**Conclusión:", "Ganar no es aprobar", "Esperado y observado"):
        assert phrase.rstrip(":") in text
    assert "Reparto de B − S" in text and "Retador, B-S" in report.summary()
    _, dev_out = dev
    assert not any(r["reading"] for r in rows_of(dev_out / "model_comparison.csv"))
    text = (dev_out / "validation_report.md").read_text(encoding="utf-8")
    assert "Sin lectura (modo dev)" in text and "Conclusión" not in text


def test_hidden_samples_hide_their_difference(full):
    """Con los recuentos ocultos no se publica el Gini; la diferencia tampoco."""
    report, _ = full
    key = ("oot_normal", "current")
    tiny = replace(report.metrics[key], default_loans=5, defaults=9)
    changed = replace(report.results, metrics={**report.metrics, key: tiny})
    own = [r for r in comparison_table(changed, small()).rows if r[:2] == key]
    assert own and all(set(r[3:]) == {None} for r in own)


def test_nulls_the_challenger_cannot_treat_are_published_masked(full):
    report, _ = full
    rows = [
        NullRows("lgbm_b", "current", "oot_normal", "sato", 7, 3, 1_000),
        NullRows("lgbm_a", "current", "test_in_time", "orig_ltv", 50, 20, 1_000),
    ]
    results = replace(report.results, null_rows=rows)
    text = markdown(results, small(), {"current": (), "delinquent": ()})
    assert "<10 filas con `sato` nula" in text
    assert "50 filas (5.00 %) con `orig_ltv` nula" in text


# --- Línea de comandos ----------------------------------------------------------------------------------------------


def argv(root, out, config_path, mode="full", processed=None, models=None):
    return [
        "--config", str(config_path), "--mode", mode, "--processed-dir", str(processed or root / "processed"),
        "--report-dir", str(out / "reports"), "--models-dir", str(models or root / "models"),
    ]  # fmt: skip


def yaml_config(tmp_path, **validation):
    content = yaml.safe_load(
        (REPO / "configs" / "phase2.yaml").read_text(encoding="utf-8")
    )
    content["inputs"]["phase1_config"] = str(REPO / "configs" / "phase1.yaml")
    content["validation"]["bootstrap"]["replicates"] = 100
    content["validation"].update(validation)
    # Las candidatas y la rejilla con las que se entrenó `root`: si no, el retador no sería el de esta configuración.
    binning = challenger_config(CONFIG).binning
    content["binning"].update(
        trends=dict(binning.trends),
        categorical=list(binning.categorical),
        binary=list(binning.binary),
    )
    content["selection"]["psi_exempt"] = {}
    content["challenger"] = CHALLENGER_BLOCK
    path = tmp_path / "phase2.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_v17_only_the_published_model_opens_the_test(root, tmp_path, capsys):
    shutil.copytree(root / "reports", tmp_path / "reports")
    shutil.copytree(root / "models", tmp_path / "models")
    path = tmp_path / "models" / "scorecard_current.json"
    content = json.loads(path.read_text(encoding="utf-8"))
    content["variables"][0]["coefficient"] -= 0.01
    path.write_text(json.dumps(content), encoding="utf-8")
    code = main(argv(root, tmp_path, yaml_config(tmp_path), models=tmp_path / "models"))
    assert code == 2
    assert "scorecard_current.json" in capsys.readouterr().err
    assert not new_files(tmp_path / "reports", root)


@pytest.mark.parametrize(
    "name", ["challenger_a_current.txt", "challenger_b_delinquent_isotonic.json"]
)
def test_v17_l15_only_the_published_challenger_opens_the_test(
    root, tmp_path, capsys, name
):
    shutil.copytree(root / "reports", tmp_path / "reports")
    shutil.copytree(root / "models", tmp_path / "models")
    path = tmp_path / "models" / name
    path.write_bytes(path.read_bytes() + b" ")
    arguments = argv(root, tmp_path, yaml_config(tmp_path), models=tmp_path / "models")
    assert main(arguments) == 2
    assert name in capsys.readouterr().err
    assert not new_files(tmp_path / "reports", root)
    (tmp_path / "reports" / "challenger_models.json").unlink()
    assert main(arguments) == 2
    assert "pd.train_challenger" in capsys.readouterr().err


def test_a_dev_model_does_not_open_the_test(root, tmp_path):
    shutil.copytree(root / "reports", tmp_path / "reports")
    shutil.copytree(root / "models" / "dev", tmp_path / "models")
    code = main(argv(root, tmp_path, yaml_config(tmp_path), models=tmp_path / "models"))
    assert code == 2 and not new_files(tmp_path / "reports", root)


def test_r05_missing_inputs_return_2_and_write_nothing(root, tables, tmp_path, capsys):
    shutil.copytree(root / "reports", tmp_path / "reports")
    config = yaml_config(tmp_path)
    write_variant(tmp_path / "p", tables["main"], "main")
    assert main(argv(root, tmp_path, config, processed=tmp_path / "p")) == 2
    assert "strict" in capsys.readouterr().err
    assert main(argv(root, tmp_path, config, models=tmp_path / "nada")) == 2
    assert "pd.train" in capsys.readouterr().err
    write_variant(tmp_path / "p", tables["main"].drop("in_forbearance"), "main")
    write_variant(tmp_path / "p", tables["strict"], "strict")
    assert main(argv(root, tmp_path, config, processed=tmp_path / "p")) == 2
    assert "in_forbearance" in capsys.readouterr().err
    assert not new_files(tmp_path / "reports", root)
