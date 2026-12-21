"""Lectura y validación de los parámetros de la Fase 1 (docs/SPEC.md §6).

Se valida todo al arrancar: es preferible un error inmediato a descubrir un parámetro mal escrito tras media hora
de ingesta. Por el mismo motivo se rechazan las claves desconocidas, que suelen ser erratas.
"""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

VINTAGE_SETS = ("dev", "full")

# Umbrales de los avisos W (SPEC §5.2), todos en porcentaje. Cada uno es también un campo de `Config`.
THRESHOLDS = (
    "max_null_pct_key_fields",
    "max_orig_without_perf_pct",
    "max_loans_with_gaps_pct",
    "max_unknown_status_pct",
    "max_disappeared_pct",
    "max_wrong_loss_sign_pct",
    "max_loan_id_mismatch_pct",
)


class ConfigError(ValueError):
    """La configuración no es válida."""


@dataclass(frozen=True, slots=True)
class Config:
    performance_cutoff: date
    vintage_set: str
    vintages_dev: tuple[int, ...]
    vintages_full: tuple[int, ...]
    max_null_pct_key_fields: float
    max_orig_without_perf_pct: float
    max_loans_with_gaps_pct: float
    max_unknown_status_pct: float
    max_disappeared_pct: float
    max_wrong_loss_sign_pct: float
    max_loan_id_mismatch_pct: float

    def vintages(self, vintage_set: str | None = None) -> tuple[int, ...]:
        """Devuelve la lista pedida o, si no se indica, la que elige la configuración."""
        chosen = vintage_set or self.vintage_set
        if chosen not in VINTAGE_SETS:
            raise ConfigError(
                f"vintage_set debe ser {' o '.join(VINTAGE_SETS)}, no {chosen!r}"
            )
        return self.vintages_dev if chosen == "dev" else self.vintages_full


def load_config(path: Path) -> Config:
    """Lee el YAML y devuelve la configuración validada."""
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"No existe el fichero de configuración {path}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} no es un YAML válido: {error}") from error

    root = _section(content, "raíz", {"data", "quality_thresholds"})
    data = _section(
        root["data"],
        "data",
        {"performance_cutoff", "vintage_set", "vintages_dev", "vintages_full"},
    )
    thresholds = _section(
        root["quality_thresholds"], "quality_thresholds", set(THRESHOLDS)
    )

    limits = _section(data["vintages_full"], "vintages_full", {"from", "to"})
    first, last = (_year(limits[key], f"vintages_full.{key}") for key in ("from", "to"))
    if first > last:
        raise ConfigError("vintages_full: 'from' es posterior a 'to'")

    dev = data["vintages_dev"]
    if not isinstance(dev, list) or not dev:
        raise ConfigError("vintages_dev debe ser una lista de años no vacía")
    dev = tuple(sorted({_year(year, "vintages_dev") for year in dev}))
    if outside := [year for year in dev if not first <= year <= last]:
        raise ConfigError(f"vintages_dev tiene años fuera de vintages_full: {outside}")

    config = Config(
        performance_cutoff=_first_day(data["performance_cutoff"]),
        vintage_set=data["vintage_set"],
        vintages_dev=dev,
        vintages_full=tuple(range(first, last + 1)),
        **{name: _percentage(thresholds[name], name) for name in THRESHOLDS},
    )
    config.vintages()  # comprueba vintage_set
    return config


def _section(value: Any, name: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"Falta la sección {name} o no tiene claves")
    if missing := keys - value.keys():
        raise ConfigError(f"{name}: faltan {sorted(missing)}")
    if unknown := value.keys() - keys:
        raise ConfigError(f"{name}: claves desconocidas {sorted(map(str, unknown))}")
    return value


def _year(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name}: {value!r} no es un año")
    return value


def _percentage(value: Any, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not 0 <= value <= 100
    ):
        raise ConfigError(f"{name} debe ser un número entre 0 y 100")
    return float(value)


def _first_day(value: Any) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ConfigError(f"performance_cutoff debe ser 'YYYY-MM', no {value!r}")
    return date(int(value[:4]), int(value[5:]), 1)
