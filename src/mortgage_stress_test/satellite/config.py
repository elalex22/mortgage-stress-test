"""Lectura y validación de los parámetros de la Fase 3 (docs/SPEC_fase3.md §10).

Mismo patrón que `data/config.py` y `pd/config.py`: todo se valida al arrancar y las claves desconocidas se rechazan. Aquí
importa más que en las otras fases, porque los criterios de aceptación están en este fichero: una clave mal escrita no puede
pasar en silencio y dejar que valga un número que nadie fijó.

`representative_from` y `sensitivity_from` no se repiten aquí: se leen de `configs/phase1.yaml`, a través de phase2.yaml.
"""

from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any

import yaml

from mortgage_stress_test.data.config import ConfigError, _first_day, _integer, _section
from mortgage_stress_test.pd.config import (
    MIN_BOOTSTRAP_REPLICATES,
    Period,
    Phase2Config,
    _number,
    _url,
    load_phase2_config,
)
from mortgage_stress_test.pd.validation import AGE_TOP

# Las variables que el código sabe construir (§2.2). El YAML elige entre ellas; no puede inventar otras.
MAIN_VARIABLES = ("unemp_level", "unemp_change", "hpi_growth")
ALTERNATIVE_VARIABLES = ("gdp_growth", "mortgage_rate_change", "bbb_spread")
FRED_KEYS = ("unemployment", "hpi", "state_unemployment_suffix")
FED_FILES = ("baseline", "severely_adverse", "historic")
QUARTER_MONTHS = (3, 6, 9, 12)  # los snapshots son el último mes de cada trimestre


@dataclass(frozen=True, slots=True)
class ExternalConfig:
    fred_series: dict[str, str]
    fed_scenarios: dict[str, str]  # escenario -> URL del CSV


@dataclass(frozen=True, slots=True)
class CellsConfig:
    pd_band_width_logit: float
    cohort_group_upper_years: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class IndexConfig:
    age_groups: tuple[tuple[int, int], ...]  # (desde, hasta), en años de antigüedad
    excluded: Period


@dataclass(frozen=True, slots=True)
class SatelliteConfig:
    window: tuple[int, int]  # trimestres respecto al del snapshot, los dos incluidos
    variables: tuple[str, ...]
    alternatives: tuple[str, ...]
    newey_west_lag: int  # el que decide
    newey_west_report: tuple[int, ...]  # los que solo se informan
    block_quarters: int
    replicates: int
    seed: int


@dataclass(frozen=True, slots=True)
class ValidationConfig:
    blocks: tuple[Period, ...]
    crisis_block: int
    purge_quarters: int
    rise_base: Period
    rise_peak: Period
    min_share: float


@dataclass(frozen=True, slots=True)
class ScenarioConfig:
    jump_off: date
    last_quarter: date
    replay_from: date
    anchor_observed: Period
    half_life_quarters: int
    aid_scenario_quarters: int


@dataclass(frozen=True, slots=True)
class Phase3Config:
    phase2_config: Path
    phase2: Phase2Config
    external: ExternalConfig
    cells: CellsConfig
    index: IndexConfig
    satellite: SatelliteConfig
    validation: ValidationConfig
    scenarios: ScenarioConfig

    @property
    def representative_from(self) -> date:
        return self.phase2.phase1.target.representative_from

    @property
    def sensitivity_from(self) -> date | None:
        return self.phase2.phase1.target.sensitivity_from


