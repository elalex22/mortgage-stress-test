"""Muestras, métricas, veredicto y comparación con el retador (docs/SPEC_fase2.md §6 y §7; decisiones 49-51 y 64-72).

**Qué se evalúa.** Las scorecards guardadas en `models/`, sin cambiarlas:

- `train`: las filas con las que se ajustaron. Es la referencia de la caída del Gini y del PSI.
- `cv_AAAA`: un fold por año. Se rehacen los tramos y los coeficientes solo con el pasado, con las variables ya
  elegidas, y se puntúa el año. Enseña cómo se habría comportado el modelo en cada momento del ciclo.
- `test_in_time`: préstamos que no se usaron para nada, en los mismos años. Detecta sobreajuste.
- `oot_moratorium`, `oot_normal` y `oot_AAAA`: años posteriores, con todos los préstamos. Detectan deriva temporal.

Con el modo `dev` solo existen las dos primeras (decisión 65): las filas del test y del OOT ni se leen.

**Cómo se calcula.** Cada muestra se reduce a celdas: un valor de PD de un segmento y un periodo. Con las filas y los
defaults de cada celda salen todas las medidas, y con las filas de cada PRÉSTAMO en cada celda, el bootstrap
(`pd/metrics.py`). El total de la cartera junta las celdas de los dos segmentos y las ordena por PD.

**El retador** (§7.6) se puntúa en las mismas filas. El bootstrap de cada modelo usa el mismo índice de préstamos y la misma
semilla: la réplica 1 extrae los mismos préstamos para todos, la 2 también, etc. Restar dos modelos réplica a réplica da el
error de su diferencia. Es mucho menor que el de cada Gini, porque la suerte de la muestra afecta a los dos por igual. No
interviene en el veredicto, que es solo de la scorecard.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import duckdb
import numpy as np
import polars as pl

from mortgage_stress_test.data.disclosure import COMPLEMENTARY, Cell, mask, mask_row
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.pd.binning import (
    TARGET,
    BinningError,
    SegmentBinning,
    fit_segment,
)
from mortgage_stress_test.pd.challenger import (
    VARIANTS,
    Challenger,
    Encoder,
    fit_booster,
    label,
    model_name,
    raw_score,
    segments_of,
)
from mortgage_stress_test.pd.config import SEGMENTS, Phase2Config, ValidationConfig
from mortgage_stress_test.pd.filters import psi
from mortgage_stress_test.pd.metrics import (
    EDGE,
    RED,
    LoanCells,
    brier,
    gini,
    interval,
    ks,
    light,
    loan_bootstrap,
    observed_expected,
)
from mortgage_stress_test.pd.sampling import cv_folds, load_rows, sampled_sql
from mortgage_stress_test.pd.scorecard import Scorecard, columns_needed, grade
from mortgage_stress_test.pd.selection import SCORE_DECIMALS, SelectionError, fit_logit

SCORECARD = "scorecard"
TOTAL = "total"
VIEWS = (*SEGMENTS, TOTAL)
TRAIN, TEST = "train", "test_in_time"
MORATORIUM, NORMAL = "oot_moratorium", "oot_normal"
# Muestra → `split` de pd/sampling.py. `dev` solo lee el primero (decisión 65).
SPLITS = {TRAIN: "train", TEST: "test", MORATORIUM: MORATORIUM, NORMAL: NORMAL}
AGE, FORBEARANCE = "loan_age_months", "in_forbearance"
AGE_TOP = 10  # los años de antigüedad 10 y siguientes van juntos
# Un byte por fila en lugar de un texto: en modo full hay unos 17 millones de filas puntuadas, contando los folds.
SEGMENT_TYPE = pl.Enum(VIEWS)
Interval = tuple[float | None, float | None, float | None]  # error, inferior, superior
Key = tuple[str, str]  # muestra y segmento

# Contrastes de §7.6: nombre, modelo y modelo que se le resta. S es la scorecard. C-S solo se dibuja y se publica: es
# (A-S) + (C-A), y no interviene en la lectura.
CONTRASTS = (
    ("A-S", "lgbm_a", SCORECARD),
    ("B-S", "lgbm_b", SCORECARD),
    ("B-A", "lgbm_b", "lgbm_a"),
    ("C-S", "lgbm_c", SCORECARD),
    ("C-A", "lgbm_c", "lgbm_a"),
    ("B-C", "lgbm_b", "lgbm_c"),
)
DECISIVE = (NORMAL, "current")  # donde se lee la comparación (decisión 70)
SAME, WORSE = "indistinguible", "retador peor"
ABOVE, BETWEEN = "supera el umbral", "entre medias"


# --- Resultados -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Metric:
    """Medidas de un segmento en una muestra. `drop` es la caída del Gini frente al train, en puntos (None en el
    train). Los intervalos son `(error estándar, límite inferior, límite superior)`, en las unidades de su medida."""

    sample: str
    segment: str
    rows: int
    loans: int
    defaults: int
    default_loans: int
    expected: float
    gini: float | None
    gini_ci: Interval
    drop: float | None
    drop_ci: Interval
    ks: float | None
    brier: float
    psi: float | None

    @property
    def oe(self) -> float | None:
        return observed_expected(self.defaults, self.expected)

    @property
    def deviation(self) -> float | None:
        return None if self.oe is None else abs(self.oe - 1)


@dataclass(frozen=True, slots=True)
class Group:
    """Recuentos de una muestra y un segmento en un valor de `key` (grado, año de antigüedad, fecha...)."""

    sample: str
    segment: str
    key: object
    rows: int
    loans: int
    defaults: int
    default_loans: int
    expected: float

    @property
    def oe(self) -> float | None:
        return observed_expected(self.defaults, self.expected)


@dataclass(frozen=True, slots=True)
class Check:
    """Una comprobación del veredicto. `limit` es el valor a partir del cual no se cumple."""

    condition: str
    sample: str
    segment: str
    measure: str
    value: float | None
    limit: float
    passed: bool
    grade: int | None = None  # en las comprobaciones por grado


@dataclass(frozen=True, slots=True)
class Difference:
    """Diferencia de Gini entre dos modelos en las mismas filas, en puntos, con el bootstrap pareado."""

    sample: str
    segment: str
    contrast: str
    diff_pp: float | None
    ci: Interval


@dataclass(frozen=True, slots=True)
class Conclusion:
    """Lectura combinada de A - S y B - S (§7.6). `reserve`: se apoya en un empate de un retador en un límite de
    capacidad."""

    title: str
    text: str
    reserve: bool


@dataclass(frozen=True, slots=True)
class NullRows:
    """Filas con un nulo en una variable que el retador ajustó sin nulos: LightGBM lo trata como un 0."""

    model: str
    segment: str
    sample: str
    variable: str
    rows: int
    loans: int
    total: int


@dataclass(frozen=True, slots=True)
class Results:
    """Todo lo que publica `pd.validate`. Con `dev`, los campos del test y del OOT quedan vacíos. `metrics`, `grades` y lo
    demás son de la scorecard; los retadores solo aportan `challengers`, `comparison` y `null_rows`."""

    metrics: dict[Key, Metric]
    grades: list[Group]
    ages: list[Group]
    csi: dict[tuple[str, str, str], float] = field(default_factory=dict)
    overlay: list[Group] = field(default_factory=list)
    quarters: dict[str, list[Group]] = field(default_factory=dict)  # main y strict
    checks: tuple[Check, ...] = ()
    models: Mapping[Key, Challenger] = field(default_factory=dict)
    challengers: dict[str, dict[Key, Metric]] = field(default_factory=dict)
    comparison: list[Difference] = field(default_factory=list)
    null_rows: list[NullRows] = field(default_factory=list)


# --- Puntuación -----------------------------------------------------------------------------------------------------


def age_year() -> pl.Expr:
    """Año de antigüedad. La primera cuota es la 1, así que el año 0 son las cuotas 1 a 12."""
    return ((pl.col(AGE) - 1) // 12).clip(0, AGE_TOP).cast(pl.Int32)


def _scored(
    frame: pl.DataFrame,
    sample: str,
    segment: str,
    log_odds: np.ndarray,
    config: Phase2Config,
    pds: np.ndarray | None = None,
) -> pl.DataFrame:
    """Lo mínimo de cada fila para calcular las medidas. `loan` es una posición, no el identificador. Sin `pds`, la PD es
    la del log-odds; el retador pasa la calibrada."""
    if pds is None:
        pds = 1 / (1 + np.exp(-log_odds))
    dates = pl.col("snapshot_date")
    return frame.select(
        pl.col("loan"),
        date=dates,
        year=dates.dt.year().cast(pl.Int32),
        y=pl.col(TARGET).cast(pl.Int64),
        age=age_year(),
        forbearance=pl.col(FORBEARANCE).fill_null(False).cast(pl.Boolean),
        sample=pl.lit(sample, dtype=pl.Categorical),
        segment=pl.lit(segment, dtype=SEGMENT_TYPE),
        # Redondeado, para que dos filas con los mismos tramos empaten.
        score=pl.Series(np.round(log_odds, SCORE_DECIMALS)),
        pd=pl.Series(pds),
        grade=pl.Series(grade(pds, config.master_scale).astype(np.int32)),
    )


def _cv_scores(
    frame: pl.DataFrame, card: Scorecard, config: Phase2Config
) -> list[pl.DataFrame]:
    """Puntuación de cada año con un modelo ajustado solo con su pasado (binning y logit)."""
    result = []
    for fold in cv_folds(config, config.periods.cv_report_years):
        train, test = fold.split(frame)
        where = f"{card.segment}, fold {fold.year}"
        if train.height == 0 or test.height == 0:
            raise SelectionError(f"{where}: sin filas de train o de test")
        try:
            binning = fit_segment(train, config.binning, card.segment, card.names)
        except BinningError as error:
            raise SelectionError(f"{where}: {error}") from error
        y = train[TARGET].cast(pl.Int64).to_numpy()
        fit = fit_logit(binning.woe_matrix(train, card.names), y, where)
        score = fit.score(binning.woe_matrix(test, card.names))
        result.append(_scored(test, f"cv_{fold.year}", card.segment, score, config))
    return result


def _challenger_scored(
    frame: pl.DataFrame,
    sample: str,
    model: Challenger,
    log_odds: np.ndarray,
    config: Phase2Config,
    pds: np.ndarray | None = None,
) -> pl.DataFrame:
    """Como `_scored`, solo con las columnas de `compute_metrics`: son tres modelos y unos 17 millones de filas."""
    scored = _scored(frame, sample, model.segment, log_odds, config, pds)
    return scored.select(METRIC_COLUMNS)


def _challenger_cv(
    frame: pl.DataFrame,
    model: Challenger,
    config: Phase2Config,
    progress: Callable[[str], None],
) -> list[pl.DataFrame]:
    """Cada año, con los hiperparámetros elegidos y los árboles ajustados solo con su pasado. Sin calibrar: la isotónica
    se ajusta con filas de todo el desarrollo."""
    result = []
    folds = cv_folds(config, config.periods.cv_report_years)
    for k, fold in enumerate(folds, 1):
        where = f"{label(model.variant)}, {model.segment}, fold {fold.year}"
        progress(f"{where} ({k}/{len(folds)})")
        train, test = fold.split(frame)
        encoder = Encoder.fit(train, model.names, config)
        booster = fit_booster(encoder, train, model.hyper, config, where)
        score = raw_score(booster, encoder, test)
        result.append(_challenger_scored(test, f"cv_{fold.year}", model, score, config))
    return result


def _null_rows(frame: pl.DataFrame, sample: str, model: Challenger) -> list[NullRows]:
    found = []
    for name in model.nulls_as_zero:
        rows = frame.filter(pl.col(name).is_null())
        if rows.height:
            loans = rows["loan"].n_unique()
            found.append(
                NullRows(
                    model.name,
                    model.segment,
                    sample,
                    name,
                    rows.height,
                    loans,
                    frame.height,
                )
            )
    return found


def _bin_shares(frame: pl.DataFrame, binning: SegmentBinning) -> dict[str, np.ndarray]:
    """Peso de cada tramo de cada variable, para el CSI. Sin las filas neutras, como el PSI de los filtros
    (decisión 57)."""
    result = {}
    for name, vb in binning.variables.items():
        rows = frame
        if vb.neutral_flag is not None:
            neutral = pl.col(vb.neutral_flag).fill_null(False).cast(pl.Boolean)
            rows = frame.filter(~neutral)
        counts = np.bincount(vb.bin_index(rows) + 1, minlength=len(vb.bins) + 1)
        result[name] = counts / max(counts.sum(), 1)
    return result


# --- Agregados ------------------------------------------------------------------------------------------------------


def aggregate(scored: Iterable[pl.DataFrame], by: str) -> list[Group]:
    """Recuentos por muestra, segmento (y total) y valor de `by`. Una muestra tiene una tabla por segmento."""
    groups = []
    order = {name: i for i, name in enumerate(VIEWS)}
    by_sample: dict[str, list[pl.DataFrame]] = {}
    for frame in scored:
        by_sample.setdefault(frame["sample"][0], []).append(frame)
    for sample, frames in by_sample.items():
        rows = pl.concat([f.select("loan", "y", "pd", "segment", by) for f in frames])
        for part in (rows, rows.with_columns(segment=pl.lit(TOTAL, SEGMENT_TYPE))):
            table = part.group_by("segment", by).agg(
                rows=pl.len(),
                loans=pl.col("loan").n_unique(),
                defaults=pl.col("y").sum(),
                default_loans=pl.col("loan").filter(pl.col("y") == 1).n_unique(),
                # En coma flotante la suma depende del orden: se fija para que los ficheros sean idénticos.
                expected=pl.col("pd").sort().sum(),
            )
            for r in table.iter_rows(named=True):
                counts = (r["rows"], r["loans"], r["defaults"], r["default_loans"])
                groups.append(
                    Group(sample, r["segment"], r[by], *counts, round(r["expected"], 6))
                )
    return sorted(groups, key=lambda g: (g.sample, order[g.segment], g.key))


# --- Métricas y bootstrap -------------------------------------------------------------------------------------------


# Columnas de `_scored` que hacen falta para las métricas.
METRIC_COLUMNS = ("loan", "y", "sample", "segment", "year", "score", "grade", "pd")


class _View:
    """Celdas de una muestra y un segmento, ordenadas por score. Para el Gini, las que empatan se juntan.

    La PD se guarda por celda y no por score. En la scorecard da igual, pero en el retador cada segmento tiene su isotónica:
    en el total, un mismo score puede ser una PD en `current` y otra en `delinquent`."""

    def __init__(self, cells: pl.DataFrame):
        ordered = cells.sort("score", "cell")
        self.cells = ordered["cell"].to_numpy()
        self.pds = ordered["pd"].to_numpy()
        score = ordered["score"].to_numpy()
        self.starts = np.flatnonzero(np.r_[True, np.diff(score) != 0])

    def by_cell(self, sums: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Filas y defaults por celda. `sums` alterna no defaults y defaults de cada una."""
        events = sums[2 * self.cells + 1]
        return sums[2 * self.cells] + events, events

    def counts(self, sums: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Filas y defaults por valor del score."""
        rows, events = self.by_cell(sums)
        return (
            np.add.reduceat(rows, self.starts, axis=0),
            np.add.reduceat(events, self.starts, axis=0),
        )


def compute_metrics(
    scored: Sequence[pl.DataFrame],
    n_loans: int,
    config: Phase2Config,
    segments: Sequence[str] = SEGMENTS,
) -> tuple[dict[Key, Metric], dict[Key, np.ndarray]]:
    """Medidas de §7.1 de un modelo por muestra y segmento, con el bootstrap común del Gini y de su caída, y las réplicas
    del Gini. El total solo existe si el modelo cubre los dos `segments`."""
    scopes = VIEWS if len(segments) == len(SEGMENTS) else tuple(segments)
    rows = pl.concat([f.select(METRIC_COLUMNS) for f in scored])
    is_oot = pl.col("sample").cast(pl.String).is_in([MORATORIUM, NORMAL])
    # Cada año natural del OOT es otra muestra, que comparte celdas con la moratoria y el OOT normal.
    rows = rows.with_columns(year=pl.when(is_oot).then(pl.col("year")))
    keys = ["sample", "year", "segment", "score"]
    cells = (
        rows.group_by(keys)
        .agg(
            pl.col("pd").first()
        )  # la PD es función del score, dentro de una muestra y un segmento
        .sort(pl.col("sample").cast(pl.String), "year", "segment", "score")
        .with_row_index("cell")
        .with_columns(pl.col("cell").cast(pl.Int64))
    )
    cell = rows.join(
        cells.drop("pd"), on=keys, how="left", nulls_equal=True, maintain_order="left"
    )["cell"]
    matrix = LoanCells.build(
        rows["loan"].to_numpy(),
        (2 * cell + rows["y"]).to_numpy(),
        n_loans,
        2 * cells.height,
    )
    del cell

    names = [
        (name, pl.col("sample").cast(pl.String) == name)
        for name in cells["sample"].cast(pl.String).unique().to_list()
    ] + [
        (f"oot_{year}", pl.col("year") == year)
        for year in cells["year"].drop_nulls().unique().to_list()
    ]
    order = {TRAIN: 0, TEST: 2, MORATORIUM: 3, NORMAL: 4}
    names.sort(
        key=lambda n: (order.get(n[0], 1 if n[0].startswith("cv_") else 5), n[0])
    )
    views: dict[Key, _View] = {}
    loans: dict[Key, tuple[int, int]] = {}
    grades: dict[Key, np.ndarray] = {}
    for name, chosen in names:
        own_cells, own_rows = cells.filter(chosen), rows.filter(chosen)
        for segment in scopes:
            mine = pl.lit(True) if segment == TOTAL else pl.col("segment") == segment
            selected = own_rows.filter(mine)
            if selected.height == 0:
                continue
            views[name, segment] = _View(own_cells.filter(mine))
            defaulted = selected.filter(pl.col("y") == 1)
            loans[name, segment] = (
                selected["loan"].n_unique(),
                defaulted["loan"].n_unique(),
            )
            count = np.bincount(
                selected["grade"].to_numpy(), minlength=len(config.master_scale) + 1
            )
            grades[name, segment] = count[1:] / count.sum()
    position = {key: i for i, key in enumerate(views)}

    def statistic(sums: np.ndarray) -> np.ndarray:
        """Gini de cada vista y, debajo, su caída frente al train en puntos."""
        ginis = np.stack([gini(*view.counts(sums)) for view in views.values()])
        reference = np.stack([ginis[position[TRAIN, s]] for _, s in views])
        return np.concatenate([ginis, 100 * (reference - ginis)])

    totals = matrix.totals()
    point = statistic(totals)[:, 0]
    settings = config.validation
    draws = loan_bootstrap(
        matrix, statistic, settings.bootstrap_replicates, settings.bootstrap_seed
    )

    metrics = {}
    for key, view in views.items():
        name, segment = key
        n, events = (c[:, 0] for c in view.counts(totals))
        cell_rows, cell_events = (c[:, 0] for c in view.by_cell(totals))
        i, j = position[key], position[key] + len(views)
        is_train = name == TRAIN
        defined = bool(np.isfinite(point[i]))
        metrics[key] = Metric(
            sample=name,
            segment=segment,
            rows=int(n.sum()),
            loans=loans[key][0],
            defaults=int(events.sum()),
            default_loans=loans[key][1],
            expected=float(np.sum(cell_rows * view.pds)),
            gini=float(point[i]) if defined else None,
            gini_ci=interval(draws[i]) if defined else (None, None, None),
            drop=None if is_train or not defined else float(point[j]),
            drop_ci=(None, None, None)
            if is_train or not defined
            else interval(draws[j]),
            ks=ks(n, events),
            brier=brier(view.pds, cell_rows, cell_events),
            # Un fold tiene otros tramos y coeficientes: sus grados no se comparan con los de la scorecard final.
            psi=None
            if name.startswith("cv_")
            else psi(grades[TRAIN, segment], grades[key]),
        )
    return metrics, {key: draws[i] for key, i in position.items()}


# --- Comparación con el retador (§7.6) ------------------------------------------------------------------------------


def compare(
    metrics: Mapping[str, Mapping[Key, Metric]],
    draws: Mapping[str, Mapping[Key, np.ndarray]],
) -> list[Difference]:
    """Diferencias de Gini de `CONTRASTS`, restando réplica a réplica. Las réplicas de todos los modelos tienen que venir
    del mismo índice de préstamos y la misma semilla."""
    found = []
    for key, base in metrics[SCORECARD].items():
        for name, model, other in CONTRASTS:
            pair = [metrics.get(m, {}).get(key) for m in (model, other)]
            if None in pair:
                continue
            values = [m.gini for m in pair]
            if None in values:
                diff, ci = None, (None, None, None)
            else:
                diff = 100 * (values[0] - values[1])
                ci = interval(100 * (draws[model][key] - draws[other][key]))
            found.append(Difference(base.sample, base.segment, name, diff, ci))
    return found


def reading(difference: Difference, gap_pp: float) -> str | None:
    """Los cuatro casos de §7.6, en su orden. El 0 se mira con el intervalo; los 5 puntos, con el valor puntual."""
    _, low, high = difference.ci
    if difference.diff_pp is None or low is None or high is None:
        return None
    if low <= 0 <= high:
        return SAME
    if high < 0:
        return WORSE
    return ABOVE if difference.diff_pp > gap_pp + EDGE else BETWEEN


def conclusion(a: str, b: str, a_capacity: bool, b_capacity: bool) -> Conclusion:
    """Combina las lecturas de A - S y B - S. La reserva se hereda del empate en que se apoya cada conclusión."""
    if (a, b) == (SAME, SAME):
        return Conclusion(
            "Límite en la información",
            "Ni otra forma ni más variables admisibles del SFLLD ordenan mejor. No incluye las variables prohibidas ni lo "
            "que el SFLLD no tiene (empleo, renta actual).",
            a_capacity or b_capacity,
        )
    if (a, b) == (SAME, ABOVE):
        return Conclusion(
            "Límite en el proceso de tramos y selección",
            "Con las variables de la scorecard, otra forma no ayuda; con todas las candidatas, sí. El SFLLD tenía señal que "
            "la scorecard dejó fuera. B - C dice cuánta es historial de mora.",
            a_capacity,
        )
    if (a, b) == (ABOVE, ABOVE):
        return Conclusion(
            "Límite en la forma",
            "Con las mismas variables, un modelo con curvas libres e interacciones ordena mucho mejor. B - A dice si además "
            "falla la selección de variables.",
            False,
        )
    if a == ABOVE and b in (SAME, WORSE):
        return Conclusion(
            "Límite en la forma, según A",
            "B, con más variables, no conserva la ventaja: se sobreajustó o derivó, y no se interpreta.",
            False,
        )
    return Conclusion(
        "Mixto",
        "La diferencia no permite señalar una sola causa. Se informa el reparto de B - S sin forzar una conclusión.",
        False,
    )


# --- Veredicto ------------------------------------------------------------------------------------------------------


def grade_light(group: Group, settings: ValidationConfig) -> str | None:
    """Color del O/E de un grado; sin color si tiene pocos defaults, observados y esperados (§7.2)."""
    if max(group.defaults, group.expected) < settings.min_defaults_per_grade:
        return None
    deviation = None if group.oe is None else abs(group.oe - 1)
    return light(deviation, settings.oe_abs_dev)


def verdict(
    metrics: dict[tuple[str, str], Metric],
    grades: Iterable[Group],
    settings: ValidationConfig,
) -> tuple[Check, ...]:
    """Comprobaciones de A1-A3 (§7.3). El modelo se rechaza si alguna no se cumple. Una medida que no existe (sin
    defaults) no se puede dar por cumplida."""
    checks = []

    def add(condition, metric, measure, value, band, grade=None):
        passed = value is not None and light(value, band) != RED
        checks.append(
            Check(
                condition,
                metric.sample,
                metric.segment,
                measure,
                value,
                band.amber,
                passed,
                grade,
            )
        )

    for segment in VIEWS:
        if m := metrics.get((TEST, segment)):
            add("A1", m, "gini_drop_pp", m.drop, settings.gini_drop_pp)
            add("A1", m, "oe_abs_dev", m.deviation, settings.oe_abs_dev)
            add("A1", m, "psi", m.psi, settings.psi)
    for g in grades:
        if g.sample == TEST and grade_light(g, settings) is not None:
            add("A1", g, "oe_abs_dev", abs(g.oe - 1), settings.oe_abs_dev, g.key)
    for segment in VIEWS:
        if m := metrics.get((NORMAL, segment)):
            add("A2", m, "gini_drop_pp", m.drop, settings.gini_drop_pp)
            add("A2", m, "psi", m.psi, settings.psi)
    for sample in (TEST, NORMAL):
        if m := metrics.get((sample, "current")):
            limit = settings.min_gini_current
            passed = m.gini is not None and m.gini >= limit - 1e-12
            checks.append(Check("A3", sample, "current", "gini", m.gini, limit, passed))
    return tuple(checks)


# --- Supresión ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shown:
    """Recuentos publicables. Con `hidden`, tampoco se publican las medidas: permitirían despejarlos."""

    rows: int | str
    loans: int | str
    defaults: int | str
    hidden: bool


def mask_groups(groups: Iterable[Group | Metric]) -> dict[tuple[str, object], Shown]:
    """Máscara de una tabla segmento × `key` de una sola muestra (en las métricas, `key` es la muestra).

    Dentro de cada segmento se aplica `mask_row`, con supresión complementaria. El total de una `key` se oculta si está
    oculto alguno de sus segmentos: si no, bastaría restarle el otro.
    """
    by_segment: dict[str, dict[object, Group | Metric]] = {}
    for g in groups:
        key = g.key if isinstance(g, Group) else g.sample
        by_segment.setdefault(g.segment, {})[key] = g
    shown: dict[tuple[str, object], Shown] = {}
    concealed = set()
    for segment in SEGMENTS:
        own = by_segment.get(segment, {})
        rows = {k: Cell(g.rows, g.loans) for k, g in own.items()}
        events = {k: Cell(g.defaults, g.default_loans) for k, g in own.items()}
        shown_rows = mask_row(rows, sum(rows.values(), Cell()))
        shown_events = mask_row(events, sum(events.values(), Cell()))
        for key, g in own.items():
            r, e = shown_rows[key], shown_events[key]
            hidden = isinstance(r, str) or isinstance(e, str)
            loans = r if isinstance(r, str) else g.loans
            shown[segment, key] = Shown(r, loans, e, hidden)
            if hidden:
                concealed.add(key)
    for key, g in by_segment.get(TOTAL, {}).items():
        if key not in concealed:
            shown[TOTAL, key] = Shown(g.rows, g.loans, g.defaults, False)
            continue
        r, e = (
            mask(c) if c.is_small else COMPLEMENTARY
            for c in (Cell(g.rows, g.loans), Cell(g.defaults, g.default_loans))
        )
        shown[TOTAL, key] = Shown(r, r, e, True)
    return shown


# --- Cálculo completo -----------------------------------------------------------------------------------------------


def _loan_index(
    connection: duckdb.DuckDBPyConnection,
    config: Phase2Config,
    source: str,
    splits: Sequence[str],
) -> pl.DataFrame:
    """Posición de cada préstamo de las muestras que se abren, por orden de identificador (reproducible)."""
    wanted = ", ".join(literal(s) for s in splits)
    found = connection.execute(
        f"""SELECT DISTINCT loan_id FROM ({sampled_sql(config, source)})
            WHERE split IN ({wanted}) AND {TARGET} IS NOT NULL ORDER BY loan_id"""
    ).fetchall()
    return pl.DataFrame(
        {"loan_id": [r[0] for r in found]}, schema={"loan_id": pl.String}
    ).with_row_index("loan")


def _load(connection, config, source, columns, segment, sample, index) -> pl.DataFrame:
    columns = [*columns, AGE, FORBEARANCE]
    frame = load_rows(
        connection, config, source, columns, segment=segment, split=SPLITS[sample]
    )
    return frame.join(index, on="loan_id", how="left", maintain_order="left")


def evaluate(
    connection: duckdb.DuckDBPyConnection,
    config: Phase2Config,
    cards: dict[str, Scorecard],
    main_source: str,
    strict_source: str | None,
    progress: Callable[[str], None],
    models: Mapping[Key, Challenger] | None = None,
) -> Results:
    """Todas las medidas. `strict_source` es None en `dev`, que solo lee el train (decisión 65). `models` son los
    retadores por variante y segmento; sin ellos, solo se evalúa la scorecard, con el mismo resultado."""
    models = models or {}
    dev = config.sampling.mode == "dev"
    samples = (TRAIN,) if dev else tuple(SPLITS)
    index = _loan_index(connection, config, main_source, [SPLITS[s] for s in samples])
    scored: dict[str, list[pl.DataFrame]] = {s: [] for s in samples}
    folds: list[pl.DataFrame] = []
    shares: dict[Key, dict[str, np.ndarray]] = {}
    rivals: dict[str, list[pl.DataFrame]] = {}
    null_rows: list[NullRows] = []
    for segment in SEGMENTS:
        card = cards[segment]
        own_models = [models[v, segment] for v in VARIANTS if (v, segment) in models]
        # Cada muestra se lee una vez, con las columnas de todos los modelos.
        columns = [
            *columns_needed(cards, segment),
            *(n for m in own_models for n in m.names),
        ]
        for sample in samples:
            progress(f"{segment}: {sample}")
            frame = _load(
                connection, config, main_source, columns, segment, sample, index
            )
            if frame.height == 0:
                continue
            log_odds = card.log_odds(frame)
            scored[sample].append(_scored(frame, sample, segment, log_odds, config))
            shares[sample, segment] = _bin_shares(frame, card.binning)
            if sample == TRAIN:
                progress(f"{segment}: folds de la validacion cruzada")
                folds += _cv_scores(frame, card, config)
            for model in own_models:
                progress(f"{segment}: {sample}, {label(model.variant)}")
                score = model.score(frame)
                own = rivals.setdefault(model.name, [])
                own.append(
                    _challenger_scored(
                        frame, sample, model, score, config, model.pd(score)
                    )
                )
                null_rows += _null_rows(frame, sample, model)
                if sample == TRAIN:
                    own += _challenger_cv(frame, model, config, progress)

    replicates = config.validation.bootstrap_replicates
    progress(f"metricas y bootstrap ({replicates} replicas)")
    blocks = [*(f for own in scored.values() for f in own), *folds]
    metrics, base_draws = compute_metrics(blocks, index.height, config)
    all_metrics, draws = {SCORECARD: metrics}, {SCORECARD: base_draws}
    for variant in VARIANTS:
        if (name := model_name(variant)) in rivals:
            progress(f"metricas y bootstrap de {label(variant)}")
            all_metrics[name], draws[name] = compute_metrics(
                rivals.pop(name), index.height, config, segments_of(variant)
            )
    rival_results = {
        "models": models,
        "challengers": {n: m for n, m in all_metrics.items() if n != SCORECARD},
        "comparison": compare(all_metrics, draws),
        "null_rows": null_rows,
    }
    grades = aggregate([f for s in SPLITS for f in scored.get(s, [])], "grade")
    aged = [f for s in (TRAIN, TEST, NORMAL) for f in scored.get(s, [])]
    ages = aggregate(aged, "age")
    if dev:
        return Results(metrics, grades, ages, **rival_results)

    csi = {
        (sample, segment, name): psi(shares[TRAIN, segment][name], share)
        for (sample, segment), own in shares.items()
        if sample != TRAIN
        for name, share in own.items()
    }
    progress("overlay y variante strict")
    out_of_time = [
        f.with_columns(sample=pl.lit("main", pl.Categorical))
        for f in (*scored[MORATORIUM], *scored[NORMAL])
    ]
    quarters = {
        "main": aggregate(out_of_time, "date"),
        "strict": _strict_quarters(connection, config, cards, strict_source),
    }
    return Results(
        metrics,
        grades,
        ages,
        csi=csi,
        overlay=aggregate(scored[MORATORIUM], "forbearance"),
        quarters=quarters,
        checks=verdict(metrics, grades, config.validation),
        **rival_results,
    )


def _strict_quarters(connection, config, cards, source: str) -> list[Group]:
    """La tabla `strict`, con sus propias variables, puntuada con las scorecards de `main` (decisión 51)."""
    splits = (SPLITS[MORATORIUM], SPLITS[NORMAL])
    index = _loan_index(connection, config, source, splits)
    frames = []
    for segment in SEGMENTS:
        for sample in (MORATORIUM, NORMAL):
            columns = columns_needed(cards, segment)
            frame = _load(connection, config, source, columns, segment, sample, index)
            if frame.height:
                log_odds = cards[segment].log_odds(frame)
                frames.append(_scored(frame, "strict", segment, log_odds, config))
    return aggregate(frames, "date")
