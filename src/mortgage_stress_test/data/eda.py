"""EDA agregado de la Fase 1: figuras PNG y `reports/eda/eda_report.md` (docs/SPEC.md §8).

    uv run python -m mortgage_stress_test.data.eda
    uv run python -m mortgage_stress_test.data.eda --state-years 2017 2020

Lee la tabla de modelización de las dos variantes (`data/processed`), la capa interim (solo para la composición de la
cartera viva) y los embudos ya publicados (`reports/target/funnel_{variante}.csv`). Escribe en `reports/eda/`:

| Figura | Pregunta |
|---|---|
| a `default_rate_by_snapshot.png` | ¿Cómo evoluciona la tasa de default a 12 meses en `main` y en `strict`? |
| b `prepaid_rate_by_snapshot.png` | ¿Y la de prepago? (el riesgo que compite con el default) |
| c `seasoning_curves.png` | ¿Cómo cambia la tasa con la antigüedad, según la época de originación? |
| d `portfolio_composition.png` | ¿Desde cuándo la cartera tiene varios vintages? Sirve para fijar `representative_from` |
| e `default_rate_by_bucket.png` | ¿Discriminan FICO, LTV y DTI? Avance de la Fase 2 |
| f `main_minus_strict_by_state.png` | ¿Dónde pesa la exención de forbearance y desastre? (huracanes 2017, COVID 2020) |
| g `exclusion_funnel_by_year.png` | ¿Por qué se excluyen filas, año a año? |

Junto a cada figura se escribe su tabla en CSV, para que cada punto dibujado se pueda comprobar.

**Solo agregados, con la misma protección que los demás informes (SPEC §5.3).** Cada recuento viaja como
`disclosure.Cell` (filas y préstamos distintos detrás) y se enmascara antes de publicarse. Una tasa cuyo numerador o
cuyo complementario tienen de 1 a 9 préstamos se publica como `<10`, y en la figura es un hueco (`NaN`): **la figura
nunca muestra lo que el CSV no puede mostrar**. Si no, bastaría leer el punto del gráfico para deshacer la supresión.

**Cálculo y dibujo están separados.** `compute_eda` devuelve los recuentos reales (`EdaResults`); `eda_tables` los
enmascara; `write_figures` dibuja solo valores ya publicables. Los tests comprueban las dos primeras sin matplotlib.
"""

import argparse
import csv
import math
import shutil
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb

from mortgage_stress_test.data.config import Config, ConfigError, load_config
from mortgage_stress_test.data.disclosure import (
    COMPLEMENTARY,
    SMALL,
    Cell,
    mask,
    mask_percentage,
    mask_row,
)
from mortgage_stress_test.data.ingest import PARQUET_NAME as INTERIM_PARQUET
from mortgage_stress_test.data.ingest import partition
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.quality_report import (
    InterimError,
    Table,
    available_vintages,
    markdown_table,
    write_table,
)
from mortgage_stress_test.data.target import (
    EXCLUSION_REASONS,
    PARQUET_NAME,
    VARIANTS,
    snapshot_dates,
    table_partition,
)

# --- Criterios del análisis -------------------------------------------------------------------------------------
# Son constantes y no parámetros de configs/: describen cómo se mira la tabla, no cómo se construye el target.

# Regla de `representative_from` (decisión 29): primera fecha con al menos 4 vintages que pesan un 5 % o más de la
# cartera viva. Traduce "cuando ya haya varios vintages anteriores cargados" (SPEC §2.1) a algo medible.
MIN_VINTAGES = 4
MIN_SHARE = 5.0

# Grupos de vintage por época del ciclo hipotecario estadounidense. Cinco grupos caben en la paleta categórica sin
# repetir colores; 27 vintages sueltos no se podrían leer.
VINTAGE_GROUPS: tuple[tuple[str, int, int], ...] = (
    ("1999-2003", 1999, 2003),  # antes del boom; ola de refinanciación de 2001-2003
    ("2004-2008", 2004, 2008),  # boom y crisis
    ("2009-2015", 2009, 2015),  # recuperación y HARP
    ("2016-2019", 2016, 2019),  # expansión
    ("2020-2025", 2020, 2025),  # COVID y subida de tipos
)
OTHER_GROUP = "otros"

# Las curvas de seasoning se cortan en 25 años de antigüedad: más allá casi no quedan préstamos.
MAX_AGE_YEARS = 25

# Tramos de las variables de originación: (etiqueta, límite superior incluido); el último no tiene límite.
# Los cortes siguen los umbrales habituales del sector: FICO 620 (subprime), LTV 80 (seguro hipotecario
# obligatorio), DTI 36 y 43 (límites clásicos y de la regla QM).
NULL_LABEL = "Nulo"
STRUCTURAL_DTI_LABEL = "Nulo estructural (Relief Refinance)"
BUCKETS: dict[str, tuple[tuple[str, int | None], ...]] = {
    "classic_fico": (
        ("<620", 619),
        ("620-659", 659),
        ("660-699", 699),
        ("700-739", 739),
        ("740-779", 779),
        ("≥780", None),
    ),
    "orig_ltv": (
        ("≤60", 60),
        ("61-70", 70),
        ("71-80", 80),
        ("81-90", 90),
        ("91-95", 95),
        (">95", None),
    ),
    "orig_dti": (
        ("≤20", 20),
        ("21-30", 30),
        ("31-36", 36),
        ("37-43", 43),
        ("44-50", 50),
        (">50", None),
    ),
}
# El DTI ausente en Relief Refinance es un nulo por diseño del programa (SPEC §2.6): va en su propia categoría.
STRUCTURAL_NULLS = {
    "orig_dti": (STRUCTURAL_DTI_LABEL, "coalesce(is_relief_refinance, false)")
}

DEFAULT_STATE_YEARS = (2017, 2020)
TOP_STATES = 15

# Celdas del embudo por año: los motivos, las celdas ocultas en el CSV de origen y las filas finales.
HIDDEN = "hidden"
FUNNEL_PARTS = (*EXCLUSION_REASONS, HIDDEN, "final_rows")

# Fecha desde la que se informan forbearance y desastre (SPEC §2.6): antes, main y strict coinciden.
ASSISTANCE_REPORTED_FROM = date(2014, 1, 1)


class InputError(FileNotFoundError):
    """Falta la tabla de modelización o el embudo de alguna variante."""


# --- Recuentos reales -------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rate:
    """Recuentos reales detrás de una tasa: filas, eventos y préstamos distintos de cada parte.

    `event_loans` y `other_loans` pueden sumar más que `loans`: un préstamo con varios snapshots puede tener target 1
    en uno y 0 en otro. Por eso cada parte se protege con sus propios préstamos.
    """

    rows: int
    loans: int
    events: int
    event_loans: int
    other_loans: int

    @property
    def pct(self) -> float | None:
        """Tasa real en %. Sirve para decidir y ordenar, nunca para publicar."""
        return 100.0 * self.events / self.rows if self.rows else None

    def published(self) -> tuple[int | str, int | str, float | str | None]:
        """(filas, eventos, tasa) publicables.

        Eventos y no eventos suman las filas, que también se publican: se protegen como una fila de `mask_row`. Si
        cualquiera de las dos partes queda oculta, la tasa también, porque con ella y las filas se recalcularía.
        """
        total = Cell(self.rows, self.loans)
        if total.is_small:
            return SMALL, SMALL, SMALL
        parts = mask_row(
            {
                "events": Cell(self.events, self.event_loans),
                "others": Cell(self.rows - self.events, self.other_loans),
            },
            total,
        )
        shown = [value for value in parts.values() if isinstance(value, str)]
        if shown:
            rate = SMALL if SMALL in shown else COMPLEMENTARY
        else:
            rate = None if self.pct is None else round(self.pct, 4)
        return mask(total), parts["events"], rate

    def plotted(self) -> float:
        """Valor para la figura: la tasa publicable o `NaN` si está oculta."""
        rate = self.published()[2]
        return rate if isinstance(rate, float) else math.nan


