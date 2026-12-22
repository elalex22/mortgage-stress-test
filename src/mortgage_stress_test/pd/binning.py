"""Binning con WoE de las candidatas de las scorecards (docs/SPEC_fase2.md §4.2, §4.3 y §5.1; decisiones 40, 45, 47
y 55).

**Qué hace `optbinning` y qué hacemos nosotros.** `optbinning` solo decide los CORTES de las variables numéricas
(con la forma de la tasa de default fijada en configs/). Las categorías se agrupan aquí (decisión 55). Los recuentos, el WoE y el
IV se calculan aquí, a partir de la asignación de cada fila a su tramo, por tres motivos:
1. Hay reglas que `optbinning` no conoce: el Missing con pocos eventos se fusiona con el tramo más parecido, las
   binarias no se optimizan, el DTI de las Relief Refinance vale 0 y cada tramo necesita 10 préstamos distintos.
2. `OptimalBinning.transform(metric="indices")` manda los nulos al primer tramo (comprobado con la versión 1.1.0):
   asignar los tramos con los cortes evita depender de ese comportamiento.
3. Así se puede comprobar que la librería hace lo que dice: tras cada ajuste, los recuentos y el WoE propios se
   comparan con la tabla de `optbinning`. Si no coinciden, `BinningError`.

**Convención (§4.2):** `WoE = ln(%no eventos del tramo / %eventos del tramo)`. Un WoE alto es un tramo seguro, y
`IV = Σ (%no eventos − %eventos) × WoE`.

**Tramos que no optimiza `optbinning` (decisión 55):** el Missing, cada categoría de una binaria y cada grupo de una
categórica tienen tramo propio si llegan a `min_bin_n_event` eventos, otros tantos no eventos y 10 préstamos
distintos. Si no:
- una categórica fusiona el grupo que no los cumple (empezando por el de menos eventos) con el grupo de WoE más
  cercano, hasta que todos los cumplan; si quedan más de `max_n_bins` grupos, se fusionan los dos de WoE más cercano;
- una binaria fusiona sus dos categorías;
- el Missing se fusiona con el tramo regular de WoE más cercano al suyo, y el WoE se recalcula con los recuentos
  conjuntos (decisión 63). Si solo tomara prestado el WoE, comparar ese WoE con los recuentos publicados permitiría
  despejar cuántos nulos y defaults hay en la celda pequeña.
Para comparar WoE se usan los recuentos con +0,5, que lo definen aunque un grupo no tenga eventos. El 5 % de filas
solo rige los cortes de las numéricas: lo que estabiliza un WoE son los eventos, no la fracción de filas, y las
categorías raras (2-4 viviendas, segunda residencia...) pueden ser muy informativas.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import optbinning
import polars as pl
from optbinning import OptimalBinning

from mortgage_stress_test.data.disclosure import MIN_LOANS
from mortgage_stress_test.pd.config import BinningConfig

TARGET = "default_12m"
LOAN = "loan_id"
MISSING = "Missing"
# Decisión 40: el DTI de las Relief Refinance es nulo por construcción. Se excluye del ajuste del DTI y recibe WoE 0;
# el efecto del programa lo lleva `is_relief_refinance`.
NEUTRAL_RULES = {"orig_dti": "is_relief_refinance"}
RELIEF_LABEL = "Relief Refinance (WoE 0)"
MERGED_SUFFIX = (
    ", incluye Missing"  # tramo regular con los nulos fusionados (decisión 63)
)
OPTBINNING_VERSION = optbinning.__version__
# Margen para comparar con optbinning y para la forma: los dos calculan con float64 sobre los mismos recuentos.
TOLERANCE = 1e-9


class BinningError(ValueError):
    """El binning no cumple la spec. El mensaje nombra la variable y el tramo, nunca datos de préstamos."""


@dataclass(frozen=True, slots=True)
class Bin:
    """Un tramo. `kind`: `regular` (optimizado o categoría), `missing` o `relief_refinance`.

    `woe` es el que se aplica al transformar y sale siempre de los recuentos del propio tramo (0 en Relief Refinance).
    Un tramo regular puede incluir los nulos (`MERGED_SUFFIX` en la etiqueta y el motivo en `note`).
    """

    label: str
    kind: str
    rows: int
    loans: int
    events: int
    woe: float
    iv: float
    note: str = ""
    event_loans: int = 0  # préstamos distintos con algún evento: decide si el recuento de defaults se publica

    @property
    def non_events(self) -> int:
        return self.rows - self.events

    @property
    def event_rate(self) -> float | None:
        return self.events / self.rows if self.rows else None


@dataclass(frozen=True, slots=True)
class VariableBinning:
    """Tramos de una variable en un segmento. `bins` tiene primero los regulares (en orden), luego el Missing (si
    había nulos al ajustar y tienen tramo propio) y luego el de Relief Refinance (solo el DTI)."""

    name: str
    kind: str  # numeric | categorical | binary
    trend: str | None
    bins: tuple[Bin, ...]
    splits: tuple[float, ...] = ()  # numéricas: cortes de optbinning
    groups: tuple[
        tuple[str, ...], ...
    ] = ()  # categóricas y binarias: categorías de cada tramo regular
    status: str = (
        ""  # estado del solver de optbinning, o `binary` / `constant` / `all_missing`
    )
    optbinning_sign: int | None = (
        None  # +1 si optbinning usa la convención de la spec; None si no se pudo comprobar
    )
    neutral_flag: str | None = None  # columna cuyas filas reciben WoE 0 (decisión 40)
    missing_in: int | None = (
        None  # tramo regular con el que se fusionó el Missing (decisión 63)
    )

    @property
    def iv(self) -> float:
        return float(sum(b.iv for b in self.bins))

    @property
    def regular(self) -> tuple[Bin, ...]:
        return tuple(b for b in self.bins if b.kind == "regular")

    def _position(self, kind: str) -> int:
        return next((i for i, b in enumerate(self.bins) if b.kind == kind), -1)

    def bin_index(self, frame: pl.DataFrame) -> np.ndarray:
        """Posición en `bins` de cada fila. −1: valor no visto al ajustar (categoría nueva, o nulo sin Missing)."""
        n_regular = len(self.regular)
        if self.kind == "numeric":
            x = _numeric(frame, self.name)
            index = np.searchsorted(
                np.asarray(self.splits, dtype=float), x, side="right"
            )
            missing = np.isnan(x)
        else:
            values = _categories(frame, self.name)
            lookup = {cat: i for i, group in enumerate(self.groups) for cat in group}
            index = np.array([lookup.get(v, -1) for v in values], dtype=np.int64)
            missing = np.array([v is None for v in values], dtype=bool)
        nulls = (
            self._position("missing") if self.missing_in is None else self.missing_in
        )
        index = np.where(missing, nulls, index)
        if n_regular == 0:
            index = np.where(missing, index, -1)
        if self.neutral_flag is not None:
            index = np.where(
                _flag(frame, self.neutral_flag),
                self._position("relief_refinance"),
                index,
            )
        return index.astype(np.int64)

    def transform(self, frame: pl.DataFrame) -> np.ndarray:
        """WoE de cada fila. Lo no visto al ajustar recibe WoE 0 (neutro): no se imputa."""
        woe = np.array([b.woe for b in self.bins] + [0.0], dtype=float)
        index = self.bin_index(frame)
        return woe[np.where(index < 0, len(self.bins), index)]


@dataclass(frozen=True, slots=True)
class SegmentBinning:
    segment: str
    rows: int
    loans: int
    events: int
    variables: dict[str, VariableBinning] = field(default_factory=dict)
    event_loans: int = 0

    def woe_matrix(self, frame: pl.DataFrame, names: Sequence[str]) -> np.ndarray:
        """Matriz filas × variables con el WoE, en el orden de `names`."""
        if not names:
            return np.empty((frame.height, 0))
        return np.column_stack([self.variables[n].transform(frame) for n in names])


# --- Lectura de columnas --------------------------------------------------------------------------------------------


def _numeric(frame: pl.DataFrame, name: str) -> np.ndarray:
    return frame[name].cast(pl.Float64).fill_null(float("nan")).to_numpy()


def _categories(frame: pl.DataFrame, name: str) -> list[str | None]:
    """Texto de cada categoría; los booleanos quedan como `true` / `false` y el nulo como None."""
    return frame[name].cast(pl.String).to_list()


def _flag(frame: pl.DataFrame, name: str) -> np.ndarray:
    return frame[name].fill_null(False).cast(pl.Boolean).to_numpy()


def _target(frame: pl.DataFrame) -> np.ndarray:
    return frame[TARGET].cast(pl.Int8).to_numpy().astype(np.int64)


# --- WoE ------------------------------------------------------------------------------------------------------------


def woe(
    non_events: float, events: float, total_non_events: float, total_events: float
) -> float:
    """`ln(%no eventos / %eventos)`: la convención de la spec (§4.2)."""
    return math.log((non_events / total_non_events) / (events / total_events))


@dataclass(frozen=True, slots=True)
class _Counts:
    rows: int
    loans: int
    events: int
    event_loans: int = 0

    @property
    def non_events(self) -> int:
        return self.rows - self.events


def _counts_by_index(
    index: np.ndarray, y: np.ndarray, loans: np.ndarray, n: int
) -> list[_Counts]:
    """Filas, préstamos distintos y eventos de cada posición 0..n−1."""
    grouped = (
        pl.DataFrame({"i": index, "y": y, "loan": loans})
        .group_by("i")
        .agg(
            rows=pl.len(),
            loans=pl.col("loan").n_unique(),
            events=pl.col("y").sum(),
            event_loans=pl.col("loan").filter(pl.col("y") == 1).n_unique(),
        )
    )
    found = {row["i"]: row for row in grouped.iter_rows(named=True)}
    return [
        _Counts(
            int(found[i]["rows"]),
            int(found[i]["loans"]),
            int(found[i]["events"]),
            int(found[i]["event_loans"]),
        )
        if i in found
        else _Counts(0, 0, 0)
        for i in range(n)
    ]


def _own_bin_allowed(counts: _Counts, min_events: int) -> bool:
    """Mínimos de un tramo que no optimiza optbinning (decisión 55): eventos y no eventos para que el WoE sea estable,
    y préstamos distintos para poder publicarlo (regla de celdas pequeñas)."""
    return (
        counts.events >= min_events
        and counts.non_events >= min_events
        and counts.loans >= MIN_LOANS
    )


def _label(low: float | None, high: float | None) -> str:
    left = "(-inf" if low is None else f"[{low:.6g}"
    right = "inf)" if high is None else f"{high:.6g})"
    return f"{left}, {right}"


def _numeric_labels(splits: Sequence[float]) -> list[str]:
    edges: list[float | None] = [None, *splits, None]
    return [_label(edges[i], edges[i + 1]) for i in range(len(splits) + 1)]


# --- Ajuste ---------------------------------------------------------------------------------------------------------


def fit_variable(
    frame: pl.DataFrame,
    name: str,
    kind: str,
    trend: str | None,
    params: BinningConfig,
) -> VariableBinning:
    """Ajusta el binning de una variable con las filas de `frame` (que debe tener `loan_id` y `default_12m`)."""
    neutral = NEUTRAL_RULES.get(name)
    rr_frame = None
    if neutral is not None:
        is_rr = _flag(frame, neutral)
        rr_frame = frame.filter(pl.Series(is_rr))
        frame = frame.filter(
            pl.Series(~is_rr)
        )  # las RR no influyen en los cortes (B07)

    y = _target(frame)
    loans = frame[LOAN].to_numpy()
    total_events = int(y.sum())
    total_non_events = int(len(y) - total_events)
    if total_events == 0 or total_non_events == 0:
        raise BinningError(
            f"{name}: el segmento no tiene eventos y no eventos; no se puede calcular el WoE"
        )

    if kind == "numeric":
        regular_index, missing, labels, splits, groups, status, table = _fit_numeric(
            frame, name, trend, y, params
        )
    elif kind == "categorical":
        regular_index, missing, labels, splits, groups, status, table = (
            _fit_categorical(frame, name, y, loans, params)
        )
    elif kind == "binary":
        regular_index, missing, labels, splits, groups, status, table = _fit_binary(
            frame, name, y, loans, params
        )
    else:
        raise ValueError(f"tipo de variable desconocido: {kind}")

    n_regular = len(labels)
    index = np.where(missing, n_regular, regular_index)
    counts = _counts_by_index(index, y, loans, n_regular + 1)
    regular_counts, missing_counts = counts[:n_regular], counts[n_regular]

    bins = [
        _bin(name, label, "regular", c, total_non_events, total_events)
        for label, c in zip(labels, regular_counts, strict=True)
    ]
    # La forma, los mínimos y la comparación con optbinning se comprueban sobre los tramos SIN los nulos.
    result = VariableBinning(
        name=name,
        kind=kind,
        trend=trend,
        bins=tuple(bins),
        splits=splits,
        groups=groups,
        status=status,
        optbinning_sign=_optbinning_sign(name, bins, table),
        neutral_flag=neutral,
    )
    check_binning(result, params, n_fit_rows=len(y))

    missing_in = None
    if missing_counts.rows and not bins:  # todo nulo: no hay con qué comparar
        c = missing_counts
        note = "Variable sin valores: WoE 0"
        bins.append(
            Bin(MISSING, "missing", c.rows, c.loans, c.events, 0.0, 0.0, note, c.event_loans)
        )  # fmt: skip
    elif missing_counts.rows and _own_bin_allowed(
        missing_counts, params.min_bin_n_event
    ):
        bins.append(
            _bin(name, MISSING, "missing", missing_counts, total_non_events, total_events)
        )  # fmt: skip
    elif missing_counts.rows:
        missing_in = _nearest_bin(missing_counts, bins, total_non_events, total_events)
        # Se vuelve a contar con los nulos dentro: un préstamo puede tener filas con y sin dato.
        joint = _counts_by_index(
            np.where(missing, missing_in, regular_index), y, loans, n_regular
        )[missing_in]
        host = _bin(
            name,
            labels[missing_in] + MERGED_SUFFIX,
            "regular",
            joint,
            total_non_events,
            total_events,
        )
        bins[missing_in] = host
        note = (
            f"incluye el Missing, con menos de {params.min_bin_n_event} eventos o no eventos o de {MIN_LOANS} "
            "préstamos: fusionado con el tramo de WoE más cercano (decisión 63)"
        )
        if trend is not None and not shape_holds([b.event_rate for b in bins], trend):
            note += f"; la fusión rompe la forma {trend}, que los tramos sin nulos sí respetan"
        bins[missing_in] = replace(host, note=note)

    if rr_frame is not None and rr_frame.height:
        rr_y = _target(rr_frame)
        bins.append(
            Bin(
                RELIEF_LABEL,
                "relief_refinance",
                rr_frame.height,
                rr_frame[LOAN].n_unique(),
                int(rr_y.sum()),
                0.0,
                0.0,
                event_loans=rr_frame.filter(pl.Series(rr_y == 1))[LOAN].n_unique(),
                note="DTI nulo por construcción en las Relief Refinance: WoE 0; el efecto lo lleva is_relief_refinance",
            )
        )
    return replace(result, bins=tuple(bins), missing_in=missing_in)


def _bin(
    name: str,
    label: str,
    kind: str,
    c: _Counts,
    total_non_events: int,
    total_events: int,
) -> Bin:
    """Tramo con el WoE y el IV de sus propios recuentos."""
    if c.events == 0 or c.non_events == 0:
        raise BinningError(
            f"{name}, tramo {label}: sin eventos o sin no eventos, el WoE sería infinito"
        )
    w = woe(c.non_events, c.events, total_non_events, total_events)
    iv = _iv(c, w, total_non_events, total_events)
    return Bin(label, kind, c.rows, c.loans, c.events, w, iv, event_loans=c.event_loans)


def _iv(
    c: _Counts, woe_value: float, total_non_events: int, total_events: int
) -> float:
    return (c.non_events / total_non_events - c.events / total_events) * woe_value


def _nearest_bin(
    c: _Counts, bins: Sequence[Bin], total_non_events: int, total_events: int
) -> int:
    """Tramo con el WoE más cercano al de `c`. El +0,5 solo sirve para elegirlo; a igual distancia, el primero."""
    smoothed = _smoothed_woe(c, total_non_events, total_events)
    return min(range(len(bins)), key=lambda i: (abs(bins[i].woe - smoothed), i))


def _optbinning(
    params: BinningConfig, name: str, dtype: str, trend: str | None
) -> OptimalBinning:
    return OptimalBinning(
        name=name,
        dtype=dtype,
        prebinning_method="cart",
        solver="cp",
        monotonic_trend=trend,
        max_n_prebins=params.max_n_prebins,
        max_n_bins=params.max_n_bins,
        min_bin_size=params.min_bin_size,
        min_bin_n_event=params.min_bin_n_event,
        # El WoE es un cociente: los no eventos también necesitan recuentos (en la práctica no limita nada).
        min_bin_n_nonevent=params.min_bin_n_event,
    )


def _table(binning: OptimalBinning) -> list[tuple[int, int, float]]:
    """(no eventos, eventos, WoE) de los tramos regulares de la tabla de optbinning (sin Special ni Missing)."""
    table = binning.binning_table.build(add_totals=False)
    table = table[~table["Bin"].astype(str).isin(["Special", "Missing"])]
    return [
        (int(ne), int(e), float(w))
        for ne, e, w in zip(
            table["Non-event"], table["Event"], table["WoE"], strict=True
        )
    ]


def _fit_numeric(frame, name, trend, y, params):
    x = _numeric(frame, name)
    missing = np.isnan(x)
    distinct = np.unique(x[~missing])
    if len(distinct) < 2:
        status = "constant" if len(distinct) == 1 else "all_missing"
        labels = ["(-inf, inf)"] if len(distinct) == 1 else []
        return np.zeros(len(x), dtype=np.int64), missing, labels, (), (), status, None
    binning = _optbinning(params, name, "numerical", trend)
    binning.fit(x, y)
    splits = tuple(float(s) for s in binning.splits)
    index = np.searchsorted(np.asarray(splits, dtype=float), x, side="right")
    return (
        index,
        missing,
        _numeric_labels(splits),
        splits,
        (),
        binning.status,
        _table(binning),
    )


def _smoothed_woe(c: _Counts, total_non_events: int, total_events: int) -> float:
    """WoE con +0,5 en los recuentos: solo sirve para COMPARAR grupos (definido aunque no tengan eventos)."""
    return woe(c.non_events + 0.5, c.events + 0.5, total_non_events, total_events)


def group_categories(
    values: Sequence[str | None],
    y: np.ndarray,
    loans: np.ndarray,
    params: BinningConfig,
) -> tuple[tuple[str, ...], ...]:
    """Grupos de categorías con la regla de la decisión 55. Empieza con un grupo por categoría y:
    1. mientras algún grupo no tenga los mínimos (eventos, no eventos y préstamos), fusiona el que tenga menos eventos
       (desempate: el primero en orden alfabético) con el grupo de WoE más cercano;
    2. mientras haya más de `max_n_bins` grupos, fusiona los dos de WoE más cercano.
    Devuelve los grupos ordenados por tasa de default creciente (como `optbinning`), cada uno con sus categorías en
    orden alfabético. Los nulos no participan: van al Missing.
    """
    present = sorted({v for v in values if v is not None})
    groups: list[tuple[str, ...]] = [(c,) for c in present]
    total_events = int(y.sum())
    total_non_events = len(y) - total_events

    def counts() -> list[_Counts]:
        lookup = {cat: i for i, g in enumerate(groups) for cat in g}
        index = np.array(
            [lookup.get(v, -1) if v is not None else -1 for v in values], dtype=np.int64
        )
        return _counts_by_index(index, y, loans, len(groups))

    def merge(i: int, j: int) -> None:
        merged = tuple(sorted(groups[i] + groups[j]))
        for k in sorted((i, j), reverse=True):
            del groups[k]
        groups.append(merged)
        groups.sort()

    while len(groups) > 1:
        c = counts()
        failing = [
            i
            for i in range(len(groups))
            if not _own_bin_allowed(c[i], params.min_bin_n_event)
        ]
        if not failing:
            break
        worst = min(failing, key=lambda i: (c[i].events, groups[i]))
        w = [_smoothed_woe(x, total_non_events, total_events) for x in c]
        nearest = min(
            (i for i in range(len(groups)) if i != worst),
            key=lambda i: (abs(w[i] - w[worst]), groups[i]),
        )
        merge(worst, nearest)
    while len(groups) > params.max_n_bins:
        c = counts()
        w = [_smoothed_woe(x, total_non_events, total_events) for x in c]
        pairs = [(i, j) for i in range(len(groups)) for j in range(i + 1, len(groups))]
        i, j = min(
            pairs, key=lambda p: (abs(w[p[0]] - w[p[1]]), groups[p[0]], groups[p[1]])
        )
        merge(i, j)
    c = counts()
    order = sorted(
        range(len(groups)),
        key=lambda i: (c[i].events / c[i].rows if c[i].rows else 0.0, groups[i]),
    )
    return tuple(groups[i] for i in order)


def _fit_categorical(frame, name, y, loans, params):
    """Grupos propios (decisión 55): sin optbinning, que impondría el 5 % de filas en el prebinning y en `cat_cutoff`."""
    values = _categories(frame, name)
    missing = np.array([v is None for v in values], dtype=bool)
    present = sorted({v for v in values if v is not None})
    if len(present) < 2:
        status = "constant" if present else "all_missing"
        groups = (tuple(present),) if present else ()
        index = np.zeros(len(values), dtype=np.int64)
        return index, missing, [", ".join(g) for g in groups], (), groups, status, None
    groups = group_categories(values, y, loans, params)
    lookup = {cat: i for i, group in enumerate(groups) for cat in group}
    index = np.array([lookup.get(v, 0) for v in values], dtype=np.int64)
    status = "grouped" if len(groups) < len(present) else "categories"
    return index, missing, [", ".join(g) for g in groups], (), groups, status, None


def _fit_binary(frame, name, y, loans, params):
    """Un tramo por categoría si cada una tiene los mínimos (decisión 55); si no, un único tramo (IV del Missing)."""
    values = _categories(frame, name)
    missing = np.array([v is None for v in values], dtype=bool)
    present = sorted({v for v in values if v is not None})
    if len(present) > 2:
        raise BinningError(
            f"{name}: declarada binaria en configs/ pero tiene {len(present)} categorías"
        )
    lookup = {cat: i for i, cat in enumerate(present)}
    index = np.array([lookup.get(v, 0) for v in values], dtype=np.int64)
    counts = _counts_by_index(
        np.where(missing, len(present), index), y, loans, len(present)
    )
    if len(present) == 2 and all(
        _own_bin_allowed(c, params.min_bin_n_event) for c in counts
    ):
        groups = tuple((cat,) for cat in present)
        status = "binary"
    else:
        groups = (tuple(present),) if present else ()
        index = np.zeros(len(values), dtype=np.int64)
        status = (
            "binary_merged"
            if len(present) == 2
            else ("constant" if present else "all_missing")
        )
    return index, missing, [", ".join(g) for g in groups], (), groups, status, None


def _optbinning_sign(name: str, regular: Sequence[Bin], table) -> int | None:
    """Compara los tramos propios con la tabla de optbinning. Devuelve el signo de su WoE respecto a la convención de
    la spec (+1 igual, −1 opuesto), o None si no hay tabla con la que comparar (binarias, constantes)."""
    if table is None:
        return None
    if len(table) != len(regular):
        raise BinningError(
            f"{name}: {len(regular)} tramos propios frente a {len(table)} en optbinning"
        )
    for b, (ne, e, _) in zip(regular, table, strict=True):
        if (b.non_events, b.events) != (ne, e):
            raise BinningError(
                f"{name}, tramo {b.label}: los recuentos no coinciden con los de optbinning"
            )
    ours = np.array([b.woe for b in regular])
    theirs = np.array([w for _, _, w in table])
    if np.allclose(ours, theirs, rtol=0, atol=TOLERANCE):
        return 1
    if np.allclose(ours, -theirs, rtol=0, atol=TOLERANCE):
        return -1
    raise BinningError(
        f"{name}: el WoE de optbinning no sigue ninguna convención conocida"
    )


# --- Comprobaciones -------------------------------------------------------------------------------------------------


def shape_holds(rates: Sequence[float], trend: str) -> bool:
    """¿La tasa de default por tramo respeta la forma? `peak`: sube (o se mantiene) y después baja, un solo máximo."""
    diffs = np.diff(np.asarray(rates, dtype=float))
    if trend == "ascending":
        return bool(np.all(diffs >= -TOLERANCE))
    if trend == "descending":
        return bool(np.all(diffs <= TOLERANCE))
    if trend == "peak":
        falling = np.flatnonzero(diffs < -TOLERANCE)
        return not falling.size or bool(np.all(diffs[falling[0] :] <= TOLERANCE))
    raise ValueError(f"forma desconocida: {trend}")


def check_binning(
    binning: VariableBinning, params: BinningConfig, n_fit_rows: int
) -> None:
    """Lo que la spec exige a cada binning (B01-B04). Falla con la variable y el tramo, sin datos."""
    regular = binning.regular
    rates = [b.event_rate for b in regular]
    if (
        binning.trend is not None
        and len(regular) > 1
        and not shape_holds(rates, binning.trend)
    ):
        raise BinningError(
            f"{binning.name}: la tasa por tramo no respeta la forma {binning.trend}"
        )
    if len(regular) > 1:
        min_rows = math.ceil(params.min_bin_size * n_fit_rows)
        for b in regular:
            if binning.kind == "numeric" and b.rows < min_rows:
                raise BinningError(
                    f"{binning.name}, tramo {b.label}: menos del {params.min_bin_size:.0%} de las filas"
                )
            if b.events < params.min_bin_n_event:
                raise BinningError(
                    f"{binning.name}, tramo {b.label}: menos de {params.min_bin_n_event} eventos"
                )
    for b in regular:
        if b.rows and b.loans < MIN_LOANS:
            raise BinningError(
                f"{binning.name}, tramo {b.label}: menos de {MIN_LOANS} préstamos distintos"
            )


def fit_segment(
    frame: pl.DataFrame,
    params: BinningConfig,
    segment: str,
    names: Sequence[str] | None = None,
) -> SegmentBinning:
    """Binning de las candidatas de configs/ (o solo de `names`) con las filas de `frame`. En la CV, `frame` es el
    train del fold: el binning nunca ve más filas que las que recibe (B10)."""
    y = _target(frame)
    variables = {
        name: fit_variable(
            frame, name, params.kind(name), params.trends.get(name), params
        )
        for name in (params.candidates if names is None else names)
    }
    return SegmentBinning(
        segment=segment,
        rows=frame.height,
        loans=frame[LOAN].n_unique(),
        events=int(y.sum()),
        variables=variables,
        event_loans=frame.filter(pl.Series(y == 1))[LOAN].n_unique(),
    )