def load_phase3_config(path: Path) -> Phase3Config:
    """Lee el YAML y devuelve la configuración validada."""
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"No existe el fichero de configuración {path}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} no es un YAML válido: {error}") from error

    root = _section(
        content,
        "raíz",
        {
            "inputs",
            "external",
            "cells",
            "index",
            "satellite",
            "validation",
            "scenarios",
        },
    )
    inputs = _section(root["inputs"], "inputs", {"phase2_config"})
    phase2_path = _phase2_path(inputs["phase2_config"], path)
    phase2 = load_phase2_config(phase2_path)
    start = phase2.phase1.target.representative_from
    if start is None:
        raise ConfigError(
            "La Fase 3 necesita snapshots.representative_from en la configuración de la Fase 1"
        )
    index = _index(root["index"])
    return Phase3Config(
        phase2_config=phase2_path,
        phase2=phase2,
        external=_external(root["external"]),
        cells=_cells(root["cells"]),
        index=index,
        satellite=_satellite(root["satellite"]),
        validation=_validation(root["validation"], start, index.excluded),
        scenarios=_scenarios(root["scenarios"]),
    )  # fmt: skip


def _phase2_path(value: Any, config_path: Path) -> Path:
    """Ruta a phase2.yaml: tal cual, o relativa a la raíz del proyecto (la carpeta que contiene configs/)."""
    if not isinstance(value, str) or not value:
        raise ConfigError("inputs.phase2_config debe ser una ruta")
    candidate = Path(value)
    if not candidate.is_absolute() and not candidate.exists():
        candidate = config_path.resolve().parent.parent / value
    if not candidate.exists():
        raise ConfigError(f"inputs.phase2_config: no existe {value}")
    return candidate


# --- Fechas ---------------------------------------------------------------------------------------------------------


def next_quarter(day: date) -> date:
    """El snapshot siguiente: 2019-12 -> 2020-03."""
    return date(day.year + (day.month == 12), day.month % 12 + 3, 1)


def _quarter(value: Any, name: str) -> date:
    day = _first_day(value, name)
    if day.month not in QUARTER_MONTHS:
        raise ConfigError(
            f"{name}: {value!r} no es el mes de un trimestre (03, 06, 09 o 12)"
        )
    return day


def _range(value: Any, name: str) -> Period:
    """`[desde, hasta]` o `{from, to}`, con los dos trimestres incluidos."""
    if isinstance(value, dict):
        block = _section(value, name, {"from", "to"})
        value = [block["from"], block["to"]]
    if not isinstance(value, list) or len(value) != 2:
        raise ConfigError(f"{name} debe ser [desde, hasta]")
    start, end = (_quarter(v, name) for v in value)
    if start > end:
        raise ConfigError(f"{name}: el inicio es posterior al final")
    return Period(start, end)


# --- Bloques --------------------------------------------------------------------------------------------------------


def _external(value: Any) -> ExternalConfig:
    block = _section(value, "external", {"fred_series", "fed_scenarios"})
    series = _section(block["fred_series"], "external.fred_series", set(FRED_KEYS))
    for name, series_id in series.items():
        if (
            not isinstance(series_id, str)
            or not series_id.isalnum()
            or not series_id.isupper()
        ):
            raise ConfigError(
                f"external.fred_series.{name}: {series_id!r} no es un id de FRED"
            )
    files = _section(block["fed_scenarios"], "external.fed_scenarios", set(FED_FILES))
    return ExternalConfig(
        fred_series=dict(series),
        fed_scenarios={k: _url(files[k], f"external.fed_scenarios.{k}") for k in FED_FILES},
    )  # fmt: skip


def _cells(value: Any) -> CellsConfig:
    block = _section(
        value, "cells", {"pd_band_width_logit", "cohort_group_upper_years"}
    )
    name = "cells.cohort_group_upper_years"
    years = block["cohort_group_upper_years"]
    if not isinstance(years, list) or not years:
        raise ConfigError(f"{name} debe ser una lista de años no vacía")
    years = tuple(_integer(y, name) for y in years)
    if any(b <= a for a, b in pairwise(years)):
        raise ConfigError(f"{name} debe ser estrictamente creciente")
    width = _number(
        block["pd_band_width_logit"], "cells.pd_band_width_logit", 0, 10, open_low=True
    )
    return CellsConfig(width, years)  # fmt: skip