@dataclass(slots=True)
class CompositionRow:
    """Cartera viva en una fecha de snapshot: préstamos con registro y sin baja, por vintage.

    `age_sum` y `age_loans` dan la antigüedad media de los préstamos que ya han pasado su primer pago.
    """

    snapshot_date: date
    live: dict[int, int] = field(default_factory=dict)
    age_sum: int = 0
    age_loans: int = 0

    @property
    def total(self) -> int:
        return sum(self.live.values())

    def share(self, vintage: int) -> float:
        return 100.0 * self.live.get(vintage, 0) / self.total if self.total else 0.0

    @property
    def major_vintages(self) -> int:
        """Vintages que pesan al menos `MIN_SHARE` %."""
        return sum(self.share(v) >= MIN_SHARE for v in self.live)

    def by_group(self) -> dict[str, int]:
        groups = {label: 0 for label, _, _ in VINTAGE_GROUPS}
        for vintage, count in self.live.items():
            label = vintage_group(vintage)
            groups[label] = groups.get(label, 0) + count
        return groups


@dataclass(slots=True)
class FunnelYear:
    """Embudo de un año, reconstruido desde el CSV publicado del target.

    `parts` suma las celdas visibles de sus fechas; `hidden` es lo que el CSV ocultó: candidatas menos visibles.
    Es exacto, porque las candidatas de cada fecha están publicadas. `unreadable_dates` cuenta las fechas cuyas
    candidatas también estaban ocultas (`<10`): no se pueden repartir y quedan fuera.
    """

    year: int
    dates: int = 0
    candidates: int = 0
    parts: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(FUNNEL_PARTS, 0)
    )
    unreadable_dates: int = 0

    def cell(self, value: int) -> Cell:
        """Un préstamo aparece como mucho una vez por fecha, así que detrás de `value` filas hay al menos
        `value / dates` préstamos. Se usa esa cota inferior: es la estimación prudente para la supresión."""
        return Cell(value, -(-value // self.dates) if self.dates else value)


@dataclass(slots=True)
class EdaResults:
    """Recuentos reales de todo el EDA. No se escriben nunca tal cual: pasan por `eda_tables`."""

    by_date: dict[
        str, dict[str, dict[date, Rate]]
    ]  # evento -> variante -> fecha -> tasa
    by_year: dict[str, dict[int, Rate]]  # variante -> año -> tasa de default
    seasoning: dict[
        tuple[str, int], Rate
    ]  # (grupo de vintage, año de antigüedad) -> tasa, en main
    buckets: dict[str, dict[str, Rate]]  # variable -> tramo -> tasa, en main
    states: dict[str, dict[tuple[int, str], Rate]]  # variante -> (año, estado) -> tasa
    forbearance: dict[int, dict[str, Rate | Cell]]  # año -> medida
    composition: list[CompositionRow]
    funnel: dict[str, list[FunnelYear]]  # variante -> años
    state_years: tuple[int, ...]
    representative_from: date | None  # el de configs/, si ya está fijado
    suggested: date | None  # el que propone la regla de `MIN_VINTAGES`

    @property
    def analysis_from(self) -> date | None:
        """Fecha desde la que se agregan las figuras c y e: la de configs/ si existe."""
        return self.representative_from


# --- Lectura ----------------------------------------------------------------------------------------------------


def vintage_group(vintage: int) -> str:
    for label, first, last in VINTAGE_GROUPS:
        if first <= vintage <= last:
            return label
    return OTHER_GROUP


def _group_sql(column: str) -> str:
    whens = " ".join(
        f"WHEN {column} BETWEEN {first} AND {last} THEN {literal(label)}"
        for label, first, last in VINTAGE_GROUPS
    )
    return f"CASE {whens} ELSE {literal(OTHER_GROUP)} END"


def bucket_sql(column: str) -> str:
    """CASE que asigna el tramo de `column`; los nulos estructurales van antes que los nulos sin más."""
    parts = []
    if column in STRUCTURAL_NULLS:
        label, condition = STRUCTURAL_NULLS[column]
        parts.append(f"WHEN {column} IS NULL AND {condition} THEN {literal(label)}")
    parts.append(f"WHEN {column} IS NULL THEN {literal(NULL_LABEL)}")
    for label, upper in BUCKETS[column]:
        if upper is None:
            parts.append(f"ELSE {literal(label)}")
        else:
            parts.append(f"WHEN {column} <= {upper} THEN {literal(label)}")
    return f"CASE {' '.join(parts)} END"


def bucket_labels(column: str) -> list[str]:
    """Tramos en orden de presentación: los numéricos y, al final, los nulos."""
    labels = [label for label, _ in BUCKETS[column]]
    if column in STRUCTURAL_NULLS:
        labels.append(STRUCTURAL_NULLS[column][0])
    return [*labels, NULL_LABEL]


def _rates(
    connection: duckdb.DuckDBPyConnection,
    source: str,
    keys: Sequence[tuple[str, str]],
    event: str,
    where: str = "true",
) -> dict[tuple, Rate]:
    """Tasa de `event` (0/1) por las claves (alias, expresión). Cuenta filas y préstamos distintos de cada parte."""
    select_keys = ", ".join(f"{expression} AS {alias}" for alias, expression in keys)
    rows = connection.execute(
        f"""
        SELECT {select_keys},
               count(*),
               count(DISTINCT loan_id),
               coalesce(sum({event}), 0),
               count(DISTINCT loan_id) FILTER (WHERE {event} = 1),
               count(DISTINCT loan_id) FILTER (WHERE {event} = 0)
        FROM {source}
        WHERE {where}
        GROUP BY ALL
        ORDER BY ALL
        """
    ).fetchall()
    n = len(keys)
    return {tuple(row[:n]): Rate(*(int(v) for v in row[n:])) for row in rows}


def _modeling_source(processed_dir: Path, variant: str) -> str:
    path = table_partition(processed_dir, variant) / PARQUET_NAME
    if not path.exists():
        raise InputError(
            f"Falta la tabla de la variante {variant} en {path.parent}. "
            f"Genérala con: uv run python -m mortgage_stress_test.data.target --variant {variant}"
        )
    return f"read_parquet({literal(path)})"


def _since(column: str, start: date | None) -> str:
    return "true" if start is None else f"{column} >= DATE '{start.isoformat()}'"


def portfolio_composition(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    interim_dir: Path,
    vintages: Sequence[int],
) -> list[CompositionRow]:
    """Cartera viva por vintage en cada fecha de snapshot válida, leyendo interim vintage a vintage.

    Viva = con registro de rendimiento en `t` y sin código de baja en ese mes: es la población P1 y P3, antes de
    aplicar el default previo y la ventana. Se usa interim y no processed porque la pregunta es cómo es la cartera,
    no cuántas filas acaban en la tabla.
    """
    perf = [
        partition(interim_dir, "performance", v) / INTERIM_PARQUET for v in vintages
    ]
    [[start]] = connection.execute(
        f"SELECT min(period) FROM read_parquet([{', '.join(map(literal, perf))}])"
    ).fetchall()
    if start is None:
        return []
    dates = snapshot_dates(config, start).valid
    rows = {d: CompositionRow(d) for d in dates}
    if not dates:
        return []
    in_dates = ", ".join(f"DATE '{d.isoformat()}'" for d in dates)
    for vintage, perf_path in zip(vintages, perf, strict=True):
        orig_path = partition(interim_dir, "origination", vintage) / INTERIM_PARQUET
        found = connection.execute(
            f"""
            SELECT p.period,
                   count(*),
                   coalesce(sum(datediff('month', o.first_payment_date, p.period) + 1)
                            FILTER (WHERE p.period >= o.first_payment_date), 0),
                   count(*) FILTER (WHERE p.period >= o.first_payment_date)
            FROM read_parquet({literal(perf_path)}) AS p
            JOIN read_parquet({literal(orig_path)}) AS o USING (loan_id)
            WHERE p.zero_balance_code IS NULL AND p.period IN ({in_dates})
            GROUP BY p.period
            """
        ).fetchall()
        for period, live, age_sum, age_loans in found:
            row = rows[period]
            row.live[vintage] = int(live)
            row.age_sum += int(age_sum)
            row.age_loans += int(age_loans)
    return [rows[d] for d in dates]


def suggest_representative_from(composition: Iterable[CompositionRow]) -> date | None:
    """Primera fecha con al menos `MIN_VINTAGES` vintages de cuota >= `MIN_SHARE` % (decisión 29)."""
    for row in composition:
        if row.major_vintages >= MIN_VINTAGES:
            return row.snapshot_date
    return None


def funnel_by_year(path: Path) -> list[FunnelYear]:
    """Embudo por año a partir del CSV publicado por el target, sin repetir la clasificación.

    Por fecha, las candidatas menos la suma de celdas visibles es exactamente lo que el CSV ocultó (`hidden`).
    Así no se descubre nada nuevo: cualquiera con el CSV puede hacer la misma resta.
    """
    if not path.exists():
        raise InputError(
            f"Falta {path}. Se genera con: uv run python -m mortgage_stress_test.data.target"
        )
    years: dict[int, FunnelYear] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            year = int(row["snapshot_date"][:4])
            item = years.setdefault(year, FunnelYear(year))
            if not row["candidates"].isdigit():
                item.unreadable_dates += 1
                continue
            item.dates += 1
            candidates = int(row["candidates"])
            item.candidates += candidates
            visible = 0
            for name in (*EXCLUSION_REASONS, "final_rows"):
                if row[name].isdigit():
                    item.parts[name] += int(row[name])
                    visible += int(row[name])
            item.parts[HIDDEN] += candidates - visible
    return [years[y] for y in sorted(years)]


def _forbearance_effect(
    connection: duckdb.DuckDBPyConnection, main_source: str, strict_source: str
) -> dict[int, dict[str, Rate | Cell]]:
    """Efecto de la exención por año de snapshot, comparando las dos tablas fila a fila (SPEC §4.7).

    - `main_only`: filas que solo están en main. Son préstamos que strict ya había dado por impagados (90+ días en
      forbearance o desastre) y main mantiene. Su tasa de default mide, sobre todo, qué pasa al salir de la ayuda.
    - `exempted`: filas comunes con default en strict y no en main: la mora de la ventana estaba eximida.
    - `strict_only`: filas que solo están en strict. Por P1-P6 debe ser 0 (SPEC §4.5); solo puede aparecer por R2/R3:
      p. ej. mora 3 con plan F y después ZBC 96, que strict marca como default (R1 gana a R2) y main excluye por
      `ambiguous_exit`.
    - `forbearance`: filas de main con `in_forbearance` en `t`, y su tasa de default.
    """
    rate_parts = (
        ("main_only", "s.loan_id IS NULL"),
        ("forbearance", "coalesce(m.in_forbearance, false)"),
    )
    cell_parts = (
        ("exempted", "m.default_12m = 0 AND s.default_12m = 1", "m"),
        ("strict_only", "m.loan_id IS NULL", "s"),
    )
    columns = []
    for _, condition in rate_parts:
        columns += [
            f"count(*) FILTER (WHERE {condition})",
            f"count(DISTINCT m.loan_id) FILTER (WHERE {condition})",
            f"coalesce(sum(m.default_12m) FILTER (WHERE {condition}), 0)",
            f"count(DISTINCT m.loan_id) FILTER (WHERE {condition} AND m.default_12m = 1)",
            f"count(DISTINCT m.loan_id) FILTER (WHERE {condition} AND m.default_12m = 0)",
        ]
    for _, condition, side in cell_parts:
        columns += [
            f"count(*) FILTER (WHERE {condition})",
            f"count(DISTINCT {side}.loan_id) FILTER (WHERE {condition})",
        ]
    found = connection.execute(
        f"""
        WITH m AS (SELECT loan_id, snapshot_date, default_12m, in_forbearance FROM {main_source}),
             s AS (SELECT loan_id, snapshot_date, default_12m FROM {strict_source})
        SELECT year(coalesce(m.snapshot_date, s.snapshot_date)) AS year, {", ".join(columns)}
        FROM m FULL OUTER JOIN s ON m.loan_id = s.loan_id AND m.snapshot_date = s.snapshot_date
        GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    result = {}
    for row in found:
        values = [int(v) for v in row[1:]]
        measures: dict[str, Rate | Cell] = {}
        for name, _ in rate_parts:
            measures[name] = Rate(*values[:5])
            values = values[5:]
        for name, _, _ in cell_parts:
            measures[name] = Cell(values[0], values[1])
            values = values[2:]
        result[int(row[0])] = measures
    return result


def compute_eda(
    config: Config,
    interim_dir: Path,
    processed_dir: Path,
    target_report_dir: Path,
    state_years: Sequence[int] = DEFAULT_STATE_YEARS,
) -> EdaResults:
    """Calcula todos los recuentos reales del EDA. Solo lee; no escribe nada fuera de un directorio temporal."""
    sources = {v: _modeling_source(processed_dir, v) for v in VARIANTS}
    funnel = {
        v: funnel_by_year(target_report_dir / f"funnel_{v}.csv") for v in VARIANTS
    }
    vintages = available_vintages(interim_dir)
    start = config.target.representative_from
    years = tuple(sorted(set(state_years)))

    spill = Path(tempfile.mkdtemp(prefix="eda-duckdb-"))
    try:
        with duckdb.connect() as connection:
            # Los cruces de las dos variantes pueden no caber en memoria; DuckDB vuelca a disco aquí.
            connection.execute(f"SET temp_directory = {literal(spill)}")
            connection.execute("SET enable_progress_bar = false")

            date_key = (("snapshot_date", "snapshot_date"),)
            year_key = (("year", "year(snapshot_date)"),)
            by_date = {
                event: {
                    v: {
                        k[0]: r
                        for k, r in _rates(
                            connection, sources[v], date_key, event
                        ).items()
                    }
                    for v in VARIANTS
                }
                for event in ("default_12m", "prepaid_12m")
            }
            by_year = {
                v: {
                    k[0]: r
                    for k, r in _rates(
                        connection, sources[v], year_key, "default_12m"
                    ).items()
                }
                for v in VARIANTS
            }
            seasoning = _rates(
                connection,
                sources["main"],
                (
                    ("vintage_group", _group_sql("vintage")),
                    ("age_year", "(loan_age_months - 1) // 12"),
                ),
                "default_12m",
                f"(loan_age_months - 1) // 12 <= {MAX_AGE_YEARS} AND {_since('snapshot_date', start)}",
            )
            buckets = {
                column: {
                    k[0]: r
                    for k, r in _rates(
                        connection,
                        sources["main"],
                        (("bucket", bucket_sql(column)),),
                        "default_12m",
                        _since("snapshot_date", start),
                    ).items()
                }
                for column in BUCKETS
            }
            in_years = ", ".join(map(str, years)) or "NULL"
            states = {
                v: _rates(
                    connection,
                    sources[v],
                    (
                        ("year", "year(snapshot_date)"),
                        ("state", f"coalesce(property_state, {literal(NULL_LABEL)})"),
                    ),
                    "default_12m",
                    f"year(snapshot_date) IN ({in_years})",
                )
                for v in VARIANTS
            }
            forbearance = _forbearance_effect(
                connection, sources["main"], sources["strict"]
            )
            composition = portfolio_composition(
                connection, config, interim_dir, vintages
            )
    finally:
        shutil.rmtree(spill, ignore_errors=True)

    return EdaResults(
        by_date=by_date,
        by_year=by_year,
        seasoning=seasoning,
        buckets=buckets,
        states=states,
        forbearance=forbearance,
        composition=composition,
        funnel=funnel,
        state_years=years,
        representative_from=start,
        suggested=suggest_representative_from(composition),
    )


# --- Tablas publicables -----------------------------------------------------------------------------------------


def state_difference(
    results: EdaResults,
) -> list[tuple[int, str, Rate | None, Rate | None, float | str]]:
    """(año, estado, tasa main, tasa strict, main − strict en puntos). La diferencia hereda la marca de sus tasas."""
    keys = sorted(set(results.states["main"]) | set(results.states["strict"]))
    rows = []
    for key in keys:
        main_rate = results.states["main"].get(key)
        strict_rate = results.states["strict"].get(key)
        shown = [r.published()[2] if r else None for r in (main_rate, strict_rate)]
        if any(isinstance(s, str) for s in shown):
            diff: float | str = SMALL if SMALL in shown else COMPLEMENTARY
        elif (
            main_rate
            and strict_rate
            and main_rate.pct is not None
            and strict_rate.pct is not None
        ):
            diff = round(main_rate.pct - strict_rate.pct, 4)
        else:
            diff = SMALL  # el estado no tiene filas en una de las variantes: no hay diferencia que publicar
        rows.append((key[0], key[1], main_rate, strict_rate, diff))
    return rows


def _rate_columns(rate: Rate | None) -> tuple[int | str | float | None, ...]:
    return rate.published() if rate else (0, 0, None)


def _composition_tables(rows: Sequence[CompositionRow]) -> dict[str, Table]:
    summary, groups = [], []
    labels = [label for label, _, _ in VINTAGE_GROUPS]
    for row in rows:
        total = Cell(row.total, row.total)
        biggest = max(row.live.values(), default=0)
        mean_age = (
            SMALL
            if Cell(row.age_loans, row.age_loans).is_small
            else (round(row.age_sum / row.age_loans, 1) if row.age_loans else None)
        )
        summary.append(
            (
                row.snapshot_date.isoformat(),
                mask(total),
                sum(1 for v in row.live.values() if v),
                row.major_vintages,
                mask_percentage(Cell(biggest, biggest), total),
                mean_age,
                "sí" if row.major_vintages >= MIN_VINTAGES else "no",
            )
        )
        by_group = row.by_group()
        cells = {label: Cell(count, count) for label, count in by_group.items()}
        shown = mask_row(cells, total)
        groups.append(
            (
                row.snapshot_date.isoformat(),
                mask(total),
                *(
                    shown[label]
                    if isinstance(shown[label], str)
                    else (
                        round(100.0 * by_group[label] / row.total, 2)
                        if row.total
                        else None
                    )
                    for label in labels
                    + ([OTHER_GROUP] if OTHER_GROUP in by_group else [])
                ),
            )
        )
    extra = [OTHER_GROUP] if any(OTHER_GROUP in r.by_group() for r in rows) else []
    return {
        "portfolio_composition": Table(
            (
                "snapshot_date",
                "live_loans",
                "vintages",
                f"vintages_{MIN_SHARE:g}pct",
                "max_share_pct",
                "mean_loan_age_months",
                "meets_rule",
            ),
            summary,
        ),
        "portfolio_by_vintage_group": Table(
            (
                "snapshot_date",
                "live_loans",
                *(f"pct_{label}" for label in labels + extra),
            ),
            groups,
        ),
    }


def _funnel_table(funnel: Mapping[str, Sequence[FunnelYear]]) -> Table:
    rows = []
    for variant, years in funnel.items():
        for item in years:
            total = item.cell(item.candidates)
            shown = mask_row(
                {name: item.cell(item.parts[name]) for name in FUNNEL_PARTS}, total
            )
            rows.append(
                (
                    variant,
                    item.year,
                    item.dates,
                    item.unreadable_dates,
                    mask(total),
                    *(shown[name] for name in FUNNEL_PARTS),
                )
            )
    return Table(
        ("variant", "year", "dates", "unreadable_dates", "candidates", *FUNNEL_PARTS),
        rows,
    )


def eda_tables(results: EdaResults) -> dict[str, Table]:
    """Todas las tablas del EDA, ya enmascaradas. Nombre de fichero -> tabla."""
    dates = sorted(
        set(results.by_date["default_12m"]["main"])
        | set(results.by_date["default_12m"]["strict"])
    )
    by_date = []
    for d in dates:
        columns = []
        for event in ("default_12m", "prepaid_12m"):
            for v in VARIANTS:
                rows_, events, rate = _rate_columns(results.by_date[event][v].get(d))
                columns += (
                    [rows_, events, rate] if event == "default_12m" else [events, rate]
                )
        by_date.append((d.isoformat(), *columns))

    years = sorted(set(results.by_year["main"]) | set(results.by_year["strict"]))
    by_year = []
    for y in years:
        main_rate, strict_rate = (results.by_year[v].get(y) for v in VARIANTS)
        main_shown, strict_shown = _rate_columns(main_rate), _rate_columns(strict_rate)
        diff: float | str | None
        if isinstance(main_shown[2], float) and isinstance(strict_shown[2], float):
            diff = round(main_shown[2] - strict_shown[2], 4)
        else:
            diff = main_shown[2] if isinstance(main_shown[2], str) else strict_shown[2]
        by_year.append((y, *main_shown, *strict_shown, diff))

    seasoning = [
        (group, age, *rate.published())
        for (group, age), rate in sorted(results.seasoning.items())
    ]
    buckets = [
        (column, label, *_rate_columns(results.buckets[column].get(label)))
        for column in BUCKETS
        for label in bucket_labels(column)
    ]
    states = [
        (year, state, *_rate_columns(m)[::2], *_rate_columns(s)[::2], diff)
        for year, state, m, s, diff in state_difference(results)
    ]
    forbearance = []
    for year, measures in sorted(results.forbearance.items()):
        main_only, fb = measures["main_only"], measures["forbearance"]
        forbearance.append(
            (
                year,
                *main_only.published(),
                mask(measures["exempted"]),
                mask(measures["strict_only"]),
                *fb.published(),
            )
        )

    return {
        "default_rate_by_snapshot": Table(
            (
                "snapshot_date",
                "rows_main",
                "defaults_main",
                "default_rate_main",
                "rows_strict",
                "defaults_strict",
                "default_rate_strict",
                "prepaid_main",
                "prepaid_rate_main",
                "prepaid_strict",
                "prepaid_rate_strict",
            ),
            by_date,
        ),
        "default_rate_by_year": Table(
            (
                "year",
                "rows_main",
                "defaults_main",
                "default_rate_main",
                "rows_strict",
                "defaults_strict",
                "default_rate_strict",
                "diff_pp",
            ),
            by_year,
        ),
        "seasoning_curves": Table(
            ("vintage_group", "age_year", "rows", "defaults", "default_rate"), seasoning
        ),
        "default_rate_by_bucket": Table(
            ("field", "bucket", "rows", "defaults", "default_rate"), buckets
        ),
        "main_minus_strict_by_state": Table(
            (
                "year",
                "state",
                "rows_main",
                "default_rate_main",
                "rows_strict",
                "default_rate_strict",
                "diff_pp",
            ),
            states,
        ),
        "forbearance_effect": Table(
            (
                "year",
                "main_only_rows",
                "main_only_defaults",
                "main_only_default_rate",
                "exempted_defaults",
                "strict_only_rows",
                "forbearance_rows",
                "forbearance_defaults",
                "forbearance_default_rate",
            ),
            forbearance,
        ),
        **_composition_tables(results.composition),
        "exclusion_funnel_by_year": _funnel_table(results.funnel),
    }


# --- Figuras ----------------------------------------------------------------------------------------------------

# Paleta categórica validada (skill dataviz, modo claro), en orden fijo: el color sigue a la entidad, no al rango.
SERIES = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
)
VARIANT_COLORS = {"main": SERIES[0], "strict": SERIES[1]}
NEUTRAL = "#9c9c9c"
TEXT = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e5e5e5"
POSITIVE, NEGATIVE = "#ec4647", "#257de0"  # par divergente rojo-azul para main − strict

FIGURES = {
    "a": "default_rate_by_snapshot.png",
    "b": "prepaid_rate_by_snapshot.png",
    "c": "seasoning_curves.png",
    "d": "portfolio_composition.png",
    "e": "default_rate_by_bucket.png",
    "f": "main_minus_strict_by_state.png",
    "g": "exclusion_funnel_by_year.png",
}

REASON_LABELS = {
    "before_first_payment": "antes del primer pago",
    "terminated_at_snapshot": "baja en t",
    "prior_default": "default previo",
    "unknown_status_at_snapshot": "estado desconocido en t",
    "harp_excluded": "HARP excluido",
    "ambiguous_exit": "salida ambigua",
    "too_many_unknown_months": "meses desconocidos",
    HIDDEN: "ocultas (<10)",
}


def _pyplot():
    """matplotlib con el backend Agg: sin pantalla, igual en Windows que en CI."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "font.size": 9,
            "axes.edgecolor": TEXT_SECONDARY,
            "axes.labelcolor": TEXT,
            "axes.titlesize": 11,
            "axes.titleweight": "bold",
            "axes.titlelocation": "left",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.grid.axis": "y",
            "grid.color": GRID,
            "grid.linewidth": 0.8,
            "xtick.color": TEXT_SECONDARY,
            "ytick.color": TEXT_SECONDARY,
            "lines.linewidth": 2,
            "legend.frameon": False,
            "axes.axisbelow": True,  # la rejilla, detrás de las barras
        }
    )
    return plt


def _save(fig, path: Path) -> None:
    # Sin metadatos de versión ni fecha: dos ejecuciones dan el mismo fichero.
    fig.savefig(path, dpi=150, bbox_inches="tight", metadata={"Software": None})
    fig.clf()


def _note(fig, text: str) -> None:
    """Nota al pie, debajo de todo lo dibujado (también de las etiquetas giradas del eje x)."""
    fig.canvas.draw()
    box = fig.get_tightbbox(fig.canvas.get_renderer())
    fig.text(0.01, box.y0 / fig.get_figheight() - 0.01, text, fontsize=7.5, color=TEXT_SECONDARY,
             ha="left", va="top")  # fmt: skip


def _shade_unrepresentative(ax, results: EdaResults, first: date) -> None:
    start = results.representative_from or results.suggested
    if start is None or start <= first:
        return
    label = "fijado" if results.representative_from else "sugerido"
    ax.axvspan(first, start, color=NEUTRAL, alpha=0.12, linewidth=0)
    ax.annotate(
        f"no representativo\n(representative_from {label}: {start:%Y-%m})",
        xy=(first, 1), xycoords=("data", "axes fraction"), xytext=(4, -4), textcoords="offset points",
        fontsize=7.5, color=TEXT_SECONDARY, va="top",
    )  # fmt: skip


def _assistance_line(ax) -> None:
    ax.axvline(
        ASSISTANCE_REPORTED_FROM, color=TEXT_SECONDARY, linewidth=1, linestyle=":"
    )
    ax.annotate(
        "forbearance y desastre\ninformados desde 2014-01",
        xy=(ASSISTANCE_REPORTED_FROM, 1), xycoords=("data", "axes fraction"), xytext=(4, -4),
        textcoords="offset points", fontsize=7.5, color=TEXT_SECONDARY, va="top",
    )  # fmt: skip


def _figure_rates_by_date(
    plt, results: EdaResults, event: str, title: str, path: Path
) -> None:
    fig, ax = plt.subplots(figsize=(9, 4.2))
    series = results.by_date[event]
    dates = sorted(set(series["main"]) | set(series["strict"]))
    if dates:
        _shade_unrepresentative(ax, results, dates[0])
        if dates[0] < ASSISTANCE_REPORTED_FROM < dates[-1]:
            _assistance_line(ax)
    # strict debajo y más gruesa, main encima: antes de 2014 coinciden y así se ven las dos.
    for variant in ("strict", "main"):
        ys = [
            series[variant][d].plotted() if d in series[variant] else math.nan
            for d in dates
        ]
        width = 1.6 if variant == "main" else 2.8
        ax.plot(
            dates, ys, color=VARIANT_COLORS[variant], linewidth=width, label=variant
        )
    ax.set_title(title)
    ax.set_ylabel("% de filas de la tabla")
    ax.set_ylim(bottom=0)
    handles, labels = ax.get_legend_handles_labels()
    ax.legend(handles[::-1], labels[::-1], loc="upper right")
    _note(
        fig,
        "Fecha = snapshot t; la ventana es t+1…t+12. Huecos: celdas con menos de 10 préstamos.",
    )
    _save(fig, path)
    plt.close(fig)


def _figure_seasoning(plt, results: EdaResults, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(9, 4.2))
    groups = [label for label, _, _ in VINTAGE_GROUPS]
    ages = range(MAX_AGE_YEARS + 1)
    for color, group in zip(SERIES, groups, strict=False):
        ys = [
            results.seasoning[(group, age)].plotted()
            if (group, age) in results.seasoning
            else math.nan
            for age in ages
        ]
        if all(math.isnan(y) for y in ys):
            continue
        ax.plot(list(ages), ys, color=color, label=f"vintages {group}")
    ax.set_title("Tasa de default_12m por antigüedad del préstamo (variante main)")
    ax.set_xlabel("Años desde el primer pago en el snapshot")
    ax.set_ylabel("% de filas")
    ax.set_ylim(bottom=0)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(loc="upper right")
    since = f" desde {results.analysis_from:%Y-%m}" if results.analysis_from else ""
    _note(
        fig,
        f"Todas las fechas de snapshot{since}. Cada grupo mezcla vintages: la curva combina edad y ciclo.",
    )
    _save(fig, path)
    plt.close(fig)


def _figure_composition(
    plt, results: EdaResults, tables: Mapping[str, Table], path: Path
) -> None:
    from matplotlib.ticker import MaxNLocator

    fig, (top, bottom) = plt.subplots(
        2,
        1,
        figsize=(9, 6),
        sharex=True,
        gridspec_kw={"height_ratios": [3, 1.3], "hspace": 0.15},
    )
    groups_table = tables["portfolio_by_vintage_group"]
    labels = [name.removeprefix("pct_") for name in groups_table.header[2:]]
    visible = [
        row for row in groups_table.rows if all(isinstance(v, float) for v in row[2:])
    ]
    dates = [date.fromisoformat(row[0]) for row in visible]
    if dates:
        shares = [[row[2 + i] for row in visible] for i in range(len(labels))]
        colors = [*SERIES[: len(VINTAGE_GROUPS)], NEUTRAL][: len(labels)]
        # Un hueco blanco de 2 px entre capas, como pide la especificación de marcas para áreas apiladas.
        top.stackplot(dates, shares, labels=[f"vintages {lab}" for lab in labels], colors=colors,
                      edgecolor="white", linewidth=0.6)  # fmt: skip
        top.set_ylim(0, 100)
        top.legend(loc="upper left", bbox_to_anchor=(1.01, 1))
    top.set_title("Composición de la cartera viva por vintage")
    top.set_ylabel("% de préstamos vivos")

    rows = results.composition
    xs = [r.snapshot_date for r in rows]
    bottom.step(xs, [r.major_vintages for r in rows], where="post", color=SERIES[0])
    bottom.axhline(MIN_VINTAGES, color=TEXT_SECONDARY, linewidth=1, linestyle="--")
    bottom.set_ylabel(f"vintages ≥ {MIN_SHARE:g} %")
    bottom.yaxis.set_major_locator(MaxNLocator(integer=True))
    if results.suggested:
        for ax in (top, bottom):
            ax.axvline(results.suggested, color=TEXT, linewidth=1)
        bottom.annotate(f"sugerido: {results.suggested:%Y-%m}", xy=(results.suggested, 1),
                        xycoords=("data", "axes fraction"), xytext=(4, -2), textcoords="offset points",
                        va="top", fontsize=8, color=TEXT)  # fmt: skip
    omitted = len(groups_table.rows) - len(visible)
    note = f"Regla: primera fecha con ≥ {MIN_VINTAGES} vintages de cuota ≥ {MIN_SHARE:g} %."
    if omitted:
        note += f" {omitted} fechas sin dibujar por celdas ocultas."
    _note(fig, note)
    _save(fig, path)
    plt.close(fig)


def _figure_buckets(plt, results: EdaResults, path: Path) -> None:
    titles = {
        "classic_fico": "FICO",
        "orig_ltv": "LTV original (%)",
        "orig_dti": "DTI original (%)",
    }
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2), sharey=True)
    for ax, column in zip(axes, BUCKETS, strict=True):
        labels = bucket_labels(column)
        values = [
            results.buckets[column][label].plotted()
            if label in results.buckets[column]
            else math.nan
            for label in labels
        ]
        colors = [
            SERIES[0] if label in dict(BUCKETS[column]) else NEUTRAL for label in labels
        ]
        heights = [0 if math.isnan(v) else v for v in values]
        positions = range(len(labels))
        ax.bar(
            positions, heights, color=colors, width=0.7, edgecolor="white", linewidth=1
        )
        for x, v in zip(positions, values, strict=True):
            text = "oculto" if math.isnan(v) else f"{v:.1f}"
            ax.annotate(text, xy=(x, 0 if math.isnan(v) else v), xytext=(0, 2), textcoords="offset points",
                        ha="center", fontsize=7.5, color=TEXT)  # fmt: skip
        short = [
            label.replace(" (Relief Refinance)", "\n(Relief Ref.)") for label in labels
        ]
        ax.set_xticks(list(positions), short, rotation=45, ha="right")
        ax.set_title(titles[column])
    axes[0].set_ylabel("% de filas con default_12m = 1")
    since = f" desde {results.analysis_from:%Y-%m}" if results.analysis_from else ""
    fig.suptitle(f"Tasa de default por tramo (variante main, snapshots{since or ' de todas las fechas'})",
                 x=0.01, ha="left", fontweight="bold")  # fmt: skip
    _note(
        fig,
        "Gris: nulos; el DTI de las Relief Refinance falta por diseño (SPEC §2.6).",
    )
    _save(fig, path)
    plt.close(fig)


