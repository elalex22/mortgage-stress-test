"""Lectura y validación de los parámetros de la Fase 2 (docs/SPEC_fase2.md §10).

Mismo patrón que `data/config.py`: todo se valida al arrancar y se rechazan las claves desconocidas, que suelen ser
erratas.
"""

import itertools
import re
from dataclasses import dataclass, field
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

SAMPLING_MODES = ("full", "dev")
# Roles de los buckets en el desarrollo (§3.1). El resto de buckets solo se usa en el OOT y al puntuar.
SAMPLE_ROLES = ("train", "calibration", "test")
# Formas de la tasa de default que admite `binning.trends` (nombres de `monotonic_trend` de optbinning).
TRENDS = ("ascending", "descending", "peak")
# Cada segmento tiene su scorecard y sus retadores (decisiones 32 y 68).
SEGMENTS = ("current", "delinquent")
# La única excepción a la monotonía (decisión 45): añadir otra exige cambiar esta constante, la spec y la decisión.
PEAK_VARIABLES = ("loan_age_months",)
# Con menos réplicas, los percentiles 2,5 y 97,5 del bootstrap se apoyarían en una o dos.
MIN_BOOTSTRAP_REPLICATES = 100
# Separación mínima entre el último snapshot de desarrollo y el primero del OOT: el horizonte del target (§3.2).
MIN_OOT_GAP_MONTHS = 12

# Columnas que NUNCA pueden ser predictores (§4.1; decisiones 39 y 45), con el motivo. El código falla si alguna
# aparece como candidata. Las tres últimas no son fechas, pero encubren el calendario: su nivel depende sobre todo
# del año de concesión.
FORBIDDEN_PREDICTORS = {
    "loan_id": "identificador",
    "snapshot_date": "calendario",
    "vintage": "calendario",
    "first_payment_date": "calendario",
    "default_12m": "resultado",
    "prepaid_12m": "resultado",
    "hash_bucket": "muestreo",
    "period": "muestreo",
    "split": "muestreo",
    "segment": "segmentación: cada segmento tiene su scorecard",
    "orig_interest_rate": "calendario encubierto: sigue el nivel de tipos del año de concesión (lo sustituye sato)",
    "current_interest_rate": "calendario encubierto: sigue el nivel de tipos del año de concesión",
    "orig_upb": "calendario encubierto: el importe nominal crece con los precios de la vivienda",
    "channel": "calendario encubierto: la categoría T solo existe hasta la cosecha 2008 (se usa channel_group)",
}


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
class SamplingConfig:
    """Bloque `sampling` (§3.1). Rangos de buckets `[desde, hasta)` por modo y rol."""

    mode: str
    n_buckets: int
    ranges: dict[str, dict[str, tuple[int, int]]]  # modo -> rol -> (desde, hasta)

    @property
    def roles(self) -> dict[str, tuple[int, int]]:
        """Rangos del modo activo."""
        return self.ranges[self.mode]


@dataclass(frozen=True, slots=True)
class Period:
    """Snapshots desde `start` hasta `end`, ambos incluidos (primer día del mes)."""

    start: date
    end: date


@dataclass(frozen=True, slots=True)
class PeriodsConfig:
    """Bloque `periods` (§3.2 y §3.3)."""

    development: Period
    oot_moratorium: Period
    oot_normal: Period
    cv_report_years: tuple[int, ...]
    cv_selection_years: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class BinningConfig:
    """Bloque `binning` (§4.2, §4.3 y §5.1). `trends` va en el orden del YAML."""

    max_n_prebins: int
    max_n_bins: int
    min_bin_size: float
    min_bin_n_event: int
    trends: dict[str, str]  # variable numérica -> forma de la tasa de default
    categorical: tuple[str, ...]
    binary: tuple[str, ...]

    @property
    def candidates(self) -> tuple[str, ...]:
        """Todas las candidatas, en un orden fijo: numéricas, categóricas y binarias."""
        return (*self.trends, *self.categorical, *self.binary)

    def kind(self, variable: str) -> str:
        if variable in self.trends:
            return "numeric"
        if variable in self.categorical:
            return "categorical"
        if variable in self.binary:
            return "binary"
        raise KeyError(variable)