def _index(value: Any) -> IndexConfig:
    block = _section(value, "index", {"age_groups", "excluded_snapshots"})
    name = "index.age_groups"
    groups = block["age_groups"]
    if not isinstance(groups, list) or not groups:
        raise ConfigError(f"{name} debe ser una lista no vacía")
    parsed = []
    for item in groups:
        pair = item if isinstance(item, list) else [item, item]
        if len(pair) != 2:
            raise ConfigError(f"{name}: cada grupo es un año o [desde, hasta]")
        parsed.append(tuple(_integer(v, name) for v in pair))
    # Deben cubrir 0..AGE_TOP sin huecos ni solapes: un año sin grupo dejaría celdas fuera del modelo sin avisar.
    expected = 0
    for low, high in parsed:
        if low != expected or high < low:
            raise ConfigError(
                f"{name}: los grupos deben ir seguidos y crecientes desde 0 hasta {AGE_TOP}"
            )
        expected = high + 1
    if expected != AGE_TOP + 1:
        raise ConfigError(
            f"{name}: los grupos deben ir seguidos y crecientes desde 0 hasta {AGE_TOP}"
        )
    return IndexConfig(tuple(parsed), _range(block["excluded_snapshots"], "index.excluded_snapshots"))  # fmt: skip


def _names(value: Any, name: str, allowed: tuple[str, ...]) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or len(set(map(str, value))) != len(value)
    ):
        raise ConfigError(
            f"{name} debe ser una lista de variables no vacía y sin repetidas"
        )
    if unknown := [v for v in value if v not in allowed]:
        raise ConfigError(
            f"{name}: variables desconocidas {unknown}; se admiten {list(allowed)}"
        )
    return tuple(value)


def _positive(value: Any, name: str) -> int:
    number = _integer(value, name)
    if number < 1:
        raise ConfigError(f"{name} debe ser al menos 1")
    return number


def _satellite(value: Any) -> SatelliteConfig:
    block = _section(
        value,
        "satellite",
        {
            "window_quarters",
            "variables",
            "alternatives",
            "newey_west_lags",
            "bootstrap",
        },
    )
    window = _section(
        block["window_quarters"], "satellite.window_quarters", {"from", "to"}
    )
    start, end = (
        _integer(window[k], f"satellite.window_quarters.{k}") for k in ("from", "to")
    )
    if start >= end:
        raise ConfigError(
            "satellite.window_quarters: 'from' debe ser anterior a 'to' (el cambio necesita dos puntos)"
        )
    lags = _section(
        block["newey_west_lags"], "satellite.newey_west_lags", {"decision", "report"}
    )
    name = "satellite.newey_west_lags.report"
    if not isinstance(lags["report"], list):
        raise ConfigError(f"{name} debe ser una lista")
    bootstrap = _section(
        block["bootstrap"],
        "satellite.bootstrap",
        {"block_quarters", "replicates", "seed"},
    )
    replicates = _integer(bootstrap["replicates"], "satellite.bootstrap.replicates")
    if replicates < MIN_BOOTSTRAP_REPLICATES:
        raise ConfigError(
            f"satellite.bootstrap.replicates debe ser al menos {MIN_BOOTSTRAP_REPLICATES}"
        )
    seed = _integer(bootstrap["seed"], "satellite.bootstrap.seed")
    if seed < 0:
        raise ConfigError("satellite.bootstrap.seed no puede ser negativa")
    return SatelliteConfig(
        window=(start, end),
        variables=_names(block["variables"], "satellite.variables", MAIN_VARIABLES),
        alternatives=_names(block["alternatives"], "satellite.alternatives", ALTERNATIVE_VARIABLES),
        newey_west_lag=_positive(lags["decision"], "satellite.newey_west_lags.decision"),
        newey_west_report=tuple(_positive(v, name) for v in lags["report"]),
        block_quarters=_positive(bootstrap["block_quarters"], "satellite.bootstrap.block_quarters"),
        replicates=replicates,
        seed=seed,
    )  # fmt: skip


