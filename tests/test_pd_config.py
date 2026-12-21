"""Configuración de la Fase 2 (docs/SPEC_fase2.md §10 y §11.1).

Solo existen los bloques `inputs`, `external` y `features`; los demás se añadirán con el código que los lea.
"""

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
