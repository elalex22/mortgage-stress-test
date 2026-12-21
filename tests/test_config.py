"""Tests de la configuración: los valores del repositorio y el rechazo de los no admitidos.

Incluye S05 y S06 de docs/SPEC.md §7.6: son errores de configuración, no del cálculo del target, así que se validan
al arrancar y ya pasan antes de implementar el target (docs/decisions/0001, decisión 25).
"""

import re
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
import yaml

from mortgage_stress_test.data.config import ConfigError, load_config

CONFIG = Path(__file__).parents[1] / "configs" / "phase1.yaml"


def write_config(tmp_path: Path, section: str, key: str, value) -> Path:
    """Copia la configuración del repositorio con un solo valor cambiado."""
    content = deepcopy(yaml.safe_load(CONFIG.read_text(encoding="utf-8")))
    content[section][key] = value
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


def test_repository_config():
    config = load_config(CONFIG)
    assert config.performance_cutoff == date(2026, 6, 1)
    assert config.vintages() == config.vintages(config.vintage_set)
    assert set(config.vintages("dev")) < set(config.vintages("full"))


def test_repository_target_config():
    """Los valores por defecto de SPEC §6. Los ZBC llegan como texto: '02', no 2."""
    target = load_config(CONFIG).target
    assert (target.snapshot_frequency, target.horizon_months) == ("quarterly", 12)
    # Fijado con el EDA de los datos reales (decisión 29): primera fecha con 4 vintages de cuota >= 5 %.
    assert target.representative_from == date(2002, 3, 1)
    # Primera fecha en que la antigüedad media varía menos de 1 mes en un año: sensibilidad de la Fase 3.
    assert target.sensitivity_from == date(2013, 3, 1)
    assert target.dpd_threshold == 3
    assert target.default_zbc == ("02", "03", "09", "15")
    assert target.ambiguous_exit_zbc == ("16", "96")
    assert target.max_unknown_months == 2
    assert target.prior_default_policy == "absorbing"
    assert target.exempt_assistance_plans == ("F",)
    assert target.exempt_disaster is True
    assert target.exclude_harp is False
    assert target.exempt_forbearance == {"main": True, "strict": False}


def test_s05_only_absorbing_prior_default_policy(tmp_path):
    """S05: la reentrada tras una cura es trabajo futuro; otro valor no puede aparentar que funciona."""
    path = write_config(tmp_path, "default", "prior_default_policy", "cure")
    with pytest.raises(ConfigError, match="prior_default_policy"):
        load_config(path)


def test_s06_horizon_must_be_12(tmp_path):
    """S06: con otro horizonte, la columna `default_12m` guardaría algo distinto de lo que dice su nombre."""
    path = write_config(tmp_path, "snapshots", "horizon_months", 24)
    with pytest.raises(ConfigError, match="horizon_months"):
        load_config(path)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("data", "vintage_set", "all"),
        ("data", "vintages_dev", []),
        ("data", "vintages_dev", [1998]),
        ("data", "vintages_dev", ["2007"]),
        ("data", "vintages_full", {"from": 2025, "to": 1999}),
        ("data", "vintages_full", {"from": 1999}),
        ("data", "performance_cutoff", "2026-13"),
        ("data", "performance_cutoff", 202606),
        ("data", "vintage_sett", "dev"),
        ("quality_thresholds", "max_null_pct_key_fields", 101),
        ("quality_thresholds", "max_null_pct_key_fields", "10"),
        ("quality_thresholds", "max_disappeared_pct", -1),
        ("quality_thresholds", "max_loans_with_gaps_pct", True),
        # Fechas de snapshot (SPEC §4.2)
        ("snapshots", "snapshot_frequency", "annual"),
        ("snapshots", "horizon_months", "12"),
        ("snapshots", "horizon_months", True),
        ("snapshots", "representative_from", "2005"),
        ("snapshots", "representative_from", 2005),
        ("snapshots", "sensitivity_from", "2013"),
        (
            "snapshots",
            "sensitivity_from",
            "2002-03",
        ),  # igual que representative_from: no prueba nada
        ("snapshots", "sensitivity_from", "1999-03"),  # anterior
        ("snapshots", "frequency", "quarterly"),
        # Evento de default y resultado de la ventana (SPEC §4.1 y §4.4)
        ("default", "dpd_threshold", 0),
        ("default", "dpd_threshold", 3.0),
        ("default", "dpd_threshold", True),
        ("default", "default_zbc", [2, 3, 9, 15]),  # YAML sin comillas: la trampa de §6
        ("default", "default_zbc", "02"),
        ("default", "default_zbc", []),
        ("default", "default_zbc", ["02", "42"]),  # fuera del dominio de Q7
        ("default", "default_zbc", ["01", "02"]),  # un prepago no es un default
        ("default", "ambiguous_exit_zbc", ["16", "03"]),  # 03 ya es default
        ("default", "ambiguous_exit_zbc", ["01"]),
        ("default", "max_unknown_months", -1),
        ("default", "max_unknown_months", 12),  # toda la ventana desconocida
        ("default", "max_unknown_months", None),
        ("default", "exempt_assistance_plans", ["F", "X"]),
        ("default", "exempt_assistance_plans", "F"),
        ("default", "exempt_disaster", "true"),
        # Población y variantes (SPEC §4.3 y §4.5)
        ("population", "exclude_harp", 1),
        ("variants", "main", {"exempt_forbearance": "yes"}),
        ("variants", "main", {}),
        ("variants", "main", {"exempt_forbearance": True, "extra": 1}),
        ("variants", "baseline", {"exempt_forbearance": True}),
    ],
)
def test_invalid_values_fail(tmp_path, section, key, value):
    """El error debe nombrar la clave: así se comprueba que se rechaza por el motivo que prueba el caso."""
    with pytest.raises(ConfigError, match=re.escape(key)):
        load_config(write_config(tmp_path, section, key, value))


@pytest.mark.parametrize("section", ["snapshots", "default", "population", "variants"])
def test_missing_target_section_fails(tmp_path, section):
    content = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    del content[section]
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    with pytest.raises(ConfigError, match=section):
        load_config(path)


def test_valid_alternatives_are_accepted(tmp_path):
    """Los otros valores admitidos también cargan: el validador no debe ser más estricto que la SPEC."""
    content = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    content["snapshots"] |= {
        "snapshot_frequency": "monthly",
        "representative_from": "2003-03",
        "sensitivity_from": None,
    }
    content["default"] |= {
        "ambiguous_exit_zbc": [],
        "max_unknown_months": 0,
        "exempt_assistance_plans": [],
        "exempt_disaster": False,
    }
    content["population"]["exclude_harp"] = True
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    target = load_config(path).target
    assert target.snapshot_frequency == "monthly"
    assert target.representative_from == date(2003, 3, 1)
    assert target.sensitivity_from is None
    assert (target.ambiguous_exit_zbc, target.exempt_assistance_plans) == ((), ())
    assert (target.max_unknown_months, target.exempt_disaster) == (0, False)
    assert target.exclude_harp is True


def test_sensitivity_from_needs_representative_from(tmp_path):
    """Sin representative_from no hay inicio con el que comparar: la sensibilidad no tiene sentido."""
    content = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    content["snapshots"]["representative_from"] = None
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    with pytest.raises(ConfigError, match="sensitivity_from"):
        load_config(path)


def test_missing_file_or_section_fails(tmp_path):
    with pytest.raises(ConfigError, match="No existe"):
        load_config(tmp_path / "none.yaml")
    path = tmp_path / "config.yaml"
    path.write_text("data:\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