def _figure_states(plt, results: EdaResults, path: Path) -> None:
    years = results.state_years or (0,)
    fig, axes = plt.subplots(
        1, len(years), figsize=(5.5 * len(years), 5), squeeze=False
    )
    rows = state_difference(results)
    hidden_by_year = []
    for ax, year in zip(axes[0], years, strict=True):
        visible = [
            (state, diff)
            for y, state, _, _, diff in rows
            if y == year and isinstance(diff, float)
        ]
        hidden = sum(1 for y, *_, diff in rows if y == year and isinstance(diff, str))
        visible.sort(key=lambda item: (-abs(item[1]), item[0]))
        top = list(reversed(visible[:TOP_STATES]))
        ys = range(len(top))
        ax.barh(list(ys), [d for _, d in top], color=[POSITIVE if d > 0 else NEGATIVE for _, d in top],
                height=0.7, edgecolor="white", linewidth=1)  # fmt: skip
        ax.set_yticks(list(ys), [s for s, _ in top])
        for y, (_, d) in zip(ys, top, strict=True):
            ax.annotate(f"{d:+.2f}", xy=(d, y), xytext=(3 if d >= 0 else -3, 0), textcoords="offset points",
                        ha="left" if d >= 0 else "right", va="center", fontsize=7.5, color=TEXT)  # fmt: skip
        ax.axvline(0, color=TEXT_SECONDARY, linewidth=1)
        # Eje simétrico: el 0 en el centro, como corresponde a una diferencia con signo, y sitio para las etiquetas.
        limit = 1.3 * max((abs(d) for _, d in top), default=0) or 1.0
        ax.set_xlim(-limit, limit)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", visible=True)
        ax.set_title(f"Snapshots de {year}")
        ax.set_xlabel("main − strict (puntos de tasa de default)")
        hidden_by_year.append(f"{year}: {hidden}")
    fig.suptitle("Efecto de eximir la mora en forbearance y desastre, por estado", x=0.01, ha="left",
                 fontweight="bold")  # fmt: skip
    _note(
        fig,
        f"{TOP_STATES} estados con mayor |diferencia| por año. Estados con alguna tasa oculta (<10): "
        + ", ".join(hidden_by_year)
        + ".",
    )
    _save(fig, path)
    plt.close(fig)


