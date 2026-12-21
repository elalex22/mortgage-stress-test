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

from mortgage_stress_test.data.quality import ZERO_BALANCE_CODES

VINTAGE_SETS = ("dev", "full")

# Parámetros del target (SPEC §4 y §6). Los dominios son constantes: un valor fuera de ellos cambiaría el significado
# de `default_12m`, no solo su valor.
SNAPSHOT_FREQUENCIES = ("quarterly", "monthly")
HORIZON_MONTHS = 12
PRIOR_DEFAULT_POLICIES = ("absorbing",)
ASSISTANCE_PLANS = ("F", "R", "T")
VARIANTS = ("main", "strict")
PREPAYMENT_ZBC = "01"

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
class TargetConfig:
    """Parámetros de la tabla de modelización: bloques `snapshots`, `default`, `population` y `variants`.

    `exempt_forbearance` dice, por variante, si la exención de E1 está activa; `exempt_assistance_plans` y
    `exempt_disaster` concretan qué exime cuando lo está (SPEC §4.1 y §4.5).
    """

    snapshot_frequency: str
    horizon_months: int
    representative_from: date | None
    sensitivity_from: (
        date | None
    )  # inicio posterior para la sensibilidad de la Fase 3 (decisión 29)
    dpd_threshold: int
    default_zbc: tuple[str, ...]
    ambiguous_exit_zbc: tuple[str, ...]
    max_unknown_months: int
    prior_default_policy: str
    exempt_assistance_plans: tuple[str, ...]
    exempt_disaster: bool
    exclude_harp: bool
    exempt_forbearance: dict[str, bool]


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
    target: TargetConfig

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

    root = _section(
        content,
        "raíz",
        {
            "data",
            "snapshots",
            "default",
            "population",
            "variants",
            "quality_thresholds",
        },
    )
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
        performance_cutoff=_first_day(data["performance_cutoff"], "performance_cutoff"),
        vintage_set=data["vintage_set"],
        vintages_dev=dev,
        vintages_full=tuple(range(first, last + 1)),
        **{name: _percentage(thresholds[name], name) for name in THRESHOLDS},
        target=_target(root),
    )
    config.vintages()  # comprueba vintage_set
    return config


