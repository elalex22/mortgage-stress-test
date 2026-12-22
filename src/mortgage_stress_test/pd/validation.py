"""Muestras, métricas y veredicto de las scorecards (docs/SPEC_fase2.md §6 y §7; decisiones 49-51 y 64-66).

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
"""

from collections.abc import Callable, Iterable, Sequence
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
from mortgage_stress_test.pd.config import Phase2Config, ValidationConfig
from mortgage_stress_test.pd.filters import psi
from mortgage_stress_test.pd.metrics import (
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
from mortgage_stress_test.pd.scorecard import Scorecard, grade
from mortgage_stress_test.pd.selection import SCORE_DECIMALS, SelectionError, fit_logit

SEGMENTS = ("current", "delinquent")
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
class Results:
    """Todo lo que publica `pd.validate`. Con `dev`, los campos del test y del OOT quedan vacíos."""

    metrics: dict[tuple[str, str], Metric]
    grades: list[Group]
    ages: list[Group]
    csi: dict[tuple[str, str, str], float] = field(default_factory=dict)
    overlay: list[Group] = field(default_factory=list)
    quarters: dict[str, list[Group]] = field(default_factory=dict)  # main y strict
    checks: tuple[Check, ...] = ()


# --- Puntuación -----------------------------------------------------------------------------------------------------


def columns_needed(cards: dict[str, Scorecard], segment: str) -> list[str]:
    """Columnas de la tabla de variables que hacen falta para puntuar un segmento."""
    variables = cards[segment].binning.variables
    flags = [v.neutral_flag for v in variables.values() if v.neutral_flag]
    return list(dict.fromkeys([*variables, *flags]))


def _scored(
    frame: pl.DataFrame,
    sample: str,
    segment: str,
    log_odds: np.ndarray,
    config: Phase2Config,
) -> pl.DataFrame:
    """Lo mínimo de cada fila para calcular las medidas. `loan` es una posición, no el identificador."""
    pds = 1 / (1 + np.exp(-log_odds))
    dates = pl.col("snapshot_date")
    return frame.select(
        pl.col("loan"),
        date=dates,
        year=dates.dt.year().cast(pl.Int32),
        y=pl.col(TARGET).cast(pl.Int64),
        age=((pl.col(AGE) - 1) // 12).clip(0, AGE_TOP).cast(pl.Int32),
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


class _View:
    """Celdas de una muestra y un segmento, ordenadas por PD. Las que tienen la misma PD se juntan."""

    def __init__(self, cells: pl.DataFrame):
        ordered = cells.sort("score", "cell")
        self.cells = ordered["cell"].to_numpy()
        score = ordered["score"].to_numpy()
        self.starts = np.flatnonzero(np.r_[True, np.diff(score) != 0])
        self.pds = 1 / (1 + np.exp(-score[self.starts]))

    def counts(self, sums: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Filas y defaults por valor de PD. `sums` alterna no defaults y defaults de cada celda."""
        events = sums[2 * self.cells + 1]
        rows = sums[2 * self.cells] + events
        return (
            np.add.reduceat(rows, self.starts, axis=0),
            np.add.reduceat(events, self.starts, axis=0),
        )


def compute_metrics(
    scored: Sequence[pl.DataFrame],
    n_loans: int,
    config: Phase2Config,
) -> dict[tuple[str, str], Metric]:
    """Medidas de §7.1 por muestra y segmento, con el bootstrap común del Gini y de su caída."""
    rows = pl.concat(
        [
            f.select("loan", "y", "sample", "segment", "year", "score", "grade")
            for f in scored
        ]
    )
    is_oot = pl.col("sample").cast(pl.String).is_in([MORATORIUM, NORMAL])
    # Cada año natural del OOT es otra muestra, que comparte celdas con la moratoria y el OOT normal.
    rows = rows.with_columns(year=pl.when(is_oot).then(pl.col("year")))
    keys = ["sample", "year", "segment", "score"]
    cells = (
        rows.select(keys)
        .unique()
        .sort(pl.col("sample").cast(pl.String), "year", "segment", "score")
        .with_row_index("cell")
        .with_columns(pl.col("cell").cast(pl.Int64))
    )
    cell = rows.join(
        cells, on=keys, how="left", nulls_equal=True, maintain_order="left"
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
    views: dict[tuple[str, str], _View] = {}
    loans: dict[tuple[str, str], tuple[int, int]] = {}
    grades: dict[tuple[str, str], np.ndarray] = {}
    for name, chosen in names:
        own_cells, own_rows = cells.filter(chosen), rows.filter(chosen)
        for segment in VIEWS:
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
            expected=float(np.sum(n * view.pds)),
            gini=float(point[i]) if defined else None,
            gini_ci=interval(draws[i]) if defined else (None, None, None),
            drop=None if is_train or not defined else float(point[j]),
            drop_ci=(None, None, None)
            if is_train or not defined
            else interval(draws[j]),
            ks=ks(n, events),
            brier=brier(view.pds, n, events),
            # Un fold tiene otros tramos y coeficientes: sus grados no se comparan con los de la scorecard final.
            psi=None
            if name.startswith("cv_")
            else psi(grades[TRAIN, segment], grades[key]),
        )
    return metrics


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


def _load(connection, config, source, cards, segment, sample, index) -> pl.DataFrame:
    columns = [*columns_needed(cards, segment), AGE, FORBEARANCE]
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
) -> Results:
    """Todas las medidas. `strict_source` es None en `dev`, que solo lee el train (decisión 65)."""
    dev = config.sampling.mode == "dev"
    samples = (TRAIN,) if dev else tuple(SPLITS)
    index = _loan_index(connection, config, main_source, [SPLITS[s] for s in samples])
    scored: dict[str, list[pl.DataFrame]] = {s: [] for s in samples}
    folds: list[pl.DataFrame] = []
    shares: dict[tuple[str, str], dict[str, np.ndarray]] = {}
    for segment in SEGMENTS:
        card = cards[segment]
        for sample in samples:
            progress(f"{segment}: {sample}")
            frame = _load(
                connection, config, main_source, cards, segment, sample, index
            )
            if frame.height == 0:
                continue
            log_odds = card.log_odds(frame)
            scored[sample].append(_scored(frame, sample, segment, log_odds, config))
            shares[sample, segment] = _bin_shares(frame, card.binning)
            if sample == TRAIN:
                progress(f"{segment}: folds de la validacion cruzada")
                folds += _cv_scores(frame, card, config)

    replicates = config.validation.bootstrap_replicates
    progress(f"metricas y bootstrap ({replicates} replicas)")
    blocks = [*(f for own in scored.values() for f in own), *folds]
    metrics = compute_metrics(blocks, index.height, config)
    grades = aggregate([f for s in SPLITS for f in scored.get(s, [])], "grade")
    aged = [f for s in (TRAIN, TEST, NORMAL) for f in scored.get(s, [])]
    ages = aggregate(aged, "age")
    if dev:
        return Results(metrics, grades, ages)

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
    )


def _strict_quarters(connection, config, cards, source: str) -> list[Group]:
    """La tabla `strict`, con sus propias variables, puntuada con las scorecards de `main` (decisión 51)."""
    splits = (SPLITS[MORATORIUM], SPLITS[NORMAL])
    index = _loan_index(connection, config, source, splits)
    frames = []
    for segment in SEGMENTS:
        for sample in (MORATORIUM, NORMAL):
            frame = _load(connection, config, source, cards, segment, sample, index)
            if frame.height:
                log_odds = cards[segment].log_odds(frame)
                frames.append(_scored(frame, "strict", segment, log_odds, config))
    return aggregate(frames, "date")
