"""Informe de calidad de la capa interim: cobertura, distribuciones y avisos W2-W10 (docs/SPEC.md §5.2 y §5.3).

    uv run python -m mortgage_stress_test.data.quality_report
    uv run python -m mortgage_stress_test.data.quality_report --vintages 2007 2008

Escribe tablas CSV y un resumen `quality_report.md` en `reports/quality/`. Solo salen agregados: cada recuento viaja
con los préstamos que tiene detrás (`Cell`) y se enmascara antes de llegar a una tabla. El estado OK o AVISO sí se
decide con los valores reales.

Los vintages se procesan de uno en uno y sus recuentos se suman. Así, la memoria necesaria depende del vintage más
grande y no de toda la historia. La suma es correcta porque un préstamo pertenece a un único vintage (Q4).
"""

import argparse
import csv
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any

import duckdb

from mortgage_stress_test.data.config import Config, ConfigError, load_config
from mortgage_stress_test.data.disclosure import (
    COMPLEMENTARY,
    MIN_LOANS,
    SMALL,
    Cell,
    mask,
    mask_percentage,
    mask_row,
    percentage,
)
from mortgage_stress_test.data.ingest import PARQUET_NAME, partition
from mortgage_stress_test.data.quality import ZERO_BALANCE_CODES, literal

OK, WARNING, NOT_EVALUABLE = "OK", "AVISO", "NO EVALUABLE"

# Bajas con liquidación de pérdidas: solo en ellas se esperan los campos de pérdidas.
LOSS_CODES = ("02", "03", "09", "15")
_IS_LOSS_EXIT = f"zero_balance_code IN ({', '.join(map(literal, LOSS_CODES))})"
_EXIT_YEAR = "year(coalesce(zero_balance_date, period))"

# Mora XX estructural: el mes anterior al primer pago. Desde el cambio de ciclo de 10/2025 se informa como XX (antes,
# como 00). No es un estado perdido: el préstamo aún no debía nada (docs/decisions/0001, decisión 18).
XX_STRUCTURAL = "period < first_payment_date"
XX_REAL = f"delinquency_code IS NULL AND NOT coalesce({XX_STRUCTURAL}, false)"

# VantageScore 4.0 está vacío en todos los vintages de la Release 48 (1999-2025). Si una release futura lo informa,
# este límite hará que la cobertura de los vintages nuevos se mida como la de cualquier otro campo.
VANTAGE_LAST_EMPTY_VINTAGE = 2025


@dataclass(frozen=True, slots=True)
class Field:
    """Un campo cuya cobertura se mide.

    `structural` es la condición SQL con la que un nulo es estructural: falta por diseño, no por mala calidad.
    """

    name: str
    structural: str = "false"
    reason: str = ""


ORIGINATION_FIELDS = (
    Field("classic_fico"),
    Field(
        "vantage_score",
        f"vintage <= {VANTAGE_LAST_EMPTY_VINTAGE}",
        f"No se informa en ningún vintage hasta {VANTAGE_LAST_EMPTY_VINTAGE}",
    ),
    Field("orig_ltv"),
    Field("orig_cltv"),
    Field(
        "orig_dti",
        "relief_refinance_indicator = 'Y'",
        "Refinanciaciones de ayuda: el programa no informa el DTI",
    ),
    Field("orig_upb"),
    Field("orig_interest_rate"),
    Field("orig_loan_term"),
    Field("first_payment_date"),
    Field("mi_pct"),
    Field("num_units"),
    Field("num_borrowers"),
    Field("first_time_homebuyer"),
    Field("occupancy_status"),
    Field("property_type"),
    Field("loan_purpose"),
    Field("channel"),
    Field("property_state"),
    Field("msa"),
    Field("zip3"),
    Field("relief_refinance_indicator"),
    Field("property_valuation_method", "vintage < 2017", "Solo se informa desde 2017"),
)

_NO_LOSS = "Solo aplica a bajas con código 02, 03, 09 o 15"


def performance_fields(cutoff: date) -> tuple[Field, ...]:
    """Campos de rendimiento. `actual_loss` depende del fin de los datos: los tres últimos meses no la traen."""
    recent = f"period > DATE '{cutoff}' - INTERVAL 3 MONTH"
    no_loss = f"NOT coalesce({_IS_LOSS_EXIT}, false)"
    help_reason = "Antes de 2014 no se informa; después, vacío significa que no hay"
    return (
        Field("current_upb"),
        Field(
            "delinquency_code",
            XX_STRUCTURAL,
            "Mes anterior al primer pago: desde 10/2025 llega como XX",
        ),
        Field("remaining_months"),
        Field("current_interest_rate"),
        Field("ddlpi"),
        Field("eltv", "period < DATE '2017-04-01'", "Solo se informa desde 04/2017"),
        Field("assistance_plan", "true", help_reason),
        Field("disaster_flag", "true", help_reason),
        Field("zero_balance_date", "zero_balance_code IS NULL", "Solo aplica a bajas"),
        Field(
            "zero_balance_removal_upb",
            "zero_balance_code IS NULL",
            "Solo aplica a bajas",
        ),
        Field("net_sales_proceeds", no_loss, _NO_LOSS),
        Field("mi_recoveries", no_loss, _NO_LOSS),
        Field("non_mi_recoveries", no_loss, _NO_LOSS),
        Field("total_expenses", no_loss, _NO_LOSS),
        Field(
            "actual_loss",
            f"{no_loss} OR {recent}",
            f"{_NO_LOSS}, y falta en los tres últimos meses de datos",
        ),
    )