@dataclass(frozen=True, slots=True)
class SelectionConfig:
    """Bloque `selection`: filtros previos (§4.4) y forward (§4.5)."""

    min_iv: float
    max_psi: float
    max_abs_corr: float
    max_vif: float
    forced_variables: tuple[str, ...]
    min_gini_gain_pp: float  # parada del forward, en puntos de Gini
    max_variables: int  # contando las obligatorias
    # Exentas de F2, con el motivo (decisión 59): su PSI es de composición de la cartera, no de definición.
    psi_exempt: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PointsConfig:
    """Bloque `scorecard_points` (§5.1): `base_points` puntos a odds `base_odds`:1 (buenos:malos), y `pdo` puntos más
    cada vez que los odds se doblan."""

    base_points: float
    base_odds: float
    pdo: float


@dataclass(frozen=True, slots=True)
class Band:
    """Semáforo de una medida: verde hasta `green`, ámbar hasta `amber` (los dos incluidos) y rojo por encima."""

    green: float
    amber: float


@dataclass(frozen=True, slots=True)
class ValidationConfig:
    """Bloque `validation` (§7.2 y §7.3). `min_gini_current` es la condición A3 y no se baja (decisión 64)."""

    gini_drop_pp: Band
    oe_abs_dev: Band
    psi: Band
    min_gini_current: float
    min_defaults_per_grade: int
    challenger_gap_pp: float
    bootstrap_replicates: int
    bootstrap_seed: int


@dataclass(frozen=True, slots=True)
class GridConfig:
    """Rejilla de un segmento, de menor a mayor."""

    num_leaves: tuple[int, ...]
    min_data_in_leaf: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ShapConfig:
    """Filas de la submuestra del train para la importancia y, dentro de ella, para las interacciones."""

    rows: int
    interaction_rows: int
    top_pairs: int


@dataclass(frozen=True, slots=True)
class ChallengerConfig:
    """Bloque `challenger` (§5.2). `trees` son los números de árboles que se evalúan: se ajusta el mayor una vez."""

    seed: int
    num_threads: int
    learning_rate: float
    trees: tuple[int, ...]
    grid: dict[str, GridConfig]  # segmento -> rejilla
    history_variables: tuple[str, ...]  # LGBM-C = LGBM-B menos estas (decisión 71)
    shap: ShapConfig


@dataclass(frozen=True, slots=True)
class Phase2Config:
    phase1_config: Path
    phase1: Config
    variant_for_training: str
    external: ExternalConfig
    features: FeaturesConfig
    sampling: SamplingConfig
    periods: PeriodsConfig
    binning: BinningConfig
    selection: SelectionConfig
    scorecard_points: PointsConfig
    master_scale: tuple[float, ...]  # límite superior de PD de cada grado (§6.2)
    challenger: ChallengerConfig
    validation: ValidationConfig


