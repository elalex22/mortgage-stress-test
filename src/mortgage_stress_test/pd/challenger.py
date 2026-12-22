"""Retador LightGBM de la scorecard (docs/SPEC_fase2.md §5.2 y §6.3; decisiones 68, 69, 71 y 72).

**Para qué sirve.** Es un diagnóstico, no un sustituto. Una scorecard suma puntos: cada variable aporta lo suyo sin mirar
a las demás. Un gradient boosting encadena cientos de árboles pequeños y encuentra solo las curvas y las interacciones.
Si con la misma información ordena mucho mejor, a la scorecard le falta forma; si no, le falta información.

Tres variantes, que se diferencian solo en las variables: A (las de la scorecard), B (todas las candidatas) y C (B sin el
historial de mora, solo en `current`).

**Qué filas usa.** La rejilla, los folds de selección del train; los árboles, el train; la isotónica, los buckets de
calibración. Este módulo nunca lee el test in-time ni el OOT: recibe las filas ya elegidas.

**Matriz de entrada.** Variables en bruto. Los nulos van como `NaN`, que LightGBM trata de forma nativa. Las categóricas
se codifican desde 1, porque `shap` calcula `1 << (código − 1)` y con el 0 daría interacciones erróneas. Las binarias son
0/1 según `BINARY_VALUES`; un valor que no está ahí es un error, no un nulo.

**Score.** El log-odds sin calibrar, a 3 decimales. LightGBM da casi un valor distinto por fila, y el bootstrap agrupa las
filas por score (`pd/metrics.py`): sin redondear no cabría en memoria.
"""

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import lightgbm as lgb
import numpy as np
import polars as pl
from sklearn.isotonic import IsotonicRegression

from mortgage_stress_test.pd.binning import TARGET
from mortgage_stress_test.pd.config import (
    FORBIDDEN_PREDICTORS,
    SEGMENTS,
    GridConfig,
    Phase2Config,
)
from mortgage_stress_test.pd.sampling import cv_folds
from mortgage_stress_test.pd.scorecard import Scorecard, columns_needed
from mortgage_stress_test.pd.selection import gini
from mortgage_stress_test.pd.train import InputError

VARIANTS = ("a", "b", "c")
CHALLENGER_DECIMALS = 3  # decimales del log-odds (decisión 72)
MODELS_FILE = "challenger_models.json"
# `shap` guarda las categorías de un corte como suma de potencias de 2 en un float32: 24 bits exactos.
MAX_CATEGORIES = 24
# Binarias: el primer valor es el 0 y el segundo, el 1. Son los textos y el orden de los tramos de la scorecard
# (`pd/binning.py`). Las que no están aquí son booleanas en la tabla.
BOOLEAN_VALUES = ("false", "true")
BINARY_VALUES = {
    "num_borrowers_group": ("1", "2+"),
    "first_time_homebuyer": ("N", "Y"),
    "channel_group": ("retail", "tpo"),
}
CHUNK = 500_000  # filas que se convierten y puntúan a la vez
TIE = 10  # decimales con los que se comparan los Gini medios


class ChallengerError(ValueError):
    """El retador no se puede ajustar o no cumple la spec."""


def model_name(variant: str) -> str:
    """Valor de `model` en metrics.csv."""
    return f"lgbm_{variant}"


def label(variant: str) -> str:
    return f"LGBM-{variant.upper()}"


def segments_of(variant: str) -> tuple[str, ...]:
    """C solo existe en `current`: en `delinquent` la mora ya está en la scorecard (decisión 71)."""
    return ("current",) if variant == "c" else SEGMENTS


def variables_for(
    variant: str, segment: str, cards: Mapping[str, Scorecard], config: Phase2Config
) -> tuple[str, ...]:
    """Variables de una variante. A incluye el indicador con el que la scorecard neutraliza el DTI: en bruto, los dos
    tipos de DTI nulo serían iguales y A tendría menos información que ella."""
    if variant == "a":
        names = tuple(columns_needed(cards, segment))
    else:
        history = config.challenger.history_variables if variant == "c" else ()
        names = tuple(n for n in config.binning.candidates if n not in history)
    if bad := [n for n in names if n in FORBIDDEN_PREDICTORS]:
        raise ChallengerError(
            f"{label(variant)}, {segment}: variables prohibidas: {', '.join(bad)}"
        )
    return names