# Distribución de la mora. XX incluye el código vacío: interim guarda ambos como NULL.
DELINQUENCY_BUCKETS = {
    "00": "delinquency_months = 0",
    "01": "delinquency_months = 1",
    "02": "delinquency_months = 2",
    "03+": "delinquency_months >= 3",
    "RA": "delinquency_code = 'RA'",
    "XX": "delinquency_code IS NULL",
}

# W2: campo -> condición de fuera de rango. Con un nulo, la condición es nula y no cuenta.
OUT_OF_RANGE = {
    "classic_fico": "classic_fico NOT BETWEEN 300 AND 850",
    "orig_dti": "orig_dti NOT BETWEEN 0 AND 65",
    "orig_ltv": "orig_ltv NOT BETWEEN 1 AND 998",
    "orig_cltv": "orig_cltv NOT BETWEEN 1 AND 998",
    "orig_interest_rate": "orig_interest_rate <= 0",
}

# Campo -> signo esperado desde la Release 47. La pérdida puede ser negativa si la venta cubre de sobra la deuda.
LOSS_SIGNS = {
    "net_sales_proceeds": "negative",
    "mi_recoveries": "negative",
    "non_mi_recoveries": "negative",
    "total_expenses": "positive",
    "actual_loss": "any",
}
# W8 solo juzga estos campos: columna -> signo que sería incoherente.
WRONG_SIGN = {
    "net_sales_proceeds": "positive",
    "mi_recoveries": "positive",
    "total_expenses": "negative",
}

# W10: campo -> (condición de "informado", primer mes esperado, regla).
# - "exact": el campo se informa en todos los préstamos desde una fecha, así que debe empezar justo entonces.
# - "not_before": indicador de evento. Solo aparece cuando hay un forbearance o un desastre, que puede ser más tarde;
#   lo anómalo sería verlo antes de que exista el campo.
COVERAGE_START = {
    "forbearance": ("assistance_plan = 'F'", date(2014, 1, 1), "not_before"),
    "disaster_flag": ("disaster_flag = 'Y'", date(2014, 1, 1), "not_before"),
    "eltv": ("eltv IS NOT NULL", date(2017, 4, 1), "exact"),
}

CONTROL_TITLES = {
    "W2": "Valores fuera de rango",
    "W3": "Originación sin rendimiento",
    "W4": "Préstamos con huecos",
    "W5": "Estado de mora desconocido",
    "W6": "Desapariciones sin código de baja",
    "W7": "Registros posteriores a la baja",
    "W8": "Signo de las pérdidas",
    "W9": "Vintage incoherente con loan_id",
    "W10": "Inicio de la cobertura",
}

# {clave del grupo: {medida: celda}}
Aggregate = dict[Any, dict[str, Cell]]


class InterimError(FileNotFoundError):
    """La capa interim está vacía o incompleta."""


@dataclass(slots=True)
class Counts:
    """Recuentos sin enmascarar de todos los vintages. No se escriben nunca tal cual."""

    origination: Aggregate = field(default_factory=dict)
    performance: Aggregate = field(default_factory=dict)
    exits: Aggregate = field(default_factory=dict)
    losses: Aggregate = field(default_factory=dict)
    history: Aggregate = field(default_factory=dict)
    missing_by_year: Aggregate = field(default_factory=dict)
    first_months: Aggregate = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Table:
    header: tuple[str, ...]
    rows: list[tuple[Any, ...]]

    def column(self, name: str) -> list[Any]:
        position = self.header.index(name)
        return [row[position] for row in self.rows]


@dataclass(frozen=True, slots=True)
class QualityReport:
    """Informe ya enmascarado: nombre de fichero -> tabla, y el resumen en Markdown."""

    tables: dict[str, Table]
    markdown: str

    def statuses(self) -> dict[str, str]:
        """Estado global de cada control: AVISO si avisa en algún ámbito."""
        table = self.tables["controls"]
        found = defaultdict(set)
        for control, status in zip(
            table.column("control"), table.column("status"), strict=True
        ):
            found[control].add(status)
        return {
            control: next(
                s for s in (WARNING, OK, NOT_EVALUABLE) if s in found[control]
            )
            for control in CONTROL_TITLES
            if control in found
        }


