"""Configuración de la Fase 2 (docs/SPEC_fase2.md §10 y §11.1)."""

from pathlib import Path

import pytest
import yaml

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.pd.config import load_phase2_config

REPO = Path(__file__).parents[1]
REAL = REPO / "configs" / "phase2.yaml"


def write(tmp_path: Path, change) -> Path:
    """Copia el YAML real, le aplica `change(dict)` y lo guarda en tmp."""
    content = yaml.safe_load(REAL.read_text(encoding="utf-8"))
    content["inputs"]["phase1_config"] = str(REPO / "configs" / "phase1.yaml")
    change(content)
    path = tmp_path / "phase2.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_c01_real_config_loads():
    config = load_phase2_config(REAL)
    assert config.features.origination_lag_months == 2
    assert config.features.hpi_publication_lag_quarters == 1
    assert config.external.fred_series == {
        "term_30": "MORTGAGE30US",
        "term_15": "MORTGAGE15US",
    }
    assert config.phase1.target.representative_from is not None
    assert config.features.judicial_states_source  # la lista está contrastada


def test_c07_unknown_key_is_named(tmp_path):
    path = write(tmp_path, lambda c: c["features"].update({"judical_states": []}))
    with pytest.raises(ConfigError, match="judical_states"):
        load_phase2_config(path)


def test_c08_strict_is_not_a_training_variant(tmp_path):
    path = write(tmp_path, lambda c: c["inputs"].update(variant_for_training="strict"))
    with pytest.raises(ConfigError, match="variant_for_training"):
        load_phase2_config(path)


def test_url_with_an_api_key_is_rejected(tmp_path):
    """La clave de FRED solo puede vivir en .env: una URL con `api_key` en configs/ acabaría en el repositorio."""
    url = "https://api.stlouisfed.org/fred/series/observations?api_key=SECRETO123"
    path = write(tmp_path, lambda c: c["external"].update(fred_base_url=url))
    with pytest.raises(ConfigError, match="fred_base_url") as error:
        load_phase2_config(path)
    assert "SECRETO123" not in str(error.value)


@pytest.mark.parametrize("states", [["OH", "Texas"], ["oh"], ["OH", "OH"], "OH"])
def test_judicial_states_are_two_letter_codes(tmp_path, states):
    path = write(tmp_path, lambda c: c["features"].update(judicial_states=states))
    with pytest.raises(ConfigError, match="judicial_states"):
        load_phase2_config(path)


def test_real_config_classifies_the_50_states_and_dc():
    """La fuente clasifica los 50 estados y DC (28 + DC statutory, 22 judiciales); nada más."""
    features = load_phase2_config(REAL).features
    assert len(features.classified_states) == 51
    assert "DC" in features.classified_states and "PR" not in features.classified_states
    assert set(features.judicial_states) <= set(features.classified_states)


def test_judicial_state_must_be_classified(tmp_path):
    """Un estado judicial que la fuente no clasifica es una contradicción: se rechaza."""
    path = write(
        tmp_path,
        lambda c: c["features"].update(
            judicial_states=[*c["features"]["judicial_states"], "PR"]
        ),
    )
    with pytest.raises(ConfigError, match="classified_states"):
        load_phase2_config(path)


def test_judicial_source_may_be_missing(tmp_path):
    """Sin fuente la configuración carga: pd.features avisará (test en test_pd_features.py)."""
    path = write(tmp_path, lambda c: c["features"].update(judicial_states_source=None))
    assert load_phase2_config(path).features.judicial_states_source is None


@pytest.mark.parametrize(
    "key, value",
    [
        ("origination_lag_months", -1),
        ("hpi_publication_lag_quarters", True),
        ("hpi_publication_lag_quarters", -1),
    ],
)
def test_lags_are_non_negative_integers(tmp_path, key, value):
    path = write(tmp_path, lambda c: c["features"].update({key: value}))
    with pytest.raises(ConfigError, match=key):
        load_phase2_config(path)


def test_eltv_check_start_is_a_month(tmp_path):
    path = write(
        tmp_path, lambda c: c["features"]["eltv_check"].update({"from": "2017"})
    )
    with pytest.raises(ConfigError, match="eltv_check.from"):
        load_phase2_config(path)