def _figure_funnel(plt, results: EdaResults, path: Path) -> None:
    fig, axes = plt.subplots(1, len(VARIANTS), figsize=(12, 4.5), sharey=True)
    parts = (*EXCLUSION_REASONS, HIDDEN)
    colors = {**dict(zip(EXCLUSION_REASONS, SERIES, strict=False)), HIDDEN: NEUTRAL}
    for ax, variant in zip(axes, VARIANTS, strict=True):
        years = results.funnel[variant]
        xs = [item.year for item in years]
        bottoms = [0.0] * len(years)
        for part in parts:
            heights = []
            for item in years:
                total = item.cell(item.candidates)
                shown = mask_row(
                    {n: item.cell(item.parts[n]) for n in FUNNEL_PARTS}, total
                )
                value = shown[part]
                ok = not isinstance(value, str) and item.candidates
                heights.append(
                    100.0 * item.parts[part] / item.candidates if ok else 0.0
                )
            if any(heights):
                ax.bar(xs, heights, bottom=bottoms, color=colors[part], label=REASON_LABELS[part],
                       width=0.8, edgecolor="white", linewidth=0.6)  # fmt: skip
            bottoms = [b + h for b, h in zip(bottoms, heights, strict=True)]
        ax.set_title(f"Variante {variant}")
        ax.set_xlabel("Año del snapshot")
    axes[0].set_ylabel("% de candidatas excluidas")
    handles, labels = axes[0].get_legend_handles_labels()
    for ax in axes[1:]:
        for h, lab in zip(*ax.get_legend_handles_labels(), strict=True):
            if lab not in labels:
                handles.append(h)
                labels.append(lab)
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.99, 0.9))
    fig.suptitle("Embudo de exclusiones por año", x=0.01, ha="left", fontweight="bold")
    _note(
        fig,
        "Desde reports/target/funnel_*.csv. Segmentos ocultos por la supresión: no se dibujan.",
    )
    _save(fig, path)
    plt.close(fig)