# --- Recuentos --------------------------------------------------------------------------------------------------


def available_vintages(
    interim_dir: Path, requested: Sequence[int] | None = None
) -> tuple[int, ...]:
    """Vintages de interim, o los pedidos. Falla si falta alguno o si solo tiene uno de los dos ficheros."""
    present = {
        dataset: {
            int(path.parent.name.removeprefix("vintage="))
            for path in (interim_dir / dataset).glob(f"vintage=*/{PARQUET_NAME}")
        }
        for dataset in ("origination", "performance")
    }
    vintages = set(requested or present["origination"] | present["performance"])
    if not vintages:
        raise InterimError(f"No hay ningún vintage en {interim_dir}")
    for dataset, found in present.items():
        if missing := sorted(vintages - found):
            raise InterimError(f"Faltan vintages de {dataset} en interim: {missing}")
    return tuple(sorted(vintages))


def aggregate(
    connection: duckdb.DuckDBPyConnection,
    source: str,
    key: str,
    measures: Mapping[str, str],
) -> Aggregate:
    """Cuenta, por cada `key`, las filas que cumplen cada medida y los préstamos distintos que hay detrás.

    Agrupa antes por préstamo: un solo recorrido sustituye a decenas de `count(DISTINCT loan_id)`.
    En el nivel exterior se suma en vez de usar FILTER: con decenas de medidas, DuckDB tarda unas 10 veces menos.
    """
    inner = ", ".join(
        f"count(*) FILTER (WHERE {condition}) AS m{i}"
        for i, condition in enumerate(measures.values())
    )
    outer = ", ".join(
        f"sum(m{i})::BIGINT, sum((m{i} > 0)::INT)::BIGINT" for i in range(len(measures))
    )
    rows = connection.execute(
        f"""
        SELECT group_key, {outer}
        FROM (SELECT {key} AS group_key, loan_id, {inner} FROM {source} GROUP BY group_key, loan_id)
        GROUP BY group_key
        """
    ).fetchall()
    return {
        row[0]: {
            name: Cell(row[1 + 2 * i], row[2 + 2 * i])
            for i, name in enumerate(measures)
        }
        for row in rows
    }


def _merge(target: Aggregate, new: Aggregate) -> None:
    for key, cells in new.items():
        current = target.setdefault(key, {})
        for name, cell in cells.items():
            current[name] = current.get(name, Cell()) + cell


def _coverage_measures(fields: Iterable[Field]) -> dict[str, str]:
    measures = {}
    for f in fields:
        structural = f"coalesce({f.structural}, false)"
        measures[f"{f.name}:informed"] = f"{f.name} IS NOT NULL"
        measures[f"{f.name}:structural"] = f"{f.name} IS NULL AND {structural}"
        measures[f"{f.name}:real"] = f"{f.name} IS NULL AND NOT {structural}"
    return measures