def test_missing_phase1_config_is_named(tmp_path):
    path = write(tmp_path, lambda c: c["inputs"].update(phase1_config="no/existe.yaml"))
    with pytest.raises(ConfigError, match="no existe"):
        load_phase2_config(path)


# --- Muestreo, periodos, binning y selección (§3, §4) -------------------------------------------------------------


def test_real_config_sampling_and_binning():
    config = load_phase2_config(REAL)
    # El modo es un ajuste de trabajo (dev para iterar, full para publicar): no se fija aquí.
    assert config.sampling.mode in ("full", "dev")
    assert config.sampling.ranges["full"]["train"] == (0, 25)  # 25 % de los préstamos
    assert config.sampling.ranges["dev"]["train"] == (0, 5)  # 5 % en desarrollo
    assert config.periods.cv_selection_years == (2006, 2009, 2012, 2015, 2018)
    assert config.periods.cv_report_years == tuple(range(2005, 2019))
    # 13 formas a priori; solo loan_age_months con pico (decisión 45).
    assert len(config.binning.trends) == 13
    assert [v for v, t in config.binning.trends.items() if t == "peak"] == [
        "loan_age_months"
    ]
    assert config.selection.forced_variables == ("ltv_indexed",)


def test_c02_oot_less_than_12_months_after_development(tmp_path):
    path = write(
        tmp_path, lambda c: c["periods"]["oot_moratorium"].update({"from": "2019-09"})
    )
    with pytest.raises(ConfigError, match="periods"):
        load_phase2_config(path)


def test_c03_development_before_representative_from(tmp_path):
    path = write(
        tmp_path, lambda c: c["periods"]["development"].update({"from": "2001-12"})
    )
    with pytest.raises(ConfigError, match="representative_from"):
        load_phase2_config(path)


def test_c04_overlapping_train_and_test_buckets(tmp_path):
    path = write(tmp_path, lambda c: c["sampling"]["full"].update(test=[20, 50]))
    with pytest.raises(ConfigError, match="sampling"):
        load_phase2_config(path)


@pytest.mark.parametrize("pair", [[30, 120], [10, 10], [-1, 5]])
def test_bucket_range_inside_n_buckets(tmp_path, pair):
    path = write(tmp_path, lambda c: c["sampling"]["dev"].update(test=pair))
    with pytest.raises(ConfigError, match="sampling.dev.test"):
        load_phase2_config(path)


def test_c05_peak_only_in_loan_age(tmp_path):
    path = write(tmp_path, lambda c: c["binning"]["trends"].update(classic_fico="peak"))
    with pytest.raises(ConfigError, match="binning.trends"):
        load_phase2_config(path)


def test_unknown_trend_is_rejected(tmp_path):
    path = write(tmp_path, lambda c: c["binning"]["trends"].update(sato="auto"))
    with pytest.raises(ConfigError, match="binning.trends.sato"):
        load_phase2_config(path)


def test_c07_unknown_key_in_new_blocks(tmp_path):
    path = write(tmp_path, lambda c: c["binning"].update(max_n_binz=8))
    with pytest.raises(ConfigError, match="max_n_binz"):
        load_phase2_config(path)


@pytest.mark.parametrize(
    "column",
    [
        "vintage",
        "snapshot_date",
        "default_12m",
        "orig_interest_rate",
        "orig_upb",
        "channel",
    ],
)
def test_s10_forbidden_columns_cannot_be_candidates(tmp_path, column):
    """Calendario, resultados y calendario encubierto (tipos, importe nominal, canal sin agrupar) nunca son
    predictores."""
    path = write(
        tmp_path, lambda c: c["binning"]["trends"].update({column: "ascending"})
    )
    with pytest.raises(ConfigError, match=column):
        load_phase2_config(path)


def test_s10_forbidden_columns_in_categorical_too(tmp_path):
    path = write(tmp_path, lambda c: c["binning"].update(categorical=["vintage"]))
    with pytest.raises(ConfigError, match="vintage"):
        load_phase2_config(path)


def test_variable_in_two_lists_is_rejected(tmp_path):
    path = write(tmp_path, lambda c: c["binning"].update(binary=["classic_fico"]))
    with pytest.raises(ConfigError, match="classic_fico"):
        load_phase2_config(path)


