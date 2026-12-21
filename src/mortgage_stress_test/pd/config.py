"""Lectura y validación de los parámetros de la Fase 2 (docs/SPEC_fase2.md §10).

Mismo patrón que `data/config.py`: todo se valida al arrancar y se rechazan las claves desconocidas, que suelen ser
erratas. De momento solo existen los bloques que lee el código ya escrito (`inputs`, `external` y `features`); los
demás se añaden junto con el código que los use.
"""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from mortgage_stress_test.data.config import (
    Config,
    ConfigError,
    _choice,
    _first_day,
    _integer,
    _section,
    load_config,
)

# El modelo se entrena con la variante principal; strict solo se puntúa (decisión 51).
TRAINING_VARIANTS = ("main",)
FRED_TERMS = ("term_30", "term_15")


@dataclass(frozen=True, slots=True)
class ExternalConfig:
    """Bloque `external`: de dónde se descargan las series (§2.1). Nunca contiene la clave de FRED."""

    hpi_zip3_url: str
    hpi_state_url: str
    fred_base_url: str
    fred_series: dict[str, str]  # term_30 / term_15 -> id de la serie de FRED
    fred_api_key_env: str  # NOMBRE de la variable de entorno, no la clave
    short_term_max_months: int
    timeout_seconds: int


@dataclass(frozen=True, slots=True)
class EltvCheckConfig:
    """Contraste del LTV indexado con el ELTV de Freddie Mac (decisión 37)."""

    start: date
    min_spearman: float
    max_median_diff: float
    large_diff: float  # umbral del "% de filas con |diferencia| > large_diff"


@dataclass(frozen=True, slots=True)
class FeaturesConfig:
    origination_lag_months: int
    hpi_publication_lag_quarters: int
    judicial_states: tuple[str, ...]
    # Jurisdicciones que clasifica la fuente. Fuera de ellas judicial_state es NULL (desconocido), no false.
    classified_states: tuple[str, ...]
    judicial_states_source: str | None  # None: lista sin contrastar, pd.features avisa
    eltv_check: EltvCheckConfig


def _state_list(value: Any, name: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not all(isinstance(s, str) and re.fullmatch(r"[A-Z]{2}", s) for s in value)
        or len(set(value)) != len(value)
    ):
        raise ConfigError(
            f"{name} debe ser una lista sin repetidos de códigos de estado de 2 letras en mayúsculas (OH, NY...)"
        )
    return tuple(value)


@dataclass(frozen=True, slots=True)
class Phase2Config:
    phase1_config: Path
    phase1: Config
    variant_for_training: str
    external: ExternalConfig
    features: FeaturesConfig


def load_phase2_config(path: Path) -> Phase2Config:
    """Lee el YAML y devuelve la configuración validada."""
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"No existe el fichero de configuración {path}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} no es un YAML válido: {error}") from error

    root = _section(content, "raíz", {"inputs", "external", "features"})
    inputs = _section(
        root["inputs"], "inputs", {"phase1_config", "variant_for_training"}
    )
    phase1_path = _phase1_path(inputs["phase1_config"], path)
    return Phase2Config(
        phase1_config=phase1_path,
        phase1=load_config(phase1_path),
        variant_for_training=_choice(
            inputs["variant_for_training"],
            "inputs.variant_for_training",
            TRAINING_VARIANTS,
        ),
        external=_external(root["external"]),
        features=_features(root["features"]),
    )


def _phase1_path(value: Any, config_path: Path) -> Path:
    """Ruta a phase1.yaml: tal cual, o relativa a la raíz del proyecto (la carpeta que contiene configs/)."""
    if not isinstance(value, str) or not value:
        raise ConfigError("inputs.phase1_config debe ser una ruta")
    candidate = Path(value)
    if not candidate.is_absolute() and not candidate.exists():
        candidate = config_path.resolve().parent.parent / value
    if not candidate.exists():
        raise ConfigError(f"inputs.phase1_config: no existe {value}")
    return candidate