def count_vintage(
    connection: duckdb.DuckDBPyConnection,
    interim_dir: Path,
    vintage: int,
    cutoff: date,
    counts: Counts,
) -> None:
    """Añade a `counts` los recuentos de un vintage."""
    orig_path, perf_path = (
        literal(partition(interim_dir, dataset, vintage) / PARQUET_NAME)
        for dataset in ("origination", "performance")
    )
    connection.execute(
        f"CREATE OR REPLACE TEMP VIEW orig AS SELECT * REPLACE ({vintage} AS vintage) "
        f"FROM read_parquet({orig_path}, hive_partitioning = true)"
    )
    # El primer pago de la originación decide si un XX es estructural.
    connection.execute(
        f"CREATE OR REPLACE TEMP VIEW perf AS SELECT p.* REPLACE ({vintage} AS vintage), o.first_payment_date "
        f"FROM read_parquet({perf_path}, hive_partitioning = true) AS p "
        "LEFT JOIN orig AS o USING (loan_id)"
    )
    # Siguiente registro y primera baja de cada préstamo: de aquí salen los huecos, W6 y W7.
    connection.execute(
        """
        CREATE OR REPLACE TEMP TABLE history AS
        SELECT loan_id, period, delinquency_code, first_payment_date,
               lead(period) OVER (PARTITION BY loan_id ORDER BY period) AS next_period,
               min(CASE WHEN zero_balance_code IS NOT NULL THEN period END) OVER (PARTITION BY loan_id) AS exit_period
        FROM perf
        """
    )

    vintage_key = str(vintage)
    _merge(
        counts.origination,
        aggregate(
            connection,
            "(SELECT * FROM orig LEFT JOIN (SELECT DISTINCT loan_id, true AS has_perf FROM perf) USING (loan_id))",
            vintage_key,
            {
                "total": "true",
                "W3": "has_perf IS NULL",
                "W9": f"NOT coalesce(regexp_matches(loan_id, '^[A-Z]{vintage % 100:02d}Q[1-4]'), false)",
                **{f"W2:{name}": rule for name, rule in OUT_OF_RANGE.items()},
                **_coverage_measures(ORIGINATION_FIELDS),
            },
        ),
    )
    _merge(
        counts.performance,
        aggregate(
            connection,
            "perf",
            "year(period)",
            {
                "total": "true",
                "XX_real": XX_REAL,
                **DELINQUENCY_BUCKETS,
                **_coverage_measures(performance_fields(cutoff)),
            },
        ),
    )
    _merge(
        counts.exits,
        aggregate(
            connection,
            "(FROM perf WHERE zero_balance_code IS NOT NULL)",
            _EXIT_YEAR,
            {
                "total": "true",
                **{c: f"zero_balance_code = {literal(c)}" for c in ZERO_BALANCE_CODES},
            },
        ),
    )
    _merge(
        counts.losses,
        aggregate(
            connection,
            f"(FROM perf WHERE {_IS_LOSS_EXIT} OR coalesce({', '.join(LOSS_SIGNS)}) IS NOT NULL)",
            _EXIT_YEAR,
            {
                "total": "true",
                **{
                    f"{name}:{sign}": f"{name} {condition}"
                    for name in LOSS_SIGNS
                    for sign, condition in (
                        ("negative", "< 0"),
                        ("zero", "= 0"),
                        ("positive", "> 0"),
                        ("null", "IS NULL"),
                    )
                },
            },
        ),
    )
    last_record = "next_period IS NULL"
    _merge(
        counts.history,
        aggregate(
            connection,
            "history",
            vintage_key,
            {
                "total": "true",
                "XX_real": XX_REAL,
                "gaps": "next_period > period + INTERVAL 1 MONTH",
                "W6": f"{last_record} AND exit_period IS NULL AND period < DATE '{cutoff}'",
                "W7": "period > exit_period",
            },
        ),
    )
    # Solo se generan los meses que faltan, no un calendario completo por préstamo.
    missing = """(
        SELECT loan_id, unnest(generate_series(
            period + INTERVAL 1 MONTH, next_period - INTERVAL 1 MONTH, INTERVAL 1 MONTH)) AS month
        FROM history WHERE next_period > period + INTERVAL 1 MONTH)"""
    _merge(
        counts.missing_by_year,
        aggregate(connection, missing, "year(month)", {"missing": "true"}),
    )
    # Préstamos con algún hueco y meses que suman, en la fila del vintage.
    _merge(
        counts.history,
        aggregate(connection, missing, vintage_key, {"missing": "true"}),
    )
    _merge(
        counts.first_months,
        aggregate(
            connection,
            "perf",
            "period",
            {name: condition for name, (condition, *_) in COVERAGE_START.items()},
        ),
    )


# --- Tablas publicables -----------------------------------------------------------------------------------------


def _coverage_table(key_name: str, groups: Aggregate, fields: Sequence[Field]) -> Table:
    rows = []
    for key in sorted(groups):
        cells = groups[key]
        total = cells["total"]
        for f in fields:
            parts = {
                kind: cells[f"{f.name}:{kind}"]
                for kind in ("informed", "structural", "real")
            }
            # El nulo real de la mora es el XX de otras tablas: se evita ocultarlo como complemento.
            shown = mask_row(parts, total, avoid=("real",))
            marks = [value for value in shown.values() if isinstance(value, str)]
            applicable = total.value - parts["structural"].value
            if marks:
                # Con una parte oculta, este porcentaje junto al total permitiría despejarla.
                pct_applicable = SMALL if SMALL in marks else COMPLEMENTARY
            elif applicable:
                pct_applicable = round(100.0 * parts["informed"].value / applicable, 2)
            else:
                pct_applicable = None
            rows.append(
                (
                    key,
                    f.name,
                    mask(total),
                    *shown.values(),
                    _pct(shown["informed"], parts["informed"], total),
                    pct_applicable,
                )
            )
    header = (
        key_name,
        "field",
        "total",
        "informed",
        "structural_nulls",
        "real_nulls",
        "pct_informed",
        "pct_informed_applicable",
    )
    return Table(header, rows)


def _pct(shown: int | str, cell: Cell, total: Cell) -> float | str | None:
    """Porcentaje de una celda de `mask_row`: hereda su marca."""
    return shown if isinstance(shown, str) else mask_percentage(cell, total)