def test_forced_variable_must_be_a_candidate(tmp_path):
    def change(c):
        del c["binning"]["trends"]["ltv_indexed"]

    path = write(tmp_path, change)
    with pytest.raises(ConfigError, match="forced_variables"):
        load_phase2_config(path)


def test_selection_years_inside_report_years(tmp_path):
    path = write(tmp_path, lambda c: c["periods"].update(cv_selection_years=[2003]))
    with pytest.raises(ConfigError, match="cv_selection_years"):
        load_phase2_config(path)


def test_fold_needs_training_data(tmp_path):
    """El fold 2003 entrenaría hasta 2002-03: con el desarrollo desde 2002-06 no tendría train."""

    def change(c):
        c["periods"]["development"]["from"] = "2002-06"
        c["periods"]["cv_report_years"]["from"] = 2003

    path = write(tmp_path, change)
    with pytest.raises(ConfigError, match="fold 2003"):
        load_phase2_config(path)


# --- Ajustes tras la primera ejecución en dev (decisiones 58 y 59) ----------------------------------------------


def test_real_config_channel_group_and_psi_exempt():
    config = load_phase2_config(REAL)
    assert (
        "channel" not in config.binning.candidates
    )  # armonizada en channel_group (decisión 58)
    assert config.binning.kind("channel_group") == "binary"
    assert set(config.selection.psi_exempt) == {"loan_age_months", "upb_ratio"}
    assert all(
        "composición" in reason for reason in config.selection.psi_exempt.values()
    )


def test_psi_exempt_must_be_a_candidate(tmp_path):
    path = write(
        tmp_path,
        lambda c: c["selection"]["psi_exempt"].update(remaining_months="composición"),
    )
    with pytest.raises(ConfigError, match="psi_exempt: remaining_months"):
        load_phase2_config(path)


def test_psi_exempt_needs_a_reason(tmp_path):
    path = write(tmp_path, lambda c: c["selection"]["psi_exempt"].update(upb_ratio=" "))
    with pytest.raises(ConfigError, match="motivo"):
        load_phase2_config(path)


# --- Forward y scorecards (§4.5, §5.1 y §6.2) -----------------------------------------------------------------------


def test_real_config_forward_and_scorecard():
    config = load_phase2_config(REAL)
    assert config.selection.min_gini_gain_pp == 0.5
    assert config.selection.max_variables == 15
    points = config.scorecard_points
    assert (points.base_points, points.base_odds, points.pdo) == (600, 50, 20)
    assert len(config.master_scale) == 12
    assert config.master_scale[0] == 0.0005 and config.master_scale[-1] == 1.0


@pytest.mark.parametrize(
    "scale",
    [
        [0.01, 0.01, 1.0],  # no creciente
        [0.02, 0.01, 1.0],
        [0.01, 0.5],  # no termina en 1
        [0.0, 0.5, 1.0],  # un grado vacío: la PD es mayor que 0
        [],
        "0.5",
    ],
)
def test_c06_master_scale_is_increasing_and_ends_in_1(tmp_path, scale):
    path = write(tmp_path, lambda c: c.update(master_scale_upper_pd=scale))
    with pytest.raises(ConfigError, match="master_scale_upper_pd"):
        load_phase2_config(path)


@pytest.mark.parametrize(
    "key, value",
    [
        ("min_gini_gain_pp", -0.1),
        ("min_gini_gain_pp", "0,5"),
        ("max_variables", 0),
        ("max_variables", 2.5),
    ],
)
def test_forward_parameters_are_validated(tmp_path, key, value):
    path = write(tmp_path, lambda c: c["selection"].update({key: value}))
    with pytest.raises(ConfigError, match=f"selection.{key}"):
        load_phase2_config(path)


def test_max_variables_must_fit_the_forced_ones(tmp_path):
    def change(c):
        c["selection"]["forced_variables"] = ["ltv_indexed", "classic_fico"]
        c["selection"]["max_variables"] = 1

    path = write(tmp_path, change)
    with pytest.raises(ConfigError, match="max_variables"):
        load_phase2_config(path)