# --- Matriz ---------------------------------------------------------------------------------------------------------


def _binary_codes(column: pl.Series, values: tuple[str, str]) -> pl.Series:
    """0 y 1 según `values`; el nulo sigue nulo. Falla si aparece otro valor."""
    if column.dtype == pl.Boolean and values == BOOLEAN_VALUES:
        return column.cast(pl.Float32)
    text = column.cast(pl.String)
    if unexpected := sorted(set(text.drop_nulls().unique()) - set(values)):
        shown = ", ".join(repr(v) for v in unexpected[:5])
        raise ChallengerError(
            f"{column.name}: valor no previsto en una binaria: {shown} "
            f"(se esperaba {values[0]!r} o {values[1]!r}; BINARY_VALUES en pd/challenger.py)"
        )
    return text.replace_strict(
        {values[0]: 0.0, values[1]: 1.0}, default=None, return_dtype=pl.Float32
    )


def _numbers(column: pl.Series) -> pl.Series:
    if not column.dtype.is_numeric():
        raise ChallengerError(
            f"{column.name}: se esperaba una numérica y la tabla la trae como {column.dtype}"
        )
    return column.cast(pl.Float32)


def check_columns(
    frame: pl.DataFrame, names: Sequence[str], config: Phase2Config
) -> None:
    """Falla si alguna variable no se puede codificar. Se llama nada más leer: la rejilla tarda más de una hora."""
    for name in names:
        if name in config.binning.binary:
            _binary_codes(frame[name], BINARY_VALUES.get(name, BOOLEAN_VALUES))
        elif name not in config.binning.categorical:
            _numbers(frame[name])


@dataclass(frozen=True, slots=True)
class Encoder:
    """Convierte las filas en la matriz de LightGBM. `categories` son las vistas al ajustar; su código es la posición
    más 1. `binaries` son los dos valores de cada binaria: el del 0 y el del 1."""

    names: tuple[str, ...]
    categories: dict[str, tuple[str, ...]]
    binaries: dict[str, tuple[str, str]]

    @classmethod
    def fit(
        cls, frame: pl.DataFrame, names: Sequence[str], config: Phase2Config
    ) -> "Encoder":
        categories = {}
        for name in names:
            if name in config.binning.categorical:
                seen = frame[name].cast(pl.String).drop_nulls().unique().sort()
                if len(seen) > MAX_CATEGORIES:
                    raise ChallengerError(
                        f"{name}: {len(seen)} categorías; shap solo admite {MAX_CATEGORIES}"
                    )
                categories[name] = tuple(seen)
        binaries = {
            name: BINARY_VALUES.get(name, BOOLEAN_VALUES)
            for name in names
            if name in config.binning.binary
        }
        return cls(tuple(names), categories, binaries)

    @property
    def categorical_positions(self) -> list[int]:
        return [i for i, name in enumerate(self.names) if name in self.categories]

    def matrix(self, frame: pl.DataFrame) -> np.ndarray:
        result = np.empty((frame.height, len(self.names)), dtype=np.float32)
        for i, name in enumerate(self.names):
            column = frame[name]
            if name in self.categories:
                codes = {c: float(k) for k, c in enumerate(self.categories[name], 1)}
                column = column.cast(pl.String).replace_strict(
                    codes, default=None, return_dtype=pl.Float32
                )
            elif name in self.binaries:
                column = _binary_codes(column, self.binaries[name])
            else:
                column = _numbers(column)
            result[:, i] = column.fill_null(float("nan")).to_numpy()
        return result


def _target(frame: pl.DataFrame) -> np.ndarray:
    return frame[TARGET].cast(pl.Int64).to_numpy()


# --- Ajuste ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hyperparameters:
    num_leaves: int
    min_data_in_leaf: int
    trees: int


def parameters(hyper: Hyperparameters, config: Phase2Config) -> dict:
    """Parámetros de LightGBM 4.7. Sin restricciones monótonas ni muestreo (decisión 69); el resto, por defecto."""
    settings = config.challenger
    return {
        "objective": "binary",
        "learning_rate": settings.learning_rate,
        "num_leaves": hyper.num_leaves,
        "min_data_in_leaf": hyper.min_data_in_leaf,
        "seed": settings.seed,
        # Mismo modelo en cada ejecución: `deterministic` pide fijar también cómo se construyen los histogramas.
        "deterministic": True,
        "force_row_wise": True,
        "num_threads": settings.num_threads,
        # Permite reutilizar los datos con otro `min_data_in_leaf`.
        "feature_pre_filter": False,
        "verbosity": -1,
    }