def load_phase2_config(path: Path) -> Phase2Config:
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
            "features",
            "sampling",
            "periods",
            "binning",
            "selection",
            "scorecard_points",
            "master_scale_upper_pd",
            "challenger",
            "validation",
        },
    )
    inputs = _section(
        root["inputs"], "inputs", {"phase1_config", "variant_for_training"}
    )
    phase1_path = _phase1_path(inputs["phase1_config"], path)
    phase1 = load_config(phase1_path)
    binning = _binning(root["binning"])
    return Phase2Config(
        phase1_config=phase1_path,
        phase1=phase1,
        variant_for_training=_choice(
            inputs["variant_for_training"],
            "inputs.variant_for_training",
            TRAINING_VARIANTS,
        ),
        external=_external(root["external"]),
        features=_features(root["features"]),
        sampling=_sampling(root["sampling"]),
        periods=_periods(root["periods"], phase1.target.representative_from),
        binning=binning,
        selection=_selection(root["selection"], binning),
        scorecard_points=_scorecard_points(root["scorecard_points"]),
        master_scale=_master_scale(root["master_scale_upper_pd"]),
        challenger=_challenger(root["challenger"], binning),
        validation=_validation(root["validation"]),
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


# --- Muestreo, periodos, binning y selección (§3, §4) -------------------------------------------------------------


def _number(
    value: Any, name: str, low: float, high: float, *, open_low: bool = False
) -> float:
    """Número dentro de `[low, high]` (o `(low, high]` con `open_low`). `bool` no cuenta como número."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigError(f"{name} debe ser un número, no {value!r}")
    if value > high or value < low or (open_low and value == low):
        interval = f"{'(' if open_low else '['}{low:g}, {high:g}]"
        raise ConfigError(f"{name} debe estar en {interval}, no {value!r}")
    return float(value)


def _names(value: Any, name: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not all(isinstance(v, str) and v for v in value)
        or len(set(value)) != len(value)
    ):
        raise ConfigError(
            f"{name} debe ser una lista de nombres de columna sin repetidos"
        )
    return tuple(value)


def _sampling(value: Any) -> SamplingConfig:
    block = _section(value, "sampling", {"mode", *SAMPLING_MODES, "n_buckets"})
    mode = _choice(block["mode"], "sampling.mode", SAMPLING_MODES)
    n_buckets = _integer(block["n_buckets"], "sampling.n_buckets")
    if n_buckets < 2:
        raise ConfigError("sampling.n_buckets debe ser al menos 2")
    ranges: dict[str, dict[str, tuple[int, int]]] = {}
    for name in SAMPLING_MODES:
        roles = _section(block[name], f"sampling.{name}", set(SAMPLE_ROLES))
        parsed = {}
        for role in SAMPLE_ROLES:
            pair = roles[role]
            key = f"sampling.{name}.{role}"
            if not isinstance(pair, list) or len(pair) != 2:
                raise ConfigError(f"{key} debe ser [desde, hasta)")
            low, high = (_integer(v, key) for v in pair)
            if not 0 <= low < high <= n_buckets:
                raise ConfigError(
                    f"{key}: [{low}, {high}) debe cumplir 0 <= desde < hasta <= {n_buckets}"
                )
            parsed[role] = (low, high)
        # Un préstamo no puede estar a la vez en dos roles: el test in-time dejaría de ser fuera de muestra.
        ordered = sorted(parsed.items(), key=lambda item: item[1])
        for (role_a, (_, end_a)), (role_b, (start_b, _)) in itertools.pairwise(ordered):
            if start_b < end_a:
                raise ConfigError(
                    f"sampling.{name}: los buckets de {role_a} y {role_b} se solapan"
                )
        ranges[name] = parsed
    return SamplingConfig(mode=mode, n_buckets=n_buckets, ranges=ranges)


def _period(value: Any, name: str) -> Period:
    block = _section(value, name, {"from", "to"})
    start, end = (_first_day(block[k], f"{name}.{k}") for k in ("from", "to"))
    if start > end:
        raise ConfigError(f"{name}: 'from' es posterior a 'to'")
    return Period(start, end)


def _months_between(earlier: date, later: date) -> int:
    return (later.year - earlier.year) * 12 + later.month - earlier.month


def _periods(value: Any, representative_from: date | None) -> PeriodsConfig:
    block = _section(
        value,
        "periods",
        {
            "development",
            "oot_moratorium",
            "oot_normal",
            "cv_report_years",
            "cv_selection_years",
        },
    )
    dev = _period(block["development"], "periods.development")
    moratorium = _period(block["oot_moratorium"], "periods.oot_moratorium")
    normal = _period(block["oot_normal"], "periods.oot_normal")
    if representative_from is not None and dev.start < representative_from:
        raise ConfigError(
            f"periods.development empieza ({dev.start:%Y-%m}) antes de representative_from "
            f"({representative_from:%Y-%m}) de la Fase 1: esos snapshots no son representativos"
        )
    # Ninguna etiqueta de entrenamiento (que mira hasta t + 12) puede ver meses del OOT.
    if _months_between(dev.end, moratorium.start) < MIN_OOT_GAP_MONTHS:
        raise ConfigError(
            f"periods: el OOT debe empezar al menos {MIN_OOT_GAP_MONTHS} meses después del fin del desarrollo "
            f"({dev.end:%Y-%m}); empieza en {moratorium.start:%Y-%m}"
        )
    if normal.start <= moratorium.end:
        raise ConfigError("periods: oot_normal debe empezar después de oot_moratorium")

    report = _section(
        block["cv_report_years"], "periods.cv_report_years", {"from", "to"}
    )
    first, last = (
        _integer(report[k], f"periods.cv_report_years.{k}") for k in ("from", "to")
    )
    if first > last:
        raise ConfigError("periods.cv_report_years: 'from' es posterior a 'to'")
    report_years = tuple(range(first, last + 1))
    selection = block["cv_selection_years"]
    if not isinstance(selection, list) or not selection:
        raise ConfigError(
            "periods.cv_selection_years debe ser una lista de años no vacía"
        )
    selection_years = tuple(
        sorted({_integer(y, "periods.cv_selection_years") for y in selection})
    )
    if outside := sorted(set(selection_years) - set(report_years)):
        raise ConfigError(
            f"periods.cv_selection_years: {outside} no están en cv_report_years"
        )
    for year in report_years:
        # Fold Y: train desde el inicio del desarrollo hasta (Y-1)-03; test, los snapshots de Y (§3.3).
        if date(year - 1, 3, 1) < dev.start or date(year, 12, 1) > dev.end:
            raise ConfigError(
                f"periods.cv_report_years: el fold {year} necesita train desde {dev.start:%Y-%m} hasta "
                f"{year - 1}-03 y test en {year} dentro del desarrollo"
            )
    return PeriodsConfig(dev, moratorium, normal, report_years, selection_years)


def _binning(value: Any) -> BinningConfig:
    block = _section(
        value,
        "binning",
        {
            "max_n_prebins",
            "max_n_bins",
            "min_bin_size",
            "min_bin_n_event",
            "trends",
            "categorical",
            "binary",
        },
    )
    max_n_prebins = _integer(block["max_n_prebins"], "binning.max_n_prebins")
    max_n_bins = _integer(block["max_n_bins"], "binning.max_n_bins")
    if not 2 <= max_n_bins <= max_n_prebins:
        raise ConfigError("binning: debe cumplirse 2 <= max_n_bins <= max_n_prebins")
    min_bin_n_event = _integer(block["min_bin_n_event"], "binning.min_bin_n_event")
    if min_bin_n_event < 1:
        raise ConfigError("binning.min_bin_n_event debe ser al menos 1")

    trends = block["trends"]
    if not isinstance(trends, dict) or not trends:
        raise ConfigError(
            "binning.trends debe asociar cada variable numérica con su forma"
        )
    for variable, trend in trends.items():
        _choice(trend, f"binning.trends.{variable}", TRENDS)
        if trend == "peak" and variable not in PEAK_VARIABLES:
            raise ConfigError(
                f"binning.trends.{variable}: 'peak' solo se admite en {list(PEAK_VARIABLES)}; la monotonía es "
                "obligatoria y cualquier otra excepción exige cambiar la spec y la decisión 45"
            )
    categorical = _names(block["categorical"], "binning.categorical")
    binary = _names(block["binary"], "binning.binary")
    lists = {
        "binning.trends": tuple(trends),
        "binning.categorical": categorical,
        "binning.binary": binary,
    }
    seen: dict[str, str] = {}
    for key, names in lists.items():
        for name in names:
            if name in FORBIDDEN_PREDICTORS:
                raise ConfigError(
                    f"{key}: {name} no puede ser predictor ({FORBIDDEN_PREDICTORS[name]}; SPEC_fase2 §4.1)"
                )
            if name in seen:
                raise ConfigError(f"{key}: {name} ya está en {seen[name]}")
            seen[name] = key
    return BinningConfig(
        max_n_prebins=max_n_prebins,
        max_n_bins=max_n_bins,
        min_bin_size=_number(
            block["min_bin_size"], "binning.min_bin_size", 0, 0.5, open_low=True
        ),
        min_bin_n_event=min_bin_n_event,
        trends=dict(trends),
        categorical=categorical,
        binary=binary,
    )


def _selection(value: Any, binning: BinningConfig) -> SelectionConfig:
    block = _section(
        value,
        "selection",
        {
            "min_iv",
            "max_psi",
            "max_abs_corr",
            "max_vif",
            "forced_variables",
            "psi_exempt",
            "min_gini_gain_pp",
            "max_variables",
        },
    )
    forced = _names(block["forced_variables"], "selection.forced_variables")
    if missing := [v for v in forced if v not in binning.candidates]:
        raise ConfigError(
            f"selection.forced_variables: {missing} no están entre las candidatas de binning"
        )
    max_variables = _integer(block["max_variables"], "selection.max_variables")
    if max_variables < max(1, len(forced)):
        raise ConfigError(
            f"selection.max_variables debe ser al menos {max(1, len(forced))}: cuenta también las obligatorias"
        )
    exempt = block["psi_exempt"]
    if not isinstance(exempt, dict):
        raise ConfigError(
            "selection.psi_exempt debe asociar cada variable con el motivo de la exención"
        )
    for variable, reason in exempt.items():
        if variable not in binning.candidates:
            raise ConfigError(
                f"selection.psi_exempt: {variable} no está entre las candidatas de binning"
            )
        if not isinstance(reason, str) or not reason.strip():
            raise ConfigError(
                f"selection.psi_exempt.{variable}: hace falta el motivo (por qué su PSI no es un cambio de definición)"
            )
    return SelectionConfig(
        min_iv=_number(block["min_iv"], "selection.min_iv", 0, 10),
        max_psi=_number(block["max_psi"], "selection.max_psi", 0, 10, open_low=True),
        max_abs_corr=_number(
            block["max_abs_corr"], "selection.max_abs_corr", 0, 1, open_low=True
        ),
        max_vif=_number(block["max_vif"], "selection.max_vif", 1, 1000, open_low=True),
        forced_variables=forced,
        min_gini_gain_pp=_number(
            block["min_gini_gain_pp"], "selection.min_gini_gain_pp", 0, 100
        ),
        max_variables=max_variables,
        psi_exempt={str(k): str(v).strip() for k, v in exempt.items()},
    )


def _scorecard_points(value: Any) -> PointsConfig:
    keys = ("base_points", "base_odds", "pdo")
    block = _section(value, "scorecard_points", set(keys))
    return PointsConfig(
        **{
            k: _number(block[k], f"scorecard_points.{k}", 0, 1e6, open_low=True)
            for k in keys
        }
    )


def _master_scale(value: Any) -> tuple[float, ...]:
    """Límites superiores de PD de los grados: crecientes, mayores que 0 y el último, 1 (cubren cualquier PD)."""
    name = "master_scale_upper_pd"
    if not isinstance(value, list) or not value:
        raise ConfigError(f"{name} debe ser una lista de límites de PD no vacía")
    limits = tuple(_number(v, name, 0, 1, open_low=True) for v in value)
    if any(b <= a for a, b in itertools.pairwise(limits)) or limits[-1] != 1:
        raise ConfigError(f"{name} debe ser estrictamente creciente y terminar en 1")
    return limits


def _grid_values(value: Any, name: str, low: int = 1) -> tuple[int, ...]:
    """Enteros crecientes, al menos dos: si se elige un borde, hay que poder decir cuánto gana al valor contiguo."""
    if not isinstance(value, list) or len(value) < 2:
        raise ConfigError(f"{name} debe ser una lista de al menos dos enteros")
    numbers = tuple(_integer(v, name) for v in value)
    if numbers[0] < low or any(a >= b for a, b in itertools.pairwise(numbers)):
        raise ConfigError(f"{name} debe ser creciente y empezar en {low} o más")
    return numbers


def _challenger(value: Any, binning: BinningConfig) -> ChallengerConfig:
    name = "challenger"
    block = _section(
        value,
        name,
        {
            "seed",
            "num_threads",
            "learning_rate",
            "trees",
            "grid",
            "history_variables",
            "shap",
        },
    )
    seed = _integer(block["seed"], f"{name}.seed")
    if seed < 0:
        raise ConfigError(f"{name}.seed no puede ser negativa")
    threads = _integer(block["num_threads"], f"{name}.num_threads")
    if threads < 1:
        raise ConfigError(f"{name}.num_threads debe ser al menos 1")
    grids = _section(block["grid"], f"{name}.grid", set(SEGMENTS))
    grid = {}
    for segment in SEGMENTS:
        where = f"{name}.grid.{segment}"
        own = _section(grids[segment], where, {"num_leaves", "min_data_in_leaf"})
        grid[segment] = GridConfig(
            num_leaves=_grid_values(own["num_leaves"], f"{where}.num_leaves", low=2),
            min_data_in_leaf=_grid_values(
                own["min_data_in_leaf"], f"{where}.min_data_in_leaf"
            ),
        )
    history = _names(block["history_variables"], f"{name}.history_variables")
    if not history or (unknown := [v for v in history if v not in binning.candidates]):
        raise ConfigError(
            f"{name}.history_variables debe tener al menos una variable, y todas candidatas de binning"
            + (f": {', '.join(unknown)}" if history else "")
        )
    shap = _section(
        block["shap"], f"{name}.shap", {"rows", "interaction_rows", "top_pairs"}
    )
    sizes = {k: _integer(shap[k], f"{name}.shap.{k}") for k in shap}
    if min(sizes.values()) < 1 or sizes["interaction_rows"] > sizes["rows"]:
        raise ConfigError(
            f"{name}.shap: todos los valores deben ser positivos e interaction_rows no puede superar rows"
        )
    return ChallengerConfig(
        seed=seed,
        num_threads=threads,
        learning_rate=_number(
            block["learning_rate"], f"{name}.learning_rate", 0, 1, open_low=True
        ),
        trees=_grid_values(block["trees"], f"{name}.trees"),
        grid=grid,
        history_variables=history,
        shap=ShapConfig(**sizes),
    )


def _band(value: Any, name: str) -> Band:
    block = _section(value, name, {"green", "amber"})
    green, amber = (
        _number(block[k], f"{name}.{k}", 0, 100) for k in ("green", "amber")
    )
    if green > amber:
        raise ConfigError(f"{name}: 'green' no puede ser mayor que 'amber'")
    return Band(green, amber)


def _validation(value: Any) -> ValidationConfig:
    block = _section(
        value,
        "validation",
        {
            "gini_drop_pp",
            "oe_abs_dev",
            "psi",
            "min_gini_current",
            "min_defaults_per_grade",
            "challenger_gap_pp",
            "bootstrap",
        },
    )
    min_defaults = _integer(
        block["min_defaults_per_grade"], "validation.min_defaults_per_grade"
    )
    if min_defaults < 1:
        raise ConfigError("validation.min_defaults_per_grade debe ser al menos 1")
    bootstrap = _section(
        block["bootstrap"], "validation.bootstrap", {"replicates", "seed"}
    )
    replicates, seed = (
        _integer(bootstrap[k], f"validation.bootstrap.{k}")
        for k in ("replicates", "seed")
    )
    if replicates < MIN_BOOTSTRAP_REPLICATES:
        raise ConfigError(
            f"validation.bootstrap.replicates debe ser al menos {MIN_BOOTSTRAP_REPLICATES}"
        )
    if seed < 0:
        raise ConfigError("validation.bootstrap.seed no puede ser negativa")
    return ValidationConfig(
        gini_drop_pp=_band(block["gini_drop_pp"], "validation.gini_drop_pp"),
        oe_abs_dev=_band(block["oe_abs_dev"], "validation.oe_abs_dev"),
        psi=_band(block["psi"], "validation.psi"),
        min_gini_current=_number(
            block["min_gini_current"],
            "validation.min_gini_current",
            0,
            1,
            open_low=True,
        ),
        min_defaults_per_grade=min_defaults,
        challenger_gap_pp=_number(
            block["challenger_gap_pp"], "validation.challenger_gap_pp", 0, 100
        ),
        bootstrap_replicates=replicates,
        bootstrap_seed=seed,
    )
