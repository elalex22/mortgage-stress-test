"""Parámetros de la Fase 3 (`configs/phase3.yaml`; docs/SPEC_fase3.md §10 y §11.1)."""

import copy
from datetime import date
from pathlib import Path

import pytest
import yaml

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.pd.config import Period
from mortgage_stress_test.satellite.config import load_phase3_config

REPO = Path(__file__).parents[1]
CONFIG_PATH = REPO / "configs" / "phase3.yaml"


def content() -> dict:
    """El YAML real, con la ruta de phase2.yaml absoluta para poder escribirlo en cualquier carpeta."""
    values = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    values["inputs"]["phase2_config"] = str(REPO / "configs" / "phase2.yaml")
    return values


def load(tmp_path: Path, values: dict):
    path = tmp_path / "phase3.yaml"
    path.write_text(yaml.safe_dump(values), encoding="utf-8")
    return load_phase3_config(path)


def changed(keys: str, value) -> dict:
    """Copia del contenido real con `a.b.c` sustituido por `value`."""
    values = copy.deepcopy(content())
    *parents, last = keys.split(".")
    block = values
    for name in parents:
        block = block[name]
    block[last] = value
    return values


def test_q01_the_real_file_loads():
    config = load_phase3_config(CONFIG_PATH)
    assert config.representative_from == date(2002, 3, 1)
    assert config.sensitivity_from == date(2013, 3, 1)
    assert config.phase2.sampling.mode == "full"
    assert config.cells.pd_band_width_logit == 0.25
    assert config.cells.cohort_group_upper_years == (2002, 2004, 2008, 2012, 2019)
    assert config.index.age_groups[:2] == ((0, 0), (1, 1))
    assert config.index.age_groups[-2:] == ((7, 9), (10, 10))
    assert config.index.excluded == Period(date(2019, 6, 1), date(2021, 3, 1))
    assert config.satellite.window == (-1, 3)
    assert config.satellite.variables == ("unemp_level", "unemp_change", "hpi_growth")
    assert config.satellite.newey_west_lag == 8
    assert config.satellite.newey_west_report == (4, 12)
    assert len(config.validation.blocks) == 4
    assert config.validation.blocks[config.validation.crisis_block] == Period(
        date(2007, 3, 1), date(2011, 12, 1)
    )
    assert config.scenarios.jump_off == date(2025, 12, 1)
    assert config.scenarios.replay_from == date(2006, 12, 1)
    assert config.external.fred_series["unemployment"] == "UNRATE"
    assert set(config.external.fed_scenarios) == {
        "baseline",
        "severely_adverse",
        "historic",
    }


@pytest.mark.parametrize(
    ("keys", "name"),
    [
        ("satelite", "satelite"),
        ("cells.pd_band_width", "pd_band_width"),
        ("validation.crisis_rise.minimum", "minimum"),
        ("scenarios.anchor.halflife", "halflife"),
    ],
)
def test_q02_an_unknown_key_is_named(tmp_path, keys, name):
    with pytest.raises(ConfigError, match=name):
        load(tmp_path, changed(keys, 1))


@pytest.mark.parametrize(
    ("blocks", "message"),
    [
        # Solapados: el segundo empieza dentro del primero.
        (
            [
                ["2002-03", "2006-12"],
                ["2006-12", "2011-12"],
                ["2012-03", "2019-03"],
                ["2021-06", "2025-06"],
            ],
            "solap",
        ),
        # Un trimestre no excluido queda fuera de todos (2007-03).
        (
            [
                ["2002-03", "2006-12"],
                ["2007-06", "2011-12"],
                ["2012-03", "2019-03"],
                ["2021-06", "2025-06"],
            ],
            "2007-03",
        ),
        # No empieza en representative_from.
        (
            [
                ["2002-06", "2006-12"],
                ["2007-03", "2011-12"],
                ["2012-03", "2019-03"],
                ["2021-06", "2025-06"],
            ],
            "2002-03",
        ),
        # Mes que no es de snapshot.
        (
            [
                ["2002-03", "2006-11"],
                ["2007-03", "2011-12"],
                ["2012-03", "2019-03"],
                ["2021-06", "2025-06"],
            ],
            "trimestre",
        ),
    ],
)
def test_q03_blocks_must_partition_the_sample(tmp_path, blocks, message):
    with pytest.raises(ConfigError, match=message):
        load(tmp_path, changed("validation.blocks", blocks))


def test_q03_the_excluded_quarters_do_not_need_a_block(tmp_path):
    """El hueco de la COVID (2019-06 a 2021-03) entre el tercer y el cuarto bloque es correcto."""
    assert load(tmp_path, content()).validation.blocks[3].start == date(2021, 6, 1)


@pytest.mark.parametrize(
    ("keys", "value"),
    [
        ("cells.cohort_group_upper_years", [2002, 2004, 2004, 2012]),
        ("cells.cohort_group_upper_years", [2004, 2002]),
        ("cells.cohort_group_upper_years", []),
        ("index.age_groups", [0, 2, 1, 3, 4, 5, 6, [7, 9], 10]),
        ("index.age_groups", [0, 1, 2, 3, 4, 5, [7, 9], 10]),  # falta el 6
        ("index.age_groups", [1, 2, 3, 4, 5, 6, [7, 9], 10]),  # no empieza en 0
        ("index.age_groups", [0, 1, 2, 3, 4, 5, 6, [7, 9]]),  # no llega al 10
        ("index.age_groups", [0, 1, 2, 3, 4, 5, 6, [9, 7], 10]),
    ],
)
def test_q04_groups_must_be_increasing(tmp_path, keys, value):
    with pytest.raises(ConfigError, match=keys.split(".")[-1]):
        load(tmp_path, changed(keys, value))


@pytest.mark.parametrize(
    ("keys", "value", "message"),
    [
        ("cells.pd_band_width_logit", 0, "pd_band_width_logit"),
        ("satellite.window_quarters", {"from": 3, "to": -1}, "window_quarters"),
        ("satellite.variables", ["unemp_level", "paro"], "paro"),
        ("satellite.bootstrap", {"block_quarters": 8, "replicates": 10, "seed": 42}, "replicates"),
        ("index.excluded_snapshots", {"from": "2021-03", "to": "2019-06"}, "excluded_snapshots"),
        ("validation.crisis_block", 4, "crisis_block"),
        ("scenarios.replay_from", "2026-03", "replay_from"),
        ("external.fed_scenarios", {"baseline": "http://x", "severely_adverse": "https://y", "historic": "https://z"}, "baseline"),
    ],
)  # fmt: skip
def test_invalid_values_are_rejected(tmp_path, keys, value, message):
    with pytest.raises(ConfigError, match=message):
        load(tmp_path, changed(keys, value))


def test_a_missing_file_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="No existe"):
        load_phase3_config(tmp_path / "no.yaml")