def _dataset(
    encoder: Encoder, frame: pl.DataFrame, config: Phase2Config, where: str
) -> lgb.Dataset:
    y = _target(frame)
    if len(y) == 0 or y.min() == y.max():
        raise ChallengerError(f"{where}: el train está vacío o tiene una sola clase")
    first = Hyperparameters(2, 1, 1)  # solo cuentan los parámetros de los datos
    return lgb.Dataset(
        encoder.matrix(frame),
        label=y,
        feature_name=list(encoder.names),
        categorical_feature=encoder.categorical_positions,
        params=parameters(first, config),
    )


def _train(data: lgb.Dataset, hyper: Hyperparameters, config, where: str):
    try:
        return lgb.train(parameters(hyper, config), data, num_boost_round=hyper.trees)
    except lgb.basic.LightGBMError as error:
        raise ChallengerError(f"{where}: LightGBM no pudo ajustar ({error})") from None


def fit_booster(
    encoder: Encoder,
    frame: pl.DataFrame,
    hyper: Hyperparameters,
    config: Phase2Config,
    where: str,
) -> lgb.Booster:
    return _train(_dataset(encoder, frame, config, where), hyper, config, where)


def _rounded(log_odds: np.ndarray) -> np.ndarray:
    return np.round(log_odds, CHALLENGER_DECIMALS) + 0.0  # sin −0,0


def raw_score(
    booster: lgb.Booster, encoder: Encoder, frame: pl.DataFrame
) -> np.ndarray:
    """Log-odds sin calibrar de cada fila, a 3 decimales."""
    parts = [
        booster.predict(encoder.matrix(part), raw_score=True)
        for part in frame.iter_slices(CHUNK)
    ]
    return _rounded(np.concatenate(parts)) if parts else np.empty(0)


def _prefix_scores(booster: lgb.Booster, x: np.ndarray, trees: Sequence[int]):
    """Score con los primeros 50, 100... árboles, sumando en cada paso solo los nuevos."""
    total, done = np.zeros(len(x)), 0
    available = booster.current_iteration()
    for count in trees:
        if (stop := min(count, available)) > done:
            total = total + booster.predict(
                x, raw_score=True, start_iteration=done, num_iteration=stop - done
            )
            done = stop
        yield _rounded(total)


def nulls_as_zero(booster: lgb.Booster, encoder: Encoder) -> tuple[str, ...]:
    """Numéricas usadas por el modelo que LightGBM ajustó sin ningún nulo: si después llega uno, lo trata como un 0.

    Se lee del propio modelo. El tipo de nulo va en los bits 2 y 3 de `decision_type` (0 = la columna no tenía) y el bit 0
    marca los cortes categóricos, donde un nulo va siempre a la rama de "las demás categorías".
    """
    found = set()
    features: list[str] = []
    for line in booster.model_to_string().splitlines():
        if line.startswith("split_feature="):
            features = line.partition("=")[2].split()
        elif line.startswith("decision_type="):
            kinds = line.partition("=")[2].split()
            for feature, kind in zip(features, kinds, strict=True):
                if not int(kind) & 1 and (int(kind) >> 2) & 3 == 0:
                    found.add(int(feature))
    return tuple(name for i, name in enumerate(encoder.names) if i in found)


# --- Rejilla --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GridRow:
    """Una combinación y su Gini en cada fold de selección."""

    hyper: Hyperparameters
    ginis: tuple[float, ...]

    @property
    def mean(self) -> float:
        return float(np.mean(self.ginis))


@dataclass(frozen=True, slots=True)
class Edge:
    """Un hiperparámetro elegido en un borde de su rango. `gain_pp` es lo que gana en Gini medio al valor contiguo, con los
    otros dos fijos. `capacity`: el borde limita la complejidad del modelo (decisión 70)."""

    parameter: str
    value: int
    neighbour: int
    gain_pp: float
    capacity: bool


def edge_text(edge: Edge) -> str:
    kind = "límite de capacidad" if edge.capacity else "borde simple"
    return f"`{edge.parameter}` = {edge.value} ({kind}): gana {edge.gain_pp:.2f} pp de Gini de CV a {edge.neighbour}"