def _distribution_table(
    key_name: str,
    total_name: str,
    groups: Aggregate,
    names: Sequence[str],
    avoid: Iterable[str] = (),
) -> Table:
    """Una fila por grupo con el recuento y el porcentaje de cada categoría."""
    rows = []
    for key in sorted(groups):
        total = groups[key]["total"]
        cells = {name: groups[key][name] for name in names}
        shown = mask_row(cells, total, avoid=tuple(avoid))
        rows.append(
            (
                key,
                mask(total),
                *shown.values(),
                *(_pct(shown[name], cells[name], total) for name in names),
            )
        )
    header = (
        key_name,
        total_name,
        *(f"n_{n}" for n in names),
        *(f"pct_{n}" for n in names),
    )
    return Table(header, rows)


def _exits_table(exits: Aggregate) -> Table:
    """Bajas por código. Se cuentan préstamos, no filas, por si alguno repite el código (W7).

    El total de bajas con pérdidas se deduce de la cobertura, así que el complemento se busca dentro del mismo grupo:
    ocultar un 02 para proteger un 15 sirve; ocultar un 01, no.
    """
    others = tuple(code for code in ZERO_BALANCE_CODES if code not in LOSS_CODES)
    rows = []
    header: tuple[str, ...] = ()
    for year in sorted(exits):
        cells = {name: Cell(c.loans, c.loans) for name, c in exits[year].items()}
        avoid = others if any(cells[c].is_small for c in LOSS_CODES) else LOSS_CODES
        table = _distribution_table(
            "exit_year", "loans", {year: cells}, ZERO_BALANCE_CODES, avoid
        )
        header = table.header
        rows += table.rows
    return Table(header or ("exit_year", "loans"), rows)


def _unknown_table(key_name: str, groups: Aggregate, missing: Aggregate) -> Table:
    rows = []
    for key in sorted(groups.keys() | missing.keys()):
        records = groups.get(key, {}).get("total", Cell())
        unknown = groups.get(key, {}).get("XX_real", Cell())
        absent = missing.get(key, {}).get("missing", Cell())
        expected = Cell(records.value + absent.value, max(records.loans, absent.loans))
        rows.append(
            (
                key,
                mask(records),
                mask(unknown),
                mask_percentage(unknown, records),
                mask(absent),
                mask_percentage(absent, expected),
            )
        )
    header = (
        key_name,
        "records",
        "xx_months",
        "pct_xx",
        "missing_months",
        "pct_missing",
    )
    return Table(header, rows)


def _loss_table(losses: Aggregate) -> Table:
    """Signos por año de baja. Los nulos completan la fila: sin ellos, el total delataría los que oculta la cobertura."""
    signs = ("negative", "zero", "positive", "null")
    rows = []
    for year in sorted(losses):
        total = losses[year]["total"]
        for name, expected in LOSS_SIGNS.items():
            cells = {sign: losses[year][f"{name}:{sign}"] for sign in signs}
            rows.append(
                (year, name, expected, mask(total), *mask_row(cells, total).values())
            )
    return Table(("exit_year", "field", "expected_sign", "total", *signs), rows)


def _controls_table(counts: Counts, config: Config) -> Table:
    rows: list[tuple[Any, ...]] = []

    def add(
        control: str,
        scope: Any,
        measure: str,
        cell: Cell,
        base: Cell,
        limit: float | None,
    ) -> None:
        """`limit` es un porcentaje máximo; sin él, basta un caso para avisar."""
        pct = percentage(cell, base) or 0.0
        warn = cell.value > 0 if limit is None else pct > limit
        threshold = "> 0" if limit is None else f"> {limit:g} %"
        rows.append(
            (
                control,
                scope,
                measure,
                mask(cell),
                mask(base),
                mask_percentage(cell, base),
                threshold,
                WARNING if warn else OK,
            )
        )

    vintages = sorted(counts.origination)
    by_loan = {
        v: {
            name: Cell(c.loans, c.loans)
            for name, c in counts.history.get(v, {}).items()
        }
        for v in vintages
    }
    # La base de W2, W3, W4, W6 y W9 son los préstamos originados. Con otra base (los informados, los que tienen
    # rendimiento) bastaría compararla con esta para despejar un recuento oculto.
    for v in vintages:
        for name in OUT_OF_RANGE:
            cells = counts.origination[v]
            add("W2", v, name, cells[f"W2:{name}"], cells["total"], None)
    for control, measure, limit in (
        ("W3", "préstamos sin rendimiento", config.max_orig_without_perf_pct),
        ("W4", "préstamos con huecos", config.max_loans_with_gaps_pct),
    ):
        for v in vintages:
            cells = counts.origination[v]
            cell = cells["W3"] if control == "W3" else by_loan[v].get("gaps", Cell())
            add(control, v, measure, cell, cells["total"], limit)
    for year in sorted(counts.performance):
        cells = counts.performance[year]
        limit = config.max_unknown_status_pct
        xx = cells["XX_real"]
        add("W5", year, "meses XX tras el primer pago", xx, cells["total"], limit)
    for v in vintages:
        cell, base = by_loan[v].get("W6", Cell()), counts.origination[v]["total"]
        limit = config.max_disappeared_pct
        add("W6", v, "préstamos sin código de baja", cell, base, limit)
    for v in vintages:
        cells = counts.history.get(v, {})
        cell, base = cells.get("W7", Cell()), cells.get("total", Cell())
        add("W7", v, "registros tras la baja", cell, base, None)
    for name, sign in WRONG_SIGN.items():
        informed, wrong = Cell(), Cell()
        for cells in counts.losses.values():
            wrong += cells[f"{name}:{sign}"]
            for kind in ("negative", "zero", "positive"):
                informed += cells[f"{name}:{kind}"]
        limit = config.max_wrong_loss_sign_pct
        add("W8", "conjunto", name, wrong, informed, limit)
    for v in vintages:
        cells = counts.origination[v]
        limit = config.max_loan_id_mismatch_pct
        add("W9", v, "año de loan_id distinto", cells["W9"], cells["total"], limit)
    rows += _coverage_start_rows(counts.first_months)

    header = (
        "control",
        "scope",
        "measure",
        "affected",
        "base",
        "pct",
        "threshold",
        "status",
    )
    return Table(header, rows)


