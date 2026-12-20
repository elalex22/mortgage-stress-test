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


class ConfigError(ValueError):
    """La configuración no es válida."""


@dataclass(frozen=True, slots=True)
class Config:
    performance_cutoff: date
    vintage_set: str
    vintages_dev: tuple[int, ...]
    vintages_full: tuple[int, ...]
    max_null_pct_key_fields: float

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
        root["quality_thresholds"], "quality_thresholds", {"max_null_pct_key_fields"}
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

    max_null = thresholds["max_null_pct_key_fields"]
    if (
        isinstance(max_null, bool)
        or not isinstance(max_null, int | float)
        or not 0 <= max_null <= 100
    ):
        raise ConfigError("max_null_pct_key_fields debe ser un número entre 0 y 100")

    config = Config(
        performance_cutoff=_first_day(data["performance_cutoff"]),
        vintage_set=data["vintage_set"],
        vintages_dev=dev,
        vintages_full=tuple(range(first, last + 1)),
        max_null_pct_key_fields=float(max_null),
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


def _first_day(value: Any) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ConfigError(f"performance_cutoff debe ser 'YYYY-MM', no {value!r}")
    return date(int(value[:4]), int(value[5:]), 1)