def grid_search(
    frame: pl.DataFrame,
    names: Sequence[str],
    segment: str,
    config: Phase2Config,
    where: str,
    progress: Callable[[str], None] = lambda message: None,
) -> list[GridRow]:
    """Gini de cada combinación en los folds de selección (§3.3). Cada una se ajusta con el máximo de árboles y se puntúa
    con cada prefijo. `progress` recibe un mensaje antes de cada ajuste."""
    settings, grid = config.challenger, config.challenger.grid[segment]
    shapes = [(n, m) for n in grid.num_leaves for m in grid.min_data_in_leaf]
    folds = cv_folds(config, config.periods.cv_selection_years)
    ginis: dict[Hyperparameters, list[float]] = {}
    for k, fold in enumerate(folds, 1):
        train, test = fold.split(frame)
        here = f"{where}, fold {fold.year}"
        encoder = Encoder.fit(train, names, config)
        data = _dataset(encoder, train, config, here)
        y = _target(test)
        if len(y) == 0 or y.min() == y.max():
            raise ChallengerError(f"{here}: el año de test tiene una sola clase")
        x = encoder.matrix(test)
        for j, (leaves, minimum) in enumerate(shapes, 1):
            progress(
                f"{where}, fold {fold.year} ({k}/{len(folds)}), combinacion {j}/{len(shapes)} "
                f"(num_leaves={leaves}, min_data_in_leaf={minimum})"
            )
            hyper = Hyperparameters(leaves, minimum, settings.trees[-1])
            booster = _train(data, hyper, config, here)
            scores = _prefix_scores(booster, x, settings.trees)
            for trees, score in zip(settings.trees, scores, strict=True):
                ginis.setdefault(replace(hyper, trees=trees), []).append(gini(y, score))
    return [GridRow(h, tuple(values)) for h, values in ginis.items()]


def choose(rows: Sequence[GridRow]) -> GridRow:
    """El mayor Gini medio. Los empates, para el modelo más simple: menos hojas, más filas por hoja y menos árboles."""
    return min(
        rows,
        key=lambda r: (
            -round(r.mean, TIE),
            r.hyper.num_leaves,
            -r.hyper.min_data_in_leaf,
            r.hyper.trees,
        ),
    )


def edges(
    rows: Sequence[GridRow], grid: GridConfig, trees: Sequence[int]
) -> tuple[Edge, ...]:
    """Los hiperparámetros elegidos en un borde (decisión 69)."""
    best = choose(rows)
    means = {r.hyper: r.mean for r in rows}
    found = []
    for name, values, simple_first in (
        ("num_leaves", grid.num_leaves, True),
        ("min_data_in_leaf", grid.min_data_in_leaf, False),  # más filas, más simple
        ("trees", tuple(trees), True),
    ):
        value = getattr(best.hyper, name)
        if value not in (values[0], values[-1]):
            continue
        neighbour = values[1] if value == values[0] else values[-2]
        other = means[replace(best.hyper, **{name: neighbour})]
        most_complex = values[-1] if simple_first else values[0]
        found.append(
            Edge(
                parameter=name,
                value=value,
                neighbour=neighbour,
                gain_pp=100 * (best.mean - other),
                capacity=value == most_complex,
            )
        )
    return tuple(found)


# --- Calibración ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class Calibration:
    """Isotónica: puntos (score, PD) entre los que se interpola. Fuera de su rango se usa el extremo."""

    scores: np.ndarray
    pds: np.ndarray

    def pd(self, score: np.ndarray) -> np.ndarray:
        return np.interp(score, self.scores, self.pds)


def calibrate(score: np.ndarray, y: np.ndarray, where: str) -> Calibration:
    """Ajusta la isotónica con las filas de calibración (decisión 34)."""
    if len(y) == 0 or y.min() == y.max():
        raise ChallengerError(
            f"{where}: las filas de calibración están vacías o tienen una sola clase"
        )
    model = IsotonicRegression(out_of_bounds="clip").fit(score, y)
    return Calibration(model.X_thresholds_, model.y_thresholds_)


# --- Modelo ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Explanation:
    """|SHAP| medio por variable y pares con mayor interacción media, de mayor a menor (`pd/explain.py`)."""

    importance: tuple[tuple[str, float], ...]
    pairs: tuple[tuple[str, str, float], ...]