def _coverage_start_rows(months: Aggregate) -> list[tuple[Any, ...]]:
    """W10. Si los datos cargados no incluyen el mes esperado, no se puede saber cuándo empezó la cobertura."""
    rows = []
    for name, (_, expected, rule) in COVERAGE_START.items():
        informed = {m: cells[name] for m, cells in months.items() if cells[name].loans}
        first = min(informed, default=None)
        solid = min((m for m, c in informed.items() if not c.is_small), default=None)
        if not months or min(months) > expected or max(months) < expected:
            status = NOT_EVALUABLE
        elif first is None:
            status = WARNING  # un campo sin ningún dato en todo el periodo no es un evento que aún no ha ocurrido
        else:
            on_time = first == expected if rule == "exact" else first >= expected
            status = OK if on_time else WARNING
        if first is None:
            found = "sin datos"
        else:
            start = SMALL if informed[first].is_small else f"{first:%Y-%m}"
            reached = "nunca" if solid is None else f"{solid:%Y-%m}"
            found = f"primer mes: {start}; primero con {MIN_LOANS} préstamos: {reached}"
        rows.append(
            (
                "W10",
                "conjunto",
                f"{name} ({found})",
                None,
                None,
                None,
                f"{'distinto de' if rule == 'exact' else 'anterior a'} {expected:%Y-%m}",
                status,
            )
        )
    return rows


# --- Informe ----------------------------------------------------------------------------------------------------


def build_report(
    config: Config, vintages: Sequence[int], interim_dir: Path
) -> QualityReport:
    """Calcula el informe completo. No escribe en disco, salvo lo que DuckDB vuelque a un directorio temporal."""
    return report_from_counts(
        config, vintages, collect_counts(config, vintages, interim_dir)
    )


def collect_counts(
    config: Config, vintages: Sequence[int], interim_dir: Path
) -> Counts:
    """Recorre interim vintage a vintage. Es la parte cara: los umbrales se aplican después, en `report_from_counts`."""
    counts = Counts()
    start = perf_counter()
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as spill,
        duckdb.connect() as connection,
    ):
        connection.execute(f"SET temp_directory = {literal(spill)}")
        connection.execute("SET enable_progress_bar = false")
        for number, vintage in enumerate(vintages, start=1):
            count_vintage(
                connection, interim_dir, vintage, config.performance_cutoff, counts
            )
            print(
                f"[{number}/{len(vintages)}] {vintage}  (total {perf_counter() - start:.1f} s)",
                flush=True,
            )
    return counts


def report_from_counts(
    config: Config, vintages: Sequence[int], counts: Counts
) -> QualityReport:
    """Enmascara los recuentos, aplica los umbrales y compone el informe."""
    fields = performance_fields(config.performance_cutoff)
    tables = {
        "controls": _controls_table(counts, config),
        "coverage_origination": _coverage_table(
            "vintage", counts.origination, ORIGINATION_FIELDS
        ),
        "coverage_performance": _coverage_table("year", counts.performance, fields),
        # XX también está en las tablas de meses desconocidos: no sirve como complemento.
        "delinquency_by_year": _distribution_table(
            "year",
            "loan_months",
            counts.performance,
            tuple(DELINQUENCY_BUCKETS),
            avoid=("XX",),
        ),
        "zero_balance_by_year": _exits_table(counts.exits),
        "unknown_months_by_vintage": _unknown_table(
            "vintage", counts.history, counts.history
        ),
        "unknown_months_by_year": _unknown_table(
            "year", counts.performance, counts.missing_by_year
        ),
        "loss_signs_by_year": _loss_table(counts.losses),
    }
    return QualityReport(tables, _markdown(config, vintages, tables, fields))