def write_figures(
    results: EdaResults, tables: Mapping[str, Table], output_dir: Path
) -> None:
    plt = _pyplot()
    _figure_rates_by_date(plt, results, "default_12m", "Tasa de default a 12 meses por fecha de snapshot",
                          output_dir / FIGURES["a"])  # fmt: skip
    _figure_rates_by_date(plt, results, "prepaid_12m", "Tasa de prepago a 12 meses por fecha de snapshot",
                          output_dir / FIGURES["b"])  # fmt: skip
    _figure_seasoning(plt, results, output_dir / FIGURES["c"])
    _figure_composition(plt, results, tables, output_dir / FIGURES["d"])
    _figure_buckets(plt, results, output_dir / FIGURES["e"])
    _figure_states(plt, results, output_dir / FIGURES["f"])
    _figure_funnel(plt, results, output_dir / FIGURES["g"])


# --- Informe ----------------------------------------------------------------------------------------------------


def _peak(rates: Mapping[date, Rate]) -> tuple[date, float] | None:
    visible = [
        (d, r.plotted()) for d, r in rates.items() if not math.isnan(r.plotted())
    ]
    return max(visible, key=lambda item: item[1]) if visible else None


def _pct(value: float) -> str:
    return f"{value:.2f}".replace(".", ",") + " %"