def _target(root: dict[str, Any]) -> TargetConfig:
    """Valida los bloques del target. Cada mensaje nombra la clave, para localizar el error sin abrir el código."""
    snapshots = _section(
        root["snapshots"],
        "snapshots",
        {
            "snapshot_frequency",
            "horizon_months",
            "representative_from",
            "sensitivity_from",
        },
    )
    default = _section(
        root["default"],
        "default",
        {
            "dpd_threshold",
            "default_zbc",
            "ambiguous_exit_zbc",
            "max_unknown_months",
            "prior_default_policy",
            "exempt_assistance_plans",
            "exempt_disaster",
        },
    )
    population = _section(root["population"], "population", {"exclude_harp"})
    variants = _section(root["variants"], "variants", set(VARIANTS))

    frequency = _choice(
        snapshots["snapshot_frequency"], "snapshot_frequency", SNAPSHOT_FREQUENCIES
    )
    horizon = _integer(snapshots["horizon_months"], "horizon_months")
    if horizon != HORIZON_MONTHS:
        raise ConfigError(
            f"horizon_months debe ser {HORIZON_MONTHS}: el target se llama default_{HORIZON_MONTHS}m y "
            "con otro horizonte guardaría algo distinto de lo que dice su nombre"
        )
    start = snapshots["representative_from"]
    representative_from = (
        None if start is None else _first_day(start, "representative_from")
    )
    later = snapshots["sensitivity_from"]
    sensitivity_from = None if later is None else _first_day(later, "sensitivity_from")
    # La sensibilidad prueba un inicio POSTERIOR: uno anterior o igual no comprobaría nada.
    if sensitivity_from is not None and (
        representative_from is None or sensitivity_from <= representative_from
    ):
        raise ConfigError(
            "sensitivity_from debe ser posterior a representative_from (y este debe estar fijado): "
            "la sensibilidad prueba un inicio más tardío"
        )

    policy = _choice(
        default["prior_default_policy"], "prior_default_policy", PRIOR_DEFAULT_POLICIES
    )
    dpd = _integer(default["dpd_threshold"], "dpd_threshold")
    if dpd < 1:
        raise ConfigError("dpd_threshold debe ser al menos 1 mes de mora")
    unknown = _integer(default["max_unknown_months"], "max_unknown_months")
    if not 0 <= unknown < horizon:
        raise ConfigError(f"max_unknown_months debe estar entre 0 y {horizon - 1}")

    default_zbc = _codes(default["default_zbc"], "default_zbc", allow_empty=False)
    ambiguous_zbc = _codes(
        default["ambiguous_exit_zbc"], "ambiguous_exit_zbc", allow_empty=True
    )
    if shared := set(default_zbc) & set(ambiguous_zbc):
        raise ConfigError(
            f"ambiguous_exit_zbc: {sorted(shared)} también está en default_zbc; una baja no puede ser ambas cosas"
        )

    plans = default["exempt_assistance_plans"]
    if not isinstance(plans, list) or not set(plans) <= set(ASSISTANCE_PLANS):
        raise ConfigError(
            f"exempt_assistance_plans debe ser una lista con valores de {list(ASSISTANCE_PLANS)}"
        )

    exempt_forbearance = {}
    for variant in VARIANTS:
        options = _section(
            variants[variant], f"variants.{variant}", {"exempt_forbearance"}
        )
        exempt_forbearance[variant] = _boolean(
            options["exempt_forbearance"], f"variants.{variant}.exempt_forbearance"
        )

    return TargetConfig(
        snapshot_frequency=frequency,
        horizon_months=horizon,
        representative_from=representative_from,
        sensitivity_from=sensitivity_from,
        dpd_threshold=dpd,
        default_zbc=default_zbc,
        ambiguous_exit_zbc=ambiguous_zbc,
        max_unknown_months=unknown,
        prior_default_policy=policy,
        exempt_assistance_plans=tuple(dict.fromkeys(plans)),
        exempt_disaster=_boolean(default["exempt_disaster"], "exempt_disaster"),
        exclude_harp=_boolean(population["exclude_harp"], "exclude_harp"),
        exempt_forbearance=exempt_forbearance,
    )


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


def _first_day(value: Any, name: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ConfigError(f"{name} debe ser 'YYYY-MM', no {value!r}")
    return date(int(value[:4]), int(value[5:]), 1)


def _integer(value: Any, name: str) -> int:
    # bool es subclase de int en Python: sin esta comprobación, `true` valdría 1.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} debe ser un número entero, no {value!r}")
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} debe ser true o false, no {value!r}")
    return value


def _choice(value: Any, name: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ConfigError(f"{name} solo admite {list(allowed)}, no {value!r}")
    return value


def _codes(value: Any, name: str, *, allow_empty: bool) -> tuple[str, ...]:
    """Lista de Zero Balance Codes como texto de dos dígitos, dentro del dominio de Q7 y sin el prepago."""
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ConfigError(
            f"{name} debe ser una lista{'' if allow_empty else ' no vacía'} de códigos"
        )
    if not all(isinstance(code, str) for code in value):
        raise ConfigError(
            f"{name}: los códigos van entre comillas ('02'); sin ellas, YAML los lee como números"
        )
    if outside := sorted(
        set(value) - set(ZERO_BALANCE_CODES) | ({PREPAYMENT_ZBC} & set(value))
    ):
        raise ConfigError(
            f"{name}: códigos no admitidos {outside}; el {PREPAYMENT_ZBC} es un prepago"
        )
    return tuple(dict.fromkeys(value))