@pytest.mark.parametrize("key", ["base_points", "base_odds", "pdo"])
def test_scorecard_points_are_positive(tmp_path, key):
    path = write(tmp_path, lambda c: c["scorecard_points"].update({key: 0}))
    with pytest.raises(ConfigError, match=f"scorecard_points.{key}"):
        load_phase2_config(path)


# --- Validación (§7; decisiones 50 y 64-66) -------------------------------------------------------------------------


def test_real_validation_block():
    v = load_phase2_config(REAL).validation
    assert (v.gini_drop_pp.green, v.gini_drop_pp.amber) == (5, 10)
    assert (v.oe_abs_dev.green, v.oe_abs_dev.amber) == (0.2, 0.5)
    assert (v.psi.green, v.psi.amber) == (0.1, 0.25)
    assert v.min_gini_current == 0.6  # decisión 64: no se baja
    assert (v.min_defaults_per_grade, v.challenger_gap_pp) == (30, 5)
    assert (v.bootstrap_replicates, v.bootstrap_seed) == (1000, 42)


@pytest.mark.parametrize(
    ("change", "key"),
    [
        ({"psi": {"green": 0.3, "amber": 0.25}}, "validation.psi"),
        ({"psi": {"green": 0.1}}, "amber"),
        ({"min_gini_current": 0}, "min_gini_current"),
        ({"min_gini_current": 60}, "min_gini_current"),
        ({"min_defaults_per_grade": 0}, "min_defaults_per_grade"),
        ({"bootstrap": {"replicates": 99, "seed": 42}}, "replicates"),
        ({"bootstrap": {"replicates": 1000, "seed": -1}}, "seed"),
        ({"umbral": 1}, "umbral"),
    ],
)
def test_c09_validation_block_is_checked(tmp_path, change, key):
    path = write(tmp_path, lambda c: c["validation"].update(change))
    with pytest.raises(ConfigError, match=key):
        load_phase2_config(path)


# --- Retador (§5.2; decisiones 69, 71 y 72) -------------------------------------------------------------------------


def test_real_challenger_block():
    """La rejilla prerregistrada: no se amplía después de ver el resultado (decisión 69)."""
    c = load_phase2_config(REAL).challenger
    assert c.trees == (50, 100, 200, 400, 800, 1600)
    assert (c.grid["current"].num_leaves, c.grid["current"].min_data_in_leaf) == (
        (7, 31),
        (1000, 5000),
    )
    assert (c.grid["delinquent"].num_leaves, c.grid["delinquent"].min_data_in_leaf) == (
        (4, 15),
        (100, 500),
    )
    assert (c.seed, c.num_threads, c.learning_rate) == (42, 6, 0.05)
    assert c.history_variables == ("max_delinquency_12m", "months_delinquent_12m")
    assert (c.shap.rows, c.shap.interaction_rows, c.shap.top_pairs) == (20000, 2000, 10)


@pytest.mark.parametrize(
    ("change", "key"),
    [
        ({"early_stopping_rounds": 50}, "early_stopping_rounds"),
        ({"trees": [100, 50]}, "challenger.trees"),
        ({"trees": [50, 50]}, "challenger.trees"),
        ({"trees": [50]}, "challenger.trees"),  # sin valor contiguo no hay ganancia
        ({"trees": []}, "challenger.trees"),
        ({"learning_rate": 0}, "learning_rate"),
        ({"num_threads": 0}, "num_threads"),
        ({"seed": -1}, "seed"),
        ({"history_variables": ["orig_upb"]}, "history_variables"),
        ({"history_variables": []}, "history_variables"),
        ({"shap": {"rows": 10, "interaction_rows": 20, "top_pairs": 3}}, "interaction_rows"),
        (
            {"grid": {"current": {"num_leaves": [7, 31], "min_data_in_leaf": [10, 20]}}},
            "delinquent",
        ),
        (
            {
                "grid": {
                    s: {"num_leaves": [1, 7], "min_data_in_leaf": [10, 20]}
                    for s in ("current", "delinquent")
                }
            },
            "num_leaves",
        ),
    ],
)  # fmt: skip
def test_challenger_block_is_checked(tmp_path, change, key):
    path = write(tmp_path, lambda c: c["challenger"].update(change))
    with pytest.raises(ConfigError, match=key):
        load_phase2_config(path)