def eda_markdown(results: EdaResults, tables: Mapping[str, Table]) -> str:
    """Resumen en Markdown. Toda cifra del texto sale de una tabla ya enmascarada o de una tasa publicable."""
    lines = [
        "# EDA agregado de la Fase 1",
        "",
        "Generado con `uv run python -m mortgage_stress_test.data.eda`. Reglas: `docs/SPEC.md` §8.",
        "",
        "**Cómo leer las celdas ocultas.** `<10`: hay entre 1 y 9 préstamos detrás. `*`: celda oculta para que no se",
        "pueda calcular otra por diferencia. Una tasa hereda la marca de sus recuentos, y en las figuras es un hueco.",
        "",
        "**La muestra no pondera por volumen** (SPEC §2.1): cada vintage aporta unos 50.000 préstamos, se originaran",
        "muchos o pocos. Las tasas agregadas no son las de la cartera real de Freddie Mac.",
        "",
    ]

    # a y b
    lines += [
        "## a. Tasa de default por fecha de snapshot: main frente a strict",
        "",
        f"![a]({FIGURES['a']})",
        "",
    ]
    for variant in VARIANTS:
        if peak := _peak(results.by_date["default_12m"][variant]):
            lines.append(
                f"- Máximo de `{variant}`: {_pct(peak[1])} en el snapshot {peak[0]:%Y-%m}."
            )
    lines += [
        "",
        "Antes de 2014 las dos variantes coinciden, porque la ayuda no se informa (SPEC §4.5). Tasa anual:",
        "",
        *markdown_table(
            tables["default_rate_by_year"],
            {
                "year": "Año",
                "rows_main": "Filas main",
                "defaults_main": "Defaults main",
                "default_rate_main": "% main",
                "rows_strict": "Filas strict",
                "defaults_strict": "Defaults strict",
                "default_rate_strict": "% strict",
                "diff_pp": "main − strict (pp)",
            },
        ),
        "Detalle por fecha: [default_rate_by_snapshot.csv](default_rate_by_snapshot.csv).",
        "",
        "## b. Tasa de prepago por fecha de snapshot",
        "",
        f"![b]({FIGURES['b']})",
        "",
    ]
    if peak := _peak(results.by_date["prepaid_12m"]["main"]):
        lines.append(
            f"- Máximo de `main`: {_pct(peak[1])} en el snapshot {peak[0]:%Y-%m}. El prepago compite con el default:"
        )
        lines += ["  un préstamo que se refinancia ya no puede impagar.", ""]

    # c
    since = (
        f"desde {results.analysis_from:%Y-%m}"
        if results.analysis_from
        else "de todas las fechas"
    )
    lines += [
        "## c. Curvas de seasoning por grupo de vintage",
        "",
        f"![c]({FIGURES['c']})",
        "",
        f"Variante `main`, snapshots {since}. Cada punto es la tasa de default a 12 meses de los préstamos que tenían",
        "esa antigüedad en el snapshot. Datos: [seasoning_curves.csv](seasoning_curves.csv).",
        "",
    ]

    # d
    lines += [
        "## d. Composición de la cartera y `representative_from`",
        "",
        f"![d]({FIGURES['d']})",
        "",
    ]
    rule = f"primera fecha con al menos {MIN_VINTAGES} vintages que pesan un {MIN_SHARE:g} % o más de la cartera viva"
    if results.suggested:
        lines.append(
            f"- **Valor sugerido: `{results.suggested:%Y-%m}`** ({rule}; decisión 29)."
        )
    else:
        lines.append(f"- Ninguna fecha cumple la regla ({rule}).")
    configured = (
        f"`{results.representative_from:%Y-%m}`"
        if results.representative_from
        else "sin fijar (`null`)"
    )
    lines += [f"- Valor en `configs/phase1.yaml`: {configured}.", ""]
    composition = tables["portfolio_composition"]
    around = [row for row in composition.rows if row[-1] == "sí"][:1]
    first_rows = composition.rows[: min(len(composition.rows), 16)]
    shown = first_rows + [row for row in around if row not in first_rows]
    lines += [
        "Primeras fechas (todas en [portfolio_composition.csv](portfolio_composition.csv)):",
        "",
        *markdown_table(
            Table(composition.header, shown),
            {
                "snapshot_date": "Snapshot",
                "live_loans": "Préstamos vivos",
                "vintages": "Vintages",
                f"vintages_{MIN_SHARE:g}pct": f"Vintages ≥ {MIN_SHARE:g} %",
                "max_share_pct": "Cuota máx. (%)",
                "mean_loan_age_months": "Antigüedad media (meses)",
                "meets_rule": "Cumple",
            },
        ),
    ]

    # e
    lines += [
        "## e. Tasa de default por tramos de FICO, LTV y DTI",
        "",
        f"![e]({FIGURES['e']})",
        "",
        "El DTI ausente en Relief Refinance es un nulo estructural y va en su propia categoría: imputarlo con la",
        "mediana mezclaría un programa de refinanciación con prestatarios sin dato (SPEC §2.6).",
        "",
        *markdown_table(
            tables["default_rate_by_bucket"],
            {
                "field": "Variable",
                "bucket": "Tramo",
                "rows": "Filas",
                "defaults": "Defaults",
                "default_rate": "% default",
            },
        ),
    ]

    # f
    lines += [
        "## f. Diferencia main − strict por estado",
        "",
        f"![f]({FIGURES['f']})",
        "",
        "Hipótesis: en 2017 la diferencia se concentra en TX y FL (huracanes Harvey e Irma, agosto y septiembre); en",
        "2020 es general (COVID). Una diferencia negativa significa que main conserva préstamos con forbearance que",
        "strict ya había excluido por default previo, y que una parte de ellos acaba en default.",
        "",
    ]
    for year in results.state_years:
        ranked = sorted(
            (
                (s, d)
                for y, s, _, _, d in state_difference(results)
                if y == year and isinstance(d, float)
            ),
            key=lambda item: -abs(item[1]),
        )[:5]
        if ranked:
            listed = ", ".join(
                f"{s} ({d:+.2f} pp)".replace(".", ",") for s, d in ranked
            )
            lines.append(f"- {year}, mayores |diferencias|: {listed}.")
    lines += [
        "",
        "Detalle: [main_minus_strict_by_state.csv](main_minus_strict_by_state.csv).",
        "",
    ]

    # Forbearance
    lines += [
        "## Efecto de salir del forbearance (SPEC §4.7)",
        "",
        "Comparación fila a fila de las dos tablas por año de snapshot. *Solo en main*: préstamos que strict ya daba",
        "por impagados (mora de 90+ días con ayuda) y main mantiene; su tasa de default mide sobre todo qué ocurre al",
        "terminar la ayuda. *Exentos*: filas comunes con default en strict y no en main. *Solo en strict*: por P1-P6",
        "debe ser 0 (SPEC §4.5); solo aparece por R2/R3, cuando strict ve un default antes de una salida ambigua o de",
        "meses desconocidos que en main excluyen la fila.",
        "",
        *markdown_table(
            tables["forbearance_effect"],
            {
                "year": "Año",
                "main_only_rows": "Solo en main",
                "main_only_defaults": "Defaults",
                "main_only_default_rate": "% default",
                "exempted_defaults": "Exentos",
                "strict_only_rows": "Solo en strict",
                "forbearance_rows": "En forbearance en t",
                "forbearance_defaults": "Defaults",
                "forbearance_default_rate": "% default",
            },
        ),
        "Limitación: no se distingue si el préstamo se regulariza después con un aplazamiento del pago",
        "(`payment_deferral_flag`); esa medida fina necesitaría seguir cada préstamo en interim y queda para la Fase 2.",
        "",
    ]

    # g
    lines += [
        "## g. Embudo de exclusiones por año",
        "",
        f"![g]({FIGURES['g']})",
        "",
        "Se reconstruye desde los embudos publicados: por fecha, *ocultas* = candidatas − celdas visibles. Por año, cada",
        "celda se vuelve a proteger suponiendo el mínimo de préstamos posible (un préstamo por fecha).",
        "",
        *markdown_table(tables["exclusion_funnel_by_year"]),
    ]
    return "\n".join(lines).rstrip() + "\n"