def write_table(table: Table, path: Path) -> None:
    """Escribe una tabla ya enmascarada como CSV UTF-8 con saltos `\\n`, igual en Windows que en Linux."""
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(table.header)
        writer.writerows(table.rows)


def write_report(report: QualityReport, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, table in report.tables.items():
        write_table(table, output_dir / f"{name}.csv")
    (output_dir / "quality_report.md").write_text(
        report.markdown, encoding="utf-8", newline="\n"
    )


def format_cell(value: Any, header: str) -> str:
    if value is None:
        return "-"
    if value == COMPLEMENTARY:
        return r"\*"
    if value == SMALL:
        return rf"\{SMALL}"
    if isinstance(value, float):
        return f"{value:.2f}"
    if isinstance(value, int) and header not in (
        "year",
        "vintage",
        "exit_year",
        "scope",
    ):
        return f"{value:,}".replace(",", ".")
    return str(value)


def markdown_table(table: Table, titles: Mapping[str, str] | None = None) -> list[str]:
    if not table.rows:
        return ["Sin datos.", ""]
    names = [(titles or {}).get(name, name) for name in table.header]
    lines = ["| " + " | ".join(names) + " |", "|" + "---|" * len(names)]
    for row in table.rows:
        cells = (format_cell(v, h) for v, h in zip(row, table.header, strict=True))
        lines.append("| " + " | ".join(cells) + " |")
    return [*lines, ""]


def _coverage_summary(table: Table, fields: Sequence[Field]) -> Table:
    """Una fila por campo, con el rango de su cobertura sobre lo aplicable entre los grupos publicables."""
    rows = []
    position = {name: i for i, name in enumerate(table.header)}
    for f in fields:
        own = [row for row in table.rows if row[position["field"]] == f.name]
        pct = position["pct_informed_applicable"]
        visible = [(row[pct], row[0]) for row in own if isinstance(row[pct], float)]
        worst = min(visible, default=(None, None))
        rows.append(
            (
                f"`{f.name}`",
                worst[0],
                worst[1] if worst[1] is None else str(worst[1]),
                str(sum(isinstance(row[pct], str) for row in own)),
                f.reason or "-",
            )
        )
    header = (
        "Campo",
        "Peor % informado",
        "Cuándo",
        "Grupos ocultos",
        "Nulos estructurales",
    )
    return Table(header, rows)


def _markdown(
    config: Config,
    vintages: Sequence[int],
    tables: Mapping[str, Table],
    fields: Sequence[Field],
) -> str:
    controls = tables["controls"]
    statuses = QualityReport(dict(tables), "").statuses()
    summary = []
    for control, status in sorted(statuses.items(), key=lambda x: x[1] != WARNING):
        own = [row for row in controls.rows if row[0] == control]
        warned = sum(row[-1] == WARNING for row in own)
        thresholds = dict.fromkeys(str(row[-2]) for row in own)
        summary.append(
            (
                control,
                CONTROL_TITLES[control],
                status,
                f"{warned} de {len(own)}",
                ", ".join(thresholds),
            )
        )
    warnings = [row for row in controls.rows if row[-1] == WARNING]
    titles = {
        "control": "Control",
        "scope": "Ámbito",
        "measure": "Medida",
        "affected": "Afectados",
        "base": "Base",
        "pct": "%",
        "threshold": "Avisa si",
        "status": "Estado",
        "year": "Año",
        "vintage": "Vintage",
        "exit_year": "Año de baja",
        "loans": "Bajas",
        "loan_months": "Meses",
        "records": "Registros",
        "xx_months": "Meses XX",
        "pct_xx": "% XX",
        "missing_months": "Meses sin registro",
        "pct_missing": "% sin registro",
        "field": "Campo",
        "expected_sign": "Signo esperado",
        "total": "Total",
        "negative": "Negativos",
        "zero": "Ceros",
        "positive": "Positivos",
        "null": "Nulos",
    }

    def section(title: str, text: str, name: str) -> list[str]:
        link = f"Datos: [{name}.csv]({name}.csv)."
        return [
            f"## {title}",
            "",
            f"{text} {link}",
            "",
            *markdown_table(tables[name], titles),
        ]

    lines = [
        "# Informe de calidad de datos (Fase 1)",
        "",
        f"- **Vintages incluidos:** {', '.join(map(str, vintages))}.",
        f"- **Fin de datos:** {config.performance_cutoff:%Y-%m}.",
        "- **Reglas:** `docs/SPEC.md`, §5.2 y §5.3. Solo contiene agregados.",
        "",
        "**Cómo leer las celdas ocultas**",
        "",
        f"- `{SMALL}`: hay entre 1 y {MIN_LOANS - 1} préstamos detrás, aunque la celda cuente meses. El 0 se muestra.",
        f"- `{COMPLEMENTARY}`: celda oculta para que no se pueda calcular por diferencia otra marcada `{SMALL}`.",
        "- Un porcentaje hereda la marca de los recuentos con los que se calcula.",
        "",
        "Hay 50.000 préstamos por año completo en la muestra, se originaran muchos o pocos. Los porcentajes de varios",
        "vintages juntos no son los de la cartera real.",
        "",
        "## Controles W2-W10",
        "",
        *markdown_table(
            Table(
                ("Control", "Qué mide", "Estado", "Ámbitos con aviso", "Avisa si"),
                summary,
            )
        ),
        "Un aviso no detiene el proceso: señala algo que conviene revisar. Detalle: [controls.csv](controls.csv).",
        "",
        "### Detalle de los avisos",
        "",
        *markdown_table(Table(controls.header, warnings), titles),
        "## Cobertura",
        "",
        "Porcentaje informado **sobre lo aplicable**, es decir, sin contar los nulos estructurales: los que faltan por",
        "diseño y no por mala calidad. Se muestra el peor grupo visible de cada campo. *Grupos ocultos* son los que",
        f"tienen alguna parte con menos de {MIN_LOANS} préstamos; en un vintage completo suele indicar una cobertura casi total.",
        "",
        "### Originación, por vintage",
        "",
        *markdown_table(
            _coverage_summary(tables["coverage_origination"], ORIGINATION_FIELDS)
        ),
        '`first_time_homebuyer` y `msa` usan el mismo valor para "no aplicable" y "no disponible". No se pueden',
        "separar, así que sus nulos figuran como reales.",
        "",
        "Datos: [coverage_origination.csv](coverage_origination.csv).",
        "",
        "### Rendimiento, por año natural",
        "",
        *markdown_table(_coverage_summary(tables["coverage_performance"], fields)),
        "Datos: [coverage_performance.csv](coverage_performance.csv).",
        "",
        *section(
            "Mora por año",
            "Meses-préstamo por código. `03+` reúne de 3 a 99 meses; `XX` incluye el código vacío y los meses anteriores al "
            "primer pago, que la cobertura separa como estructurales.",
            "delinquency_by_year",
        ),
        *section(
            "Bajas por año",
            "Préstamos por Zero Balance Code, según el año de la baja.",
            "zero_balance_by_year",
        ),
        *section(
            "Meses desconocidos por vintage",
            "`XX` es un registro sin estado de mora posterior al primer pago: los anteriores son estructurales y no cuentan. "
            "Un mes sin registro es un hueco entre el primero y el último.",
            "unknown_months_by_vintage",
        ),
        *section(
            "Meses desconocidos por año",
            "Los mismos meses, según el año natural en que ocurren.",
            "unknown_months_by_year",
        ),
        *section(
            "Signo de las pérdidas",
            "Desde la Release 47, las recuperaciones son negativas y los gastos y pérdidas, positivos.",
            "loss_signs_by_year",
        ),
        "## Limitaciones",
        "",
        "- La supresión protege dentro de cada fila. No descarta deducciones que combinen tablas con márgenes",
        "  distintos, como vintage y año natural. Por eso no se publican totales generales.",
        "- La base de W3, W4, W6 y W9 son los préstamos originados, tengan o no rendimiento.",
        "- W10 exige que el ELTV empiece justo en la fecha esperada. Forbearance y desastre son eventos: basta con que",
        "  no aparezcan antes, porque su primer caso depende de cuándo ocurren.",
        "",
    ]
    return "\n".join(lines)


# --- Terminal ---------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.data.quality_report",
        description="Genera el informe agregado de calidad de la capa interim.",
    )
    parser.add_argument(
        "--vintages",
        type=int,
        nargs="+",
        metavar="YYYY",
        help="solo estos años (por defecto, todos los que haya en interim)",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase1.yaml"))
    parser.add_argument("--interim-dir", type=Path, default=Path("data/interim"))
    parser.add_argument("--output-dir", type=Path, default=Path("reports/quality"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. Devuelve 0 si se escribe el informe, aunque haya avisos, y 2 si no se pudo generar."""
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
        vintages = available_vintages(args.interim_dir, args.vintages)
        report = build_report(config, vintages, args.interim_dir)
    except (ConfigError, InterimError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo leer interim ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    try:
        write_report(report, args.output_dir)
    except OSError as error:
        print(
            f"Error: no se pudo escribir en {args.output_dir} ({error.strerror}). "
            "¿Hay algún CSV abierto? El informe puede estar incompleto.",
            file=sys.stderr,
        )
        return 2
    print()
    for control, status in report.statuses().items():
        print(f"{control:<5}{status:<14}{CONTROL_TITLES[control]}")
    print(f"\nInforme en {args.output_dir / 'quality_report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