@dataclass(frozen=True, slots=True, eq=False)
class Challenger:
    variant: str
    segment: str
    encoder: Encoder
    booster: lgb.Booster
    hyper: Hyperparameters
    cv_gini: float
    calibration: Calibration
    edges: tuple[Edge, ...]
    nulls_as_zero: tuple[str, ...]
    explanation: Explanation | None = None

    @property
    def name(self) -> str:
        return model_name(self.variant)

    @property
    def names(self) -> tuple[str, ...]:
        return self.encoder.names

    @property
    def at_capacity(self) -> bool:
        """Eligió algún límite de capacidad: un empate con la scorecard se publica con reserva (decisión 70)."""
        return any(e.capacity for e in self.edges)

    def score(self, frame: pl.DataFrame) -> np.ndarray:
        """Log-odds sin calibrar: con él se miden el Gini y el KS."""
        return raw_score(self.booster, self.encoder, frame)

    def pd(self, score: np.ndarray) -> np.ndarray:
        """PD calibrada: con ella se miden el O/E, el Brier, los grados y el PSI."""
        return self.calibration.pd(score)


def fit_challenger(
    variant: str,
    segment: str,
    names: Sequence[str],
    train: pl.DataFrame,
    calibration: pl.DataFrame,
    config: Phase2Config,
    progress: Callable[[str], None] = lambda message: None,
) -> tuple[Challenger, list[GridRow]]:
    """Rejilla, ajuste con todo el train e isotónica con las filas de calibración. `progress` recibe un mensaje antes de
    cada ajuste, también del final."""
    where = f"{label(variant)}, {segment}"
    rows = grid_search(train, names, segment, config, where, progress)
    best = choose(rows)
    settings = config.challenger
    progress(
        f"{where}, ajuste final con todo el train (num_leaves={best.hyper.num_leaves}, "
        f"min_data_in_leaf={best.hyper.min_data_in_leaf}, arboles={best.hyper.trees})"
    )
    encoder = Encoder.fit(train, names, config)
    booster = fit_booster(encoder, train, best.hyper, config, where)
    score = raw_score(booster, encoder, calibration)
    model = Challenger(
        variant=variant,
        segment=segment,
        encoder=encoder,
        booster=booster,
        hyper=best.hyper,
        cv_gini=best.mean,
        calibration=calibrate(score, _target(calibration), where),
        edges=edges(rows, settings.grid[segment], settings.trees),
        nulls_as_zero=nulls_as_zero(booster, encoder),
    )
    return model, rows


# --- Guardar y leer -------------------------------------------------------------------------------------------------


def _file_names(variant: str, segment: str) -> tuple[str, str]:
    base = f"challenger_{variant}_{segment}"
    return f"{base}.txt", f"{base}_isotonic.json"


def model_files(model: Challenger) -> dict[str, str]:
    """Contenido de los dos ficheros de `models/`: los árboles y la isotónica. No se publican: sus hojas y escalones pueden
    describir pocos préstamos."""
    trees, isotonic = _file_names(model.variant, model.segment)
    content = {
        "score": [float(v) for v in model.calibration.scores],
        "pd": [float(v) for v in model.calibration.pds],
    }
    return {
        trees: model.booster.model_to_string(),
        isotonic: json.dumps(content, indent=1) + "\n",
    }


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def settings_dict(config: Phase2Config) -> dict:
    """Lo que determina el modelo. Sin `num_threads`: con `deterministic`, no cambia el resultado."""
    c = config.challenger
    return {
        "seed": c.seed,
        "learning_rate": c.learning_rate,
        "trees": list(c.trees),
        "grid": {
            segment: {
                "num_leaves": list(g.num_leaves),
                "min_data_in_leaf": list(g.min_data_in_leaf),
            }
            for segment, g in c.grid.items()
        },
        "history_variables": list(c.history_variables),
    }