def _validation(value: Any, start: date, excluded: Period) -> ValidationConfig:
    block = _section(
        value, "validation", {"blocks", "crisis_block", "purge_quarters", "crisis_rise"}
    )
    if not isinstance(block["blocks"], list) or len(block["blocks"]) < 2:
        raise ConfigError(
            "validation.blocks debe ser una lista de al menos dos bloques"
        )
    blocks = tuple(
        _range(v, f"validation.blocks[{i}]") for i, v in enumerate(block["blocks"])
    )
    _check_partition(blocks, start, excluded)
    crisis = _integer(block["crisis_block"], "validation.crisis_block")
    if not 0 <= crisis < len(blocks):
        raise ConfigError(
            f"validation.crisis_block debe estar entre 0 y {len(blocks) - 1}"
        )
    purge = _integer(block["purge_quarters"], "validation.purge_quarters")
    if purge < 0:
        raise ConfigError("validation.purge_quarters no puede ser negativo")
    rise = _section(
        block["crisis_rise"], "validation.crisis_rise", {"base", "peak", "min_share"}
    )
    base = _range(rise["base"], "validation.crisis_rise.base")
    peak = _range(rise["peak"], "validation.crisis_rise.peak")
    if base.end >= peak.start:
        raise ConfigError(
            "validation.crisis_rise: 'base' debe acabar antes de que empiece 'peak'"
        )
    share = _number(
        rise["min_share"], "validation.crisis_rise.min_share", 0, 1, open_low=True
    )
    return ValidationConfig(blocks, crisis, purge, base, peak, share)  # fmt: skip


def _check_partition(blocks: tuple[Period, ...], start: date, excluded: Period) -> None:
    """Los bloques no se solapan y, desde `representative_from` hasta el final del último, cada trimestre no excluido está
    en uno. Si no, la prueba de bloques (decisión 91) dejaría trimestres sin predecir."""
    if any(b.start <= a.end for a, b in pairwise(blocks)):
        raise ConfigError("validation.blocks: hay bloques solapados o desordenados")
    if blocks[0].start != start:
        raise ConfigError(
            f"validation.blocks debe empezar en representative_from ({start:%Y-%m}), no en {blocks[0].start:%Y-%m}"
        )
    day = start
    while day <= blocks[-1].end:
        inside = any(b.start <= day <= b.end for b in blocks)
        if not inside and not excluded.start <= day <= excluded.end:
            raise ConfigError(
                f"validation.blocks: el trimestre {day:%Y-%m} no está en ningún bloque ni excluido"
            )
        day = next_quarter(day)


def _scenarios(value: Any) -> ScenarioConfig:
    block = _section(
        value,
        "scenarios",
        {"jump_off", "last_quarter", "replay_from", "anchor", "aid_scenario_quarters"},
    )
    jump_off, last, replay = (
        _quarter(block[k], f"scenarios.{k}")
        for k in ("jump_off", "last_quarter", "replay_from")
    )
    if not replay < jump_off < last:
        raise ConfigError(
            "scenarios: debe cumplirse replay_from < jump_off < last_quarter"
        )
    anchor = _section(
        block["anchor"], "scenarios.anchor", {"observed", "half_life_quarters"}
    )
    observed = _range(anchor["observed"], "scenarios.anchor.observed")
    if observed.end > jump_off:
        raise ConfigError(
            "scenarios.anchor.observed no puede pasar del punto de partida"
        )
    aid = _integer(block["aid_scenario_quarters"], "scenarios.aid_scenario_quarters")
    if aid < 0:
        raise ConfigError("scenarios.aid_scenario_quarters no puede ser negativo")
    return ScenarioConfig(
        jump_off=jump_off,
        last_quarter=last,
        replay_from=replay,
        anchor_observed=observed,
        half_life_quarters=_positive(anchor["half_life_quarters"], "scenarios.anchor.half_life_quarters"),
        aid_scenario_quarters=aid,
    )  # fmt: skip