def write_eda(results: EdaResults, output_dir: Path) -> dict[str, Table]:
    """Escribe CSV, figuras y `eda_report.md`. Devuelve las tablas publicadas."""
    output_dir.mkdir(parents=True, exist_ok=True)
    tables = eda_tables(results)
    for name, table in tables.items():
        write_table(table, output_dir / f"{name}.csv")
    write_figures(results, tables, output_dir)
    (output_dir / "eda_report.md").write_text(
        eda_markdown(results, tables), encoding="utf-8", newline="\n"
    )
    return tables


# --- Terminal ---------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.data.eda",
        description="Genera las figuras y el informe agregado del EDA de la Fase 1.",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase1.yaml"))
    parser.add_argument("--interim-dir", type=Path, default=Path("data/interim"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument(
        "--target-report-dir", type=Path, default=Path("reports/target")
    )
    parser.add_argument("--output-dir", type=Path, default=Path("reports/eda"))
    parser.add_argument(
        "--state-years",
        type=int,
        nargs="+",
        default=list(DEFAULT_STATE_YEARS),
        metavar="YYYY",
        help="años de snapshot de la figura f (por defecto, 2017 y 2020)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. Devuelve 0 si escribe el informe y 2 si falta alguna entrada o no se pudo escribir."""
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
        results = compute_eda(
            config,
            args.interim_dir,
            args.processed_dir,
            args.target_report_dir,
            args.state_years,
        )
    except (ConfigError, InterimError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo leer las entradas ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    try:
        write_eda(results, args.output_dir)
    except OSError as error:
        print(
            f"Error: no se pudo escribir en {args.output_dir} ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    # Solo ASCII en la terminal: la consola de Windows (cp1252) no puede imprimir "≥".
    suggested = f"{results.suggested:%Y-%m}" if results.suggested else "ninguno"
    print(
        f"representative_from sugerido: {suggested} (regla: >= {MIN_VINTAGES} vintages de cuota >= {MIN_SHARE:g} %)"
    )
    print(f"Informe en {args.output_dir / 'eda_report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
