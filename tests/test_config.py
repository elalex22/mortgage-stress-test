"""Tests de la configuración: los valores del repositorio y el rechazo de los no admitidos."""

from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
import yaml

from mortgage_stress_test.data.config import ConfigError, load_config

CONFIG = Path(__file__).parents[1] / "configs" / "phase1.yaml"


def test_repository_config():
    config = load_config(CONFIG)
    assert config.performance_cutoff == date(2026, 6, 1)
    assert config.vintages() == config.vintages(config.vintage_set)
    assert set(config.vintages("dev")) < set(config.vintages("full"))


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
    ],
)
def test_invalid_values_fail(tmp_path, section, key, value):
    content = deepcopy(yaml.safe_load(CONFIG.read_text(encoding="utf-8")))
    content[section][key] = value
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_missing_file_or_section_fails(tmp_path):
    with pytest.raises(ConfigError, match="No existe"):
        load_config(tmp_path / "none.yaml")
    path = tmp_path / "config.yaml"
    path.write_text("data:\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