def _external(value: Any) -> ExternalConfig:
    block = _section(
        value,
        "external",
        {
            "hpi_zip3_url",
            "hpi_state_url",
            "fred_base_url",
            "fred_series",
            "fred_api_key_env",
            "short_term_max_months",
            "timeout_seconds",
        },
    )
    series = _section(block["fred_series"], "external.fred_series", set(FRED_TERMS))
    for term, series_id in series.items():
        if not isinstance(series_id, str) or not re.fullmatch(r"[A-Z0-9]+", series_id):
            raise ConfigError(
                f"external.fred_series.{term}: {series_id!r} no es un id de FRED"
            )
    env_name = block["fred_api_key_env"]
    if not isinstance(env_name, str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", env_name):
        raise ConfigError(
            "external.fred_api_key_env debe ser el NOMBRE de una variable de entorno (p. ej. FRED_API_KEY), "
            "no la clave"
        )
    term = _integer(block["short_term_max_months"], "external.short_term_max_months")
    timeout = _integer(block["timeout_seconds"], "external.timeout_seconds")
    if term <= 0 or timeout <= 0:
        raise ConfigError(
            "external.short_term_max_months y timeout_seconds deben ser positivos"
        )
    return ExternalConfig(
        hpi_zip3_url=_url(block["hpi_zip3_url"], "external.hpi_zip3_url"),
        hpi_state_url=_url(block["hpi_state_url"], "external.hpi_state_url"),
        fred_base_url=_url(block["fred_base_url"], "external.fred_base_url"),
        fred_series=dict(series),
        fred_api_key_env=env_name,
        short_term_max_months=term,
        timeout_seconds=timeout,
    )


def _url(value: Any, name: str) -> str:
    """URL https sin parámetros. Una URL con `?` podría llevar la clave de FRED al repositorio."""
    if not isinstance(value, str) or not value.startswith("https://"):
        raise ConfigError(f"{name} debe ser una URL https")
    if "?" in value or "api_key" in value.lower():
        # No se repite el valor: si llevaba la clave, el mensaje la mostraría.
        raise ConfigError(
            f"{name} no puede llevar parámetros: la clave de FRED se lee de la variable de entorno"
        )
    return value


def _features(value: Any) -> FeaturesConfig:
    block = _section(
        value,
        "features",
        {
            "origination_lag_months",
            "hpi_publication_lag_quarters",
            "judicial_states",
            "classified_states",
            "judicial_states_source",
            "eltv_check",
        },
    )
    lags = {}
    for key in ("origination_lag_months", "hpi_publication_lag_quarters"):
        lags[key] = _integer(block[key], f"features.{key}")
        if lags[key] < 0:
            raise ConfigError(f"features.{key} no puede ser negativo")

    states = _state_list(block["judicial_states"], "features.judicial_states")
    classified = _state_list(block["classified_states"], "features.classified_states")
    # Un estado judicial que la fuente no clasifica sería una contradicción: o falta en la lista de la fuente o la
    # clasificación viene de otra fuente que hay que citar.
    if outside := sorted(set(states) - set(classified)):
        raise ConfigError(
            f"features.judicial_states: {outside} no están en features.classified_states (las jurisdicciones "
            "que clasifica la fuente). Añádelos allí solo si la fuente citada los clasifica."
        )
    source = block["judicial_states_source"]
    if source is not None and (not isinstance(source, str) or not source.strip()):
        raise ConfigError(
            "features.judicial_states_source debe ser un texto con la fuente o null"
        )

    check = _section(
        block["eltv_check"],
        "features.eltv_check",
        {"from", "min_spearman", "max_median_diff", "large_diff"},
    )
    numbers = {}
    for key in ("min_spearman", "max_median_diff", "large_diff"):
        number = check[key]
        if (
            isinstance(number, bool)
            or not isinstance(number, int | float)
            or number < 0
        ):
            raise ConfigError(
                f"features.eltv_check.{key} debe ser un número no negativo"
            )
        numbers[key] = float(number)
    if numbers["min_spearman"] > 1:
        raise ConfigError("features.eltv_check.min_spearman debe estar entre 0 y 1")

    return FeaturesConfig(
        origination_lag_months=lags["origination_lag_months"],
        hpi_publication_lag_quarters=lags["hpi_publication_lag_quarters"],
        judicial_states=states,
        classified_states=classified,
        judicial_states_source=None if source is None else " ".join(source.split()),
        eltv_check=EltvCheckConfig(
            start=_first_day(check["from"], "features.eltv_check.from"), **numbers
        ),
    )