def published_dict(
    models: Sequence[Challenger], config: Phase2Config, libraries: Mapping[str, str]
) -> dict:
    """`challenger_models.json`: todo lo que se puede publicar, y el SHA-256 de lo que no."""
    blocks = []
    for m in models:
        explanation = m.explanation or Explanation((), ())
        blocks.append(
            {
                "variant": m.variant,
                "segment": m.segment,
                "variables": list(m.names),
                "categories": {k: list(v) for k, v in m.encoder.categories.items()},
                "binaries": {k: list(v) for k, v in m.encoder.binaries.items()},
                "num_leaves": m.hyper.num_leaves,
                "min_data_in_leaf": m.hyper.min_data_in_leaf,
                "trees": m.hyper.trees,
                "cv_gini": round(m.cv_gini, 6),
                "edges": [
                    {
                        "parameter": e.parameter,
                        "value": e.value,
                        "neighbour": e.neighbour,
                        "gain_pp": round(e.gain_pp, 4),
                        "capacity": e.capacity,
                    }
                    for e in m.edges
                ],
                "nulls_as_zero": list(m.nulls_as_zero),
                "shap": [[n, round(v, 6)] for n, v in explanation.importance],
                "interactions": [[a, b, round(v, 6)] for a, b, v in explanation.pairs],
                "sha256": {
                    name: _sha256(text.encode("utf-8"))
                    for name, text in model_files(m).items()
                },
            }
        )
    return {
        "mode": config.sampling.mode,
        "libraries": dict(libraries),
        "settings": settings_dict(config),
        "models": blocks,
    }


def load_challengers(
    config: Phase2Config,
    report_dir: Path,
    models_dir: Path,
    cards: Mapping[str, Scorecard],
) -> dict[tuple[str, str], Challenger]:
    """Los retadores de `models/`, después de comprobar que son los publicados, que se ajustaron con la configuración
    actual y que usan las variables que tocan (las de A dependen de la scorecard)."""
    mode = config.sampling.mode
    again = f"Ejecuta antes `uv run python -m mortgage_stress_test.pd.train_challenger --mode {mode}`"  # fmt: skip
    path = report_dir / MODELS_FILE
    if not path.exists():
        raise InputError(f"No existe {path}. {again}")
    try:
        published = json.loads(path.read_text(encoding="utf-8"))
        blocks = {(b["variant"], b["segment"]): b for b in published["models"]}
        same = published["mode"] == mode and published["settings"] == settings_dict(
            config
        )
    except (ValueError, KeyError, TypeError) as error:
        raise InputError(f"{path}: no se puede usar ({error}). {again}") from None
    if not same:
        raise InputError(
            f"{path} se ajustó con otro modo u otra configuración del bloque challenger. {again}"
        )
    models = {}
    for variant in VARIANTS:
        for segment in segments_of(variant):
            if (block := blocks.get((variant, segment))) is None:
                raise InputError(
                    f"{path}: falta {label(variant)} en {segment}. {again}"
                )
            wanted = variables_for(variant, segment, cards, config)
            if tuple(block["variables"]) != wanted:
                raise InputError(
                    f"{path}: {label(variant)} en {segment} no usa las variables que tocan (¿ha cambiado la scorecard?). {again}"
                )
            models[variant, segment] = _read(block, models_dir, again)
    return models


def _read(block: dict, models_dir: Path, again: str) -> Challenger:
    contents = []
    for name in _file_names(block["variant"], block["segment"]):
        path = models_dir / name
        if not path.exists():
            raise InputError(f"No existe {path}. {again}")
        content = path.read_bytes()
        if _sha256(content) != block["sha256"].get(name):
            raise InputError(
                f"{path} no es el modelo publicado: no es el definitivo. {again}"
            )
        contents.append(content.decode("utf-8"))
    isotonic = json.loads(contents[1])
    return Challenger(
        variant=block["variant"],
        segment=block["segment"],
        encoder=Encoder(
            tuple(block["variables"]),
            {k: tuple(v) for k, v in block["categories"].items()},
            {k: tuple(v) for k, v in block["binaries"].items()},
        ),
        booster=lgb.Booster(model_str=contents[0]),
        hyper=Hyperparameters(
            block["num_leaves"], block["min_data_in_leaf"], block["trees"]
        ),
        cv_gini=block["cv_gini"],
        calibration=Calibration(
            np.array(isotonic["score"], dtype=float),
            np.array(isotonic["pd"], dtype=float),
        ),
        edges=tuple(Edge(**e) for e in block["edges"]),
        nulls_as_zero=tuple(block["nulls_as_zero"]),
        explanation=Explanation(
            tuple((n, v) for n, v in block["shap"]),
            tuple((a, b, v) for a, b, v in block["interactions"]),
        ),
    )
