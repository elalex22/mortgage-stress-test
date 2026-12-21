"""Tabla de modelización: snapshots, población y target `default_12m` (docs/SPEC.md §3 y §4).

    uv run python -m mortgage_stress_test.data.target --variant main
    uv run python -m mortgage_stress_test.data.target --variant strict --vintages 2007 2008

Lee la capa interim y escribe, por variante:
- `data/processed/modeling_table/variant={main|strict}/data.parquet`: una fila por préstamo y snapshot válido.
- `reports/target/funnel_{variante}.csv`: embudo de exclusiones por `snapshot_date` y motivo (§4.6).
- `reports/target/censored_{variante}.csv`: fechas descartadas enteras por censura (`incomplete_window`).

Cómo se reparte el trabajo:
1. `snapshot_dates` decide qué fechas existen y cuáles se censuran (§4.2).
2. `classify_candidates` es el núcleo: una fila por candidata con sus variables, su resultado y su motivo de exclusión.
   Calcula también las filas excluidas, porque solo así se puede contar el embudo y probar que ninguna variable usa
   datos posteriores a `t`.
3. `exclusion_funnel` y `censored_summary` cuentan, con valores reales, lo que Q9 comprueba.
4. `funnel_tables` enmascara esos recuentos antes de publicarlos (§5.3).
5. `build_modeling_table` junta todo, comprueba Q9 y publica todo o nada, como la ingesta.

**La SQL, en tres capas** (`_vintage_query`), siempre dentro de un vintage:
1. `months`: un registro por préstamo y mes con lo que se sabe *de ese mes*: si hay evento de default (E1-E3), si el
   estado es conocido y si el mes ya cuenta como historial (desde el primer pago).
2. `windowed`: tres ventanas que comparten `PARTITION BY loan_id ORDER BY period`, así que DuckDB ordena una sola vez:
   - `history` (todo lo anterior hasta t, en filas): la regla absorbente P4.
   - `past12` (t-11...t, en **valores** de `period`): las variables `_12m`.
   - `next12` (t+1...t+12, en **valores** de `period`): el resultado.
   Las dos últimas usan `RANGE` con intervalos y no `ROWS`. `ROWS 12 FOLLOWING` serían los 12 *registros*
   siguientes; con un hueco en los datos llegarían más allá de t+12. `RANGE` mide en meses de calendario.
3. Clasificación: solo las filas que son fecha de snapshot válida (P1), con un único `CASE` que asigna el primer motivo
   en el orden de §4.6. El filtro va después de las ventanas, porque estas necesitan ver todos los meses.

**Memoria.** Un préstamo pertenece a un único vintage (Q4), así que cada vintage se clasifica por separado y sus
ventanas están completas. La memoria depende del vintage más grande (unos 4,5 M de filas), no de los ~76 M totales.
"""

import argparse
import os
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import perf_counter

import duckdb

from mortgage_stress_test.data.config import (
    PREPAYMENT_ZBC,
    VARIANTS,
    Config,
    ConfigError,
    load_config,
)
from mortgage_stress_test.data.disclosure import Cell, mask, mask_row
from mortgage_stress_test.data.ingest import PARQUET_NAME as INTERIM_PARQUET
from mortgage_stress_test.data.ingest import partition
from mortgage_stress_test.data.quality import Issue, literal
from mortgage_stress_test.data.quality_report import (
    COVERAGE_START,
    InterimError,
    Table,
    available_vintages,
    write_table,
)

__all__ = [
    "CENSORED_REASON",
    "EXCLUSION_REASONS",
    "FEATURE_COLUMNS",
    "MODELING_COLUMNS",
    "OUTCOME_COLUMNS",
    "POPULATION_REASONS",
    "VARIANTS",
    "WINDOW_REASONS",
    "CensoredDate",
    "FunnelRow",
    "SnapshotCalendar",
    "TargetReport",
    "build_modeling_table",
    "censored_summary",
    "check_modeling_table",
    "classify_candidates",
    "exclusion_funnel",
    "funnel_tables",
    "main",
    "snapshot_dates",
]

# --- Motivos de exclusión (SPEC §4.3, §4.4 y §4.6) --------------------------------------------------------------

# Población: solo dependen de datos con periodo <= t. Por eso tampoco pueden cambiar si cambia el futuro (V01).
POPULATION_REASONS = (
    "before_first_payment",  # P2
    "terminated_at_snapshot",  # P3
    "prior_default",  # P4
    "unknown_status_at_snapshot",  # P5
    "harp_excluded",  # P6
)
# Ventana: dependen de t+1...t+12.
WINDOW_REASONS = (
    "ambiguous_exit",  # R2
    "too_many_unknown_months",  # R3
)
# Cada fila excluida lleva un solo motivo: el primero que se cumpla en este orden.
EXCLUSION_REASONS = POPULATION_REASONS + WINDOW_REASONS
# Fecha descartada entera porque t+12 es posterior al fin de datos. No es motivo de fila: se lista aparte.
CENSORED_REASON = "incomplete_window"

# --- Columnas de la tabla (SPEC §3, en su orden) ----------------------------------------------------------------

KEY_COLUMNS = ("loan_id", "snapshot_date")
ORIGINATION_COLUMNS = (
    "classic_fico",
    "vantage_score",
    "orig_ltv",
    "orig_cltv",
    "orig_dti",
    "orig_upb",
    "orig_interest_rate",
    "orig_loan_term",
    "mi_pct",
    "num_units",
    "num_borrowers",
    "first_time_homebuyer",
    "occupancy_status",
    "property_type",
    "loan_purpose",
    "channel",
    "first_payment_date",
    "property_state",
    "msa",
    "zip3",
)
# El historial (las tres columnas `_12m`) cuenta solo meses desde `first_payment_date` (decisión 23).
BEHAVIOUR_COLUMNS = (
    "delinquency_months",
    "max_delinquency_12m",
    "months_delinquent_12m",
    "months_observed_12m",
    "loan_age_months",
    "remaining_months",
    "current_upb",
    "upb_ratio",
    "current_interest_rate",
    "eltv",
)
FLAG_COLUMNS = (
    "is_relief_refinance",
    "is_harp",
    "is_modified",
    "in_forbearance",
    "is_disaster_delinquency",
)
# Resultados: nunca son predictores. Son las únicas columnas que pueden usar datos posteriores a t.
OUTCOME_COLUMNS = ("default_12m", "prepaid_12m")

# Todo lo que se conoce en t: lo que la regla contra la fuga de información protege.
FEATURE_COLUMNS = ("vintage", *ORIGINATION_COLUMNS, *BEHAVIOUR_COLUMNS, *FLAG_COLUMNS)
MODELING_COLUMNS = (*KEY_COLUMNS, *FEATURE_COLUMNS, *OUTCOME_COLUMNS)

# --- Rutas ------------------------------------------------------------------------------------------------------

MODELING_TABLE = "modeling_table"
PARQUET_NAME = "data.parquet"


def table_partition(processed_dir: Path, variant: str) -> Path:
    """Carpeta de la tabla de una variante (SPEC §2.2)."""
    return processed_dir / MODELING_TABLE / f"variant={variant}"


# --- Constantes de la SQL ---------------------------------------------------------------------------------------

# Forbearance y desastre solo se informan desde 01/2014 (SPEC §2.6). Antes, los flags son NULL: un `false` afirmaría
# que no había ayuda, cuando no se sabe. Se reutiliza la fecha del control W10 para no tenerla escrita dos veces.
FORBEARANCE_REPORTED_FROM = COVERAGE_START["forbearance"][1]
DISASTER_REPORTED_FROM = COVERAGE_START["disaster_flag"][1]

# LTV a partir del cual una Relief Refinance es HARP (SPEC §2.4).
HARP_MIN_LTV = 80

# Tabla temporal con las fechas válidas: la clasificación se queda solo con esos meses (P1).
_CALENDAR_TABLE = "target_calendar"
# Tabla temporal donde `classify_candidates` acumula los vintages.
_CANDIDATES_TABLE = "target_candidates"

# Columnas de rendimiento que necesita el target. Leer solo estas reduce mucho la lectura del Parquet.
_PERFORMANCE_COLUMNS = (
    "loan_id",
    "period",
    "delinquency_code",
    "delinquency_months",
    "zero_balance_code",
    "assistance_plan",
    "disaster_flag",
    "modification_flag",
    "current_upb",
    "remaining_months",
    "current_interest_rate",
    "eltv",
)


# --- Resultados -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SnapshotCalendar:
    """Fechas de snapshot en orden. `valid` generan candidatas; `censored` se descartan enteras (§4.2)."""

    valid: tuple[date, ...]
    censored: tuple[date, ...]


@dataclass(frozen=True, slots=True)
class FunnelRow:
    """Embudo de una fecha con valores reales. Cada candidata es un préstamo, así que los recuentos son préstamos.

    Q9 exige `candidates == final_rows + sum(excluded.values())`.
    """

    snapshot_date: date
    candidates: int
    excluded: dict[
        str, int
    ]  # motivo -> filas; están todos los de EXCLUSION_REASONS, también con 0
    final_rows: int

    @property
    def balanced(self) -> bool:
        return self.candidates == self.final_rows + sum(self.excluded.values())


@dataclass(frozen=True, slots=True)
class CensoredDate:
    """Fecha censurada y los préstamos con registro en ella, que habrían sido candidatos."""

    snapshot_date: date
    candidates: int
    reason: str = CENSORED_REASON


@dataclass(slots=True)
class TargetReport:
    """Resultado de una ejecución. Solo contiene agregados: se puede imprimir sin riesgo."""

    variant: str
    rows: int = 0
    funnel: list[FunnelRow] = field(default_factory=list)
    censored: list[CensoredDate] = field(default_factory=list)
    errors: list[Issue] = field(default_factory=list)

    def summary(self) -> str:
        """Resumen para la terminal: filas finales, exclusiones por motivo y errores Q9.

        Los recuentos pasan por `mask`, como en los CSV: la terminal también puede acabar copiada en un informe.
        """
        candidates = sum(row.candidates for row in self.funnel)
        dates = [row.snapshot_date for row in self.funnel]
        period = f" ({dates[0]:%Y-%m} a {dates[-1]:%Y-%m})" if dates else ""
        lines = [
            f"Variante {self.variant}: {len(dates)} fechas de snapshot{period}",
            f"  {'candidatas':<30}{_show(candidates):>14}",
        ]
        for reason in EXCLUSION_REASONS:
            total = sum(row.excluded.get(reason, 0) for row in self.funnel)
            lines.append(f"  - {reason:<28}{_show(total):>14}")
        lines.append(f"  {'filas finales':<30}{_show(self.rows):>14}")
        if self.censored:
            listed = ", ".join(f"{c.snapshot_date:%Y-%m}" for c in self.censored)
            lines.append(f"Fechas censuradas ({CENSORED_REASON}): {listed}")
        if self.errors:
            lines += ["", "Errores:", *(f"  {issue}" for issue in self.errors)]
            lines += [
                "",
                "No se ha publicado nada: processed y reports quedan como estaban.",
            ]
        return "\n".join(lines)


def _show(count: int) -> str:
    shown = mask(Cell(count, count))
    return f"{shown:,}".replace(",", ".") if isinstance(shown, int) else shown


# --- Calendario -------------------------------------------------------------------------------------------------


def _add_months(day: date, months: int) -> date:
    """Suma meses a una fecha con día 1. Con el día fijado en 1 no hay problemas de fin de mes (SPEC §2.3)."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def snapshot_dates(config: Config, start: date) -> SnapshotCalendar:
    """Fechas de snapshot desde `start` hasta el fin de datos (SPEC §4.2).

    - `quarterly`: marzo, junio, septiembre y diciembre; `monthly`: todos los meses. Siempre con día 1.
    - Una fecha `t` es válida si `t + horizon_months <= performance_cutoff`; si no, está censurada. Con la
      Release 48, la última válida es 2025-06.
    - `start` suele ser el primer periodo de los datos cargados; las fechas anteriores no tendrían candidatas.
    """
    target = config.target
    step = 3 if target.snapshot_frequency == "quarterly" else 1
    cutoff = config.performance_cutoff
    t = date(start.year, start.month, 1)
    while t.month % step:  # primer fin de trimestre igual o posterior a `start`
        t = _add_months(t, 1)
    valid, censored = [], []
    while t <= cutoff:
        complete = _add_months(t, target.horizon_months) <= cutoff
        (valid if complete else censored).append(t)
        t = _add_months(t, step)
    return SnapshotCalendar(tuple(valid), tuple(censored))


def _perf_paths(interim_dir: Path, vintages: Sequence[int]) -> list[Path]:
    return [
        partition(interim_dir, "performance", v) / INTERIM_PARQUET for v in vintages
    ]


def _parquet_list(paths: Sequence[Path]) -> str:
    return f"read_parquet([{', '.join(literal(p) for p in paths)}])"


def _calendar(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    interim_dir: Path,
    vintages: Sequence[int],
) -> SnapshotCalendar:
    """Calendario desde el primer periodo de los vintages cargados. El mínimo sale de las estadísticas del Parquet."""
    [start] = connection.execute(
        f"SELECT min(period) FROM {_parquet_list(_perf_paths(interim_dir, vintages))}"
    ).fetchone()
    if start is None:
        return SnapshotCalendar((), ())
    return snapshot_dates(config, start)


def _create_calendar(
    connection: duckdb.DuckDBPyConnection, dates: Sequence[date]
) -> None:
    connection.execute(
        f"CREATE OR REPLACE TEMP TABLE {_CALENDAR_TABLE} (snapshot_date DATE PRIMARY KEY)"
    )
    if dates:
        values = ", ".join(f"(DATE '{d.isoformat()}')" for d in dates)
        connection.execute(f"INSERT INTO {_CALENDAR_TABLE} VALUES {values}")


# --- Clasificación ----------------------------------------------------------------------------------------------


def _in(column: str, codes: Sequence[str]) -> str:
    """`column IN (...)`; con una lista vacía, `false` (SQL no admite `IN ()`)."""
    return f"{column} IN ({', '.join(map(literal, codes))})" if codes else "false"


def _event_condition(config: Config, variant: str) -> str:
    """Evento de default en un mes (SPEC §4.1). Cada parte va con `coalesce`: un NULL no es un evento.

    - E1: mora >= `dpd_threshold` en un mes no eximido. La exención se evalúa mes a mes y solo existe en las
      variantes con `exempt_forbearance`: si la ayuda acaba y la mora sigue, el evento cae en el primer mes sin ayuda.
    - E2: `RA`, adquisición REO. E3: baja con un código de `default_zbc`. Ninguna de las dos se exime.
    """
    target = config.target
    exempt_parts = []
    if target.exempt_forbearance[variant]:
        exempt_parts.append(
            f"coalesce({_in('assistance_plan', target.exempt_assistance_plans)}, false)"
        )
        if target.exempt_disaster:
            exempt_parts.append("coalesce(disaster_flag = 'Y', false)")
    exempt = " OR ".join(exempt_parts) or "false"
    e1 = f"(coalesce(delinquency_months >= {target.dpd_threshold}, false) AND NOT ({exempt}))"
    e2 = "coalesce(delinquency_code = 'RA', false)"
    e3 = f"coalesce({_in('zero_balance_code', target.default_zbc)}, false)"
    return f"({e1} OR {e2} OR {e3})"


def _vintage_query(
    config: Config, variant: str, interim_dir: Path, vintage: int
) -> str:
    """SQL que clasifica las candidatas de un vintage. Necesita la tabla temporal del calendario.

    Devuelve las columnas de `MODELING_COLUMNS` y `exclusion_reason`, ordenadas por (`loan_id`, `snapshot_date`).
    """
    target = config.target
    horizon = target.horizon_months
    orig_path, perf_path = (
        literal(partition(interim_dir, dataset, vintage) / INTERIM_PARQUET)
        for dataset in ("origination", "performance")
    )
    origination = ", ".join(ORIGINATION_COLUMNS)
    performance = ", ".join(_PERFORMANCE_COLUMNS)
    harp = f"(relief_refinance_indicator = 'Y' AND orig_ltv > {HARP_MIN_LTV})"
    exclude_harp = "true" if target.exclude_harp else "false"
    in_window = "(exit_period > snapshot_date AND exit_period <= window_end)"
    reasons = dict(zip(EXCLUSION_REASONS, map(literal, EXCLUSION_REASONS), strict=True))

    return f"""
    WITH orig AS (
        SELECT loan_id, relief_refinance_indicator, {origination}
        FROM read_parquet({orig_path})
    ),
    perf AS (
        SELECT {performance} FROM read_parquet({perf_path})
    ),
    -- Cómo termina cada préstamo. Son hechos del futuro respecto a casi todos sus snapshots: solo se usan para
    -- resolver la ventana (R2, R3 y el prepago), nunca en la población ni en las variables.
    loan_end AS (
        SELECT loan_id,
               max(period) AS last_period,
               min(period) FILTER (WHERE zero_balance_code IS NOT NULL) AS exit_period,
               arg_min(zero_balance_code, period) FILTER (WHERE zero_balance_code IS NOT NULL) AS exit_code
        FROM perf
        GROUP BY loan_id
    ),
    -- Capa 1: lo que se sabe de cada mes, solo con datos de ese mes.
    months AS (
        SELECT p.*, o.first_payment_date, e.last_period, e.exit_period, e.exit_code,
               {_event_condition(config, variant)} AS is_event,
               p.delinquency_code IS NOT NULL AS is_known,
               -- Antes del primer pago no se exigía nada: esos meses no son historial (decisión 23).
               coalesce(p.period >= o.first_payment_date, false) AS in_history
        FROM perf AS p
        JOIN orig AS o USING (loan_id)
        JOIN loan_end AS e USING (loan_id)
    ),
    -- Capa 2: ventanas. Las tres comparten partición y orden, así que DuckDB ordena cada préstamo una sola vez.
    windowed AS (
        SELECT *,
               -- P4, absorbente: ¿ha habido algún evento hasta t incluido? Una vez verdadero, ya no vuelve a falso.
               bool_or(is_event) OVER history AS event_to_date,
               -- Variables: t-11...t, solo meses desde el primer pago.
               max(delinquency_months) FILTER (WHERE in_history) OVER past12 AS max_delinquency,
               count(*) FILTER (WHERE in_history AND delinquency_months >= 1) OVER past12 AS months_delinquent,
               count(*) FILTER (WHERE in_history AND is_known) OVER past12 AS months_observed,
               -- R1: ¿hay algún evento entre t+1 y t+12? Un marco sin filas da NULL, que es "no".
               coalesce(bool_or(is_event) OVER next12, false) AS event_in_window,
               -- R3: meses de la ventana con estado conocido, sin contar el de la baja ni los posteriores.
               count(*) FILTER (WHERE is_known AND (exit_period IS NULL OR period < exit_period)) OVER next12
                   AS known_in_window
        FROM months
        WINDOW
            history AS (PARTITION BY loan_id ORDER BY period
                        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
            past12 AS (PARTITION BY loan_id ORDER BY period
                       RANGE BETWEEN INTERVAL {horizon - 1} MONTH PRECEDING AND CURRENT ROW),
            next12 AS (PARTITION BY loan_id ORDER BY period
                       RANGE BETWEEN INTERVAL 1 MONTH FOLLOWING AND INTERVAL {horizon} MONTH FOLLOWING)
    ),
    -- P1: solo los meses que son fecha de snapshot válida. Va después de las ventanas, que necesitan todos los meses.
    snapshots AS (
        SELECT w.* EXCLUDE (first_payment_date), o.* EXCLUDE (loan_id),
               w.period AS snapshot_date,
               CAST(w.period + INTERVAL {horizon} MONTH AS DATE) AS window_end,
               {harp} AS is_harp
        FROM windowed AS w
        JOIN orig AS o USING (loan_id)
        WHERE w.period IN (SELECT snapshot_date FROM {_CALENDAR_TABLE})
    ),
    -- Capa 3: el primer motivo que se cumple, en el orden de SPEC §4.6. R1 va antes que R2 y R3: si hay default, la
    -- fila se queda aunque después haya una salida ambigua o meses desconocidos.
    classified AS (
        SELECT *,
               CASE
                   WHEN snapshot_date < first_payment_date THEN {reasons["before_first_payment"]}
                   WHEN zero_balance_code IS NOT NULL THEN {reasons["terminated_at_snapshot"]}
                   WHEN event_to_date THEN {reasons["prior_default"]}
                   WHEN NOT is_known THEN {reasons["unknown_status_at_snapshot"]}
                   WHEN {exclude_harp} AND is_harp IS TRUE THEN {reasons["harp_excluded"]}
                   WHEN event_in_window THEN NULL
                   WHEN ({in_window} AND {_in("exit_code", target.ambiguous_exit_zbc)})
                        OR (exit_period IS NULL AND last_period < window_end)
                        THEN {reasons["ambiguous_exit"]}
                   -- Meses por resolver (hasta t+12 o hasta el mes anterior a la baja) menos los conocidos: lo que
                   -- queda son XX y meses sin registro. Las desapariciones ya salieron como R2.
                   WHEN least({horizon}, coalesce(datediff('month', snapshot_date, exit_period) - 1, {horizon}))
                        - known_in_window > {target.max_unknown_months}
                        THEN {reasons["too_many_unknown_months"]}
               END AS exclusion_reason
        FROM snapshots
    )
    SELECT
        loan_id,
        snapshot_date,
        CAST({vintage} AS SMALLINT) AS vintage,
        {origination},
        delinquency_months,
        CAST(max_delinquency AS SMALLINT) AS max_delinquency_12m,
        CAST(months_delinquent AS SMALLINT) AS months_delinquent_12m,
        CAST(months_observed AS SMALLINT) AS months_observed_12m,
        -- Desde el primer pago y no desde loan_age_reported, que se reinicia al modificar el préstamo.
        CAST(datediff('month', first_payment_date, snapshot_date) + 1 AS SMALLINT) AS loan_age_months,
        remaining_months,
        current_upb,
        CAST(current_upb AS DOUBLE) / nullif(CAST(orig_upb AS DOUBLE), 0) AS upb_ratio,
        current_interest_rate,
        eltv,
        relief_refinance_indicator = 'Y' AS is_relief_refinance,
        is_harp,
        coalesce(modification_flag IN ('Y', 'P'), false) AS is_modified,
        CASE WHEN snapshot_date >= DATE '{FORBEARANCE_REPORTED_FROM}'
             THEN coalesce(assistance_plan = 'F', false) END AS in_forbearance,
        CASE WHEN snapshot_date >= DATE '{DISASTER_REPORTED_FROM}'
             THEN coalesce(disaster_flag = 'Y', false) END AS is_disaster_delinquency,
        CASE WHEN exclusion_reason IS NULL THEN CAST(event_in_window AS TINYINT) END AS default_12m,
        -- Prepago: baja 01 dentro de la ventana sin default. Por P4 no hubo eventos hasta t, así que "sin default
        -- en ese mes ni antes" es lo mismo que no tener evento en la ventana.
        CASE WHEN exclusion_reason IS NULL THEN CAST(
            NOT event_in_window AND coalesce(exit_code = {literal(PREPAYMENT_ZBC)} AND {in_window}, false)
            AS TINYINT) END AS prepaid_12m,
        exclusion_reason
    FROM classified
    ORDER BY loan_id, snapshot_date
    """


def classify_candidates(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    variant: str,
    interim_dir: Path,
    vintages: Sequence[int],
) -> duckdb.DuckDBPyRelation:
    """Clasifica cada candidata de las fechas válidas: la tabla final y el embudo salen de aquí.

    **Candidata** (P1): un préstamo con registro de rendimiento en una fecha válida de `snapshot_dates`. Sin registro
    en `t` no hay fila, ni siquiera excluida. Las fechas censuradas no generan candidatas.

    Devuelve una fila por candidata con las columnas de `MODELING_COLUMNS` y `exclusion_reason`:
    - `exclusion_reason` es NULL si la fila se queda, o el primer motivo de `EXCLUSION_REASONS` que se cumple.
    - Las variables (`FEATURE_COLUMNS`) se calculan también en las excluidas, solo con datos de periodo <= t.
    - `default_12m` y `prepaid_12m` son 0 o 1 en las filas que se quedan y NULL en las excluidas.

    Reglas (SPEC §4):
    - Evento en un mes (E1-E3): mora >= `dpd_threshold` no eximida, `RA` o ZBC de `default_zbc`. En `main` eximen de
      E1 los planes de `exempt_assistance_plans` y, con `exempt_disaster`, `disaster_flag = 'Y'`, mes a mes.
    - Población P2-P6. P4 es absorbente: cualquier evento en un mes <= t excluye. P6 excluye solo `is_harp = TRUE`;
      un `is_harp` NULL se queda (decisión 24).
    - Ventana t+1...t+12, primera regla que se cumple: R1 evento -> 1; R2 ZBC de `ambiguous_exit_zbc` o desaparición
      -> excluida; R3 más de `max_unknown_months` meses desconocidos -> excluida; R4 -> 0.
    - Tras una baja con código, los meses siguientes no son desconocidos. Un hueco cuenta como desconocido solo si el
      préstamo reaparece; si no reaparece, es una desaparición.
    - `prepaid_12m = 1` si hay ZBC 01 en la ventana sin evento en ese mes ni antes.

    Acumula los vintages, uno a uno, en una tabla temporal de `connection` y la devuelve. Para la tabla completa,
    `build_modeling_table` escribe cada vintage a disco en lugar de acumularlo en memoria.
    """
    _check_variant(variant)
    _create_calendar(
        connection, _calendar(connection, config, interim_dir, vintages).valid
    )
    for number, vintage in enumerate(vintages):
        query = _vintage_query(config, variant, interim_dir, vintage)
        if number == 0:
            connection.execute(
                f"CREATE OR REPLACE TEMP TABLE {_CANDIDATES_TABLE} AS {query}"
            )
        else:
            connection.execute(f"INSERT INTO {_CANDIDATES_TABLE} {query}")
    return connection.table(_CANDIDATES_TABLE)


def _check_variant(variant: str) -> None:
    if variant not in VARIANTS:
        raise ValueError(
            f"variante {variant!r} desconocida; se admite {list(VARIANTS)}"
        )


# --- Embudo y censura -------------------------------------------------------------------------------------------


def exclusion_funnel(candidates: duckdb.DuckDBPyRelation) -> list[FunnelRow]:
    """Embudo por `snapshot_date`, con valores reales y una fila por fecha con candidatas, en orden (SPEC §4.6).

    Un motivo fuera de `EXCLUSION_REASONS` no se cuenta en ninguna columna, así que la fila quedaría descuadrada y
    Q9 lo detectaría.
    """
    counts = ", ".join(
        f"count(*) FILTER (WHERE exclusion_reason = {literal(reason)})"
        for reason in EXCLUSION_REASONS
    )
    rows = candidates.query(
        "candidates",
        f"""
        SELECT snapshot_date, count(*), {counts}, count(*) FILTER (WHERE exclusion_reason IS NULL)
        FROM candidates GROUP BY snapshot_date ORDER BY snapshot_date
        """,
    ).fetchall()
    return [
        FunnelRow(
            snapshot_date=row[0],
            candidates=row[1],
            excluded=dict(zip(EXCLUSION_REASONS, row[2:-1], strict=True)),
            final_rows=row[-1],
        )
        for row in rows
    ]


def censored_summary(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    interim_dir: Path,
    vintages: Sequence[int],
) -> list[CensoredDate]:
    """Fechas censuradas con los préstamos que tienen registro en ellas (SPEC §4.6, "se listan aparte").

    Contar registros es contar préstamos: (`loan_id`, `period`) es único (Q5).
    """
    calendar = _calendar(connection, config, interim_dir, vintages)
    if not calendar.censored:
        return []
    dates = ", ".join(f"DATE '{d.isoformat()}'" for d in calendar.censored)
    found = dict(
        connection.execute(
            f"""
            SELECT period, count(*) FROM {_parquet_list(_perf_paths(interim_dir, vintages))}
            WHERE period IN ({dates}) GROUP BY period
            """
        ).fetchall()
    )
    return [CensoredDate(d, found.get(d, 0)) for d in calendar.censored]


def funnel_tables(
    funnel: Sequence[FunnelRow], censored: Sequence[CensoredDate]
) -> dict[str, Table]:
    """Tablas publicables `funnel` y `censored`, enmascaradas con `disclosure.mask_row` (SPEC §5.3).

    En cada fecha, los motivos y las filas finales suman las candidatas, así que se protegen como una fila: una
    celda de 1 a 9 préstamos sale como `<10` y se ocultan las que permitirían deducirla.
    """
    parts = (*EXCLUSION_REASONS, "final_rows")
    rows = []
    for row in funnel:
        total = Cell(row.candidates, row.candidates)
        values = {**row.excluded, "final_rows": row.final_rows}
        shown = mask_row(
            {name: Cell(values[name], values[name]) for name in parts}, total
        )
        rows.append(
            (row.snapshot_date.isoformat(), mask(total), *(shown[n] for n in parts))
        )
    censored_rows = [
        (c.snapshot_date.isoformat(), c.reason, mask(Cell(c.candidates, c.candidates)))
        for c in censored
    ]
    return {
        "funnel": Table(("snapshot_date", "candidates", *parts), rows),
        "censored": Table(("snapshot_date", "reason", "candidates"), censored_rows),
    }


# --- Q9 ---------------------------------------------------------------------------------------------------------


def check_modeling_table(
    connection: duckdb.DuckDBPyConnection,
    table: duckdb.DuckDBPyRelation,
    funnel: Sequence[FunnelRow],
) -> list[Issue]:
    """Q9 (SPEC §5.1): clave (`loan_id`, `snapshot_date`) duplicada, target nulo o embudo que no cuadra.

    Los mensajes solo contienen recuentos y fechas, nunca un `loan_id`.
    """
    duplicated, null_key, bad_target, rows = table.query(
        "modeling_table",
        """
        SELECT coalesce(sum(n - 1), 0), coalesce(sum(n) FILTER (WHERE null_key), 0),
               coalesce(sum(bad_target), 0), coalesce(sum(n), 0)
        FROM (
            SELECT loan_id, snapshot_date, count(*) AS n,
                   loan_id IS NULL OR snapshot_date IS NULL AS null_key,
                   count(*) FILTER (WHERE default_12m IS NULL OR default_12m NOT IN (0, 1)
                                       OR prepaid_12m IS NULL OR prepaid_12m NOT IN (0, 1)) AS bad_target
            FROM modeling_table GROUP BY loan_id, snapshot_date
        )
        """,
    ).fetchall()[0]
    issues = []
    if duplicated or null_key:
        issues.append(
            Issue(
                "Q9",
                f"{duplicated} filas con clave repetida y {null_key} con clave nula",
            )
        )
    if bad_target:
        issues.append(
            Issue("Q9", f"{bad_target} filas con target nulo o distinto de 0 y 1")
        )
    if unbalanced := [row.snapshot_date for row in funnel if not row.balanced]:
        issues.append(
            Issue(
                "Q9",
                f"el embudo no cuadra en {len(unbalanced)} fechas (la primera, {unbalanced[0]:%Y-%m})",
            )
        )
    if (expected := sum(row.final_rows for row in funnel)) != rows:
        issues.append(
            Issue("Q9", f"la tabla tiene {rows} filas y el embudo suma {expected}")
        )
    return issues


# --- Publicación ------------------------------------------------------------------------------------------------


def build_modeling_table(
    config: Config,
    variant: str,
    interim_dir: Path,
    processed_dir: Path,
    report_dir: Path,
    vintages: Sequence[int],
) -> TargetReport:
    """Genera la tabla de una variante y su embudo. Publica todo o nada.

    Escribe en un directorio temporal y, si Q9 no da error, sustituye `table_partition(processed_dir, variant)` y los
    CSV de la variante en `report_dir`. Con un error, processed y reports quedan como estaban.

    Cada vintage se clasifica y se escribe a su propio Parquet en el staging. Después, el embudo y la tabla final se
    leen de esos ficheros en streaming: en memoria solo hay un vintage cada vez.
    """
    _check_variant(variant)
    processed_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=processed_dir))
    report = TargetReport(variant)
    try:
        with duckdb.connect() as connection:
            # Por defecto, DuckDB vuelca lo que no cabe en memoria en el directorio actual.
            connection.execute(f"SET temp_directory = {literal(staging / 'duckdb')}")
            connection.execute("SET enable_progress_bar = false")
            _create_calendar(
                connection, _calendar(connection, config, interim_dir, vintages).valid
            )

            parts_dir = staging / "parts"
            parts_dir.mkdir()
            parts = []
            start = perf_counter()
            for number, vintage in enumerate(vintages, start=1):
                vintage_start = perf_counter()
                part = parts_dir / f"vintage={vintage}.parquet"
                query = _vintage_query(config, variant, interim_dir, vintage)
                connection.execute(
                    f"COPY ({query}) TO {literal(part)} (FORMAT parquet, COMPRESSION zstd)"
                )
                parts.append(part)
                now = perf_counter()
                print(
                    f"[{number}/{len(vintages)}] {vintage} {variant:<8}{now - vintage_start:>8.1f} s"
                    f"  (total {now - start:.1f} s)",
                    flush=True,
                )

            candidates = connection.sql(f"FROM {_parquet_list(parts)}")
            report.funnel = exclusion_funnel(candidates)
            report.censored = censored_summary(
                connection, config, interim_dir, vintages
            )

            # Concatena los vintages en orden: con preserve_insertion_order (activo por defecto) no hace falta ordenar
            # de nuevo, y dos ejecuciones dan el mismo fichero (G05).
            new_partition = table_partition(staging / "processed", variant)
            new_partition.mkdir(parents=True)
            table_path = new_partition / PARQUET_NAME
            connection.execute(
                f"""
                COPY (SELECT {", ".join(MODELING_COLUMNS)} FROM {_parquet_list(parts)}
                      WHERE exclusion_reason IS NULL)
                TO {literal(table_path)} (FORMAT parquet, COMPRESSION zstd)
                """
            )
            table = connection.sql(f"FROM read_parquet({literal(table_path)})")
            [[report.rows]] = table.query("t", "SELECT count(*) FROM t").fetchall()
            report.errors = check_modeling_table(connection, table, report.funnel)
        # La conexión ya está cerrada: Windows no deja mover ficheros abiertos.
        if not report.errors:
            tables = funnel_tables(report.funnel, report.censored)
            _publish(new_partition, processed_dir, variant, tables, report_dir, staging)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report


def _publish(
    new_partition: Path,
    processed_dir: Path,
    variant: str,
    tables: dict[str, Table],
    report_dir: Path,
    staging: Path,
) -> None:
    """Sustituye la partición de la variante y sus CSV. Los de la otra variante no se tocan.

    Los CSV se escriben primero como temporales dentro de `report_dir`: si falla la escritura (un CSV abierto en
    Excel, por ejemplo), aún no se ha movido nada. `os.replace` sustituye cada uno de forma atómica.
    """
    pending = []
    try:
        for name, table in tables.items():
            temporary = report_dir / f".{name}_{variant}.csv.tmp"
            write_table(table, temporary)
            pending.append((temporary, report_dir / f"{name}_{variant}.csv"))
        target = table_partition(processed_dir, variant)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.rename(staging / f"old-{variant}")
        new_partition.rename(target)
        for temporary, final in pending:
            os.replace(temporary, final)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


# --- Terminal ---------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.data.target",
        description="Genera la tabla de modelización de una variante y su embudo de exclusiones.",
    )
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument(
        "--vintages",
        type=int,
        nargs="+",
        metavar="YYYY",
        help="solo estos años (por defecto, todos los que haya en interim)",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase1.yaml"))
    parser.add_argument("--interim-dir", type=Path, default=Path("data/interim"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/target"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. Devuelve 0 si se publica, 1 si Q9 da error y 2 si no se pudo empezar.

    Argumentos: `--variant {main,strict}` (obligatorio), `--vintages YYYY ...` (por defecto, los de interim),
    `--config`, `--interim-dir`, `--processed-dir` y `--report-dir`.
    """
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
        vintages = available_vintages(args.interim_dir, args.vintages)
        report = build_modeling_table(
            config,
            args.variant,
            args.interim_dir,
            args.processed_dir,
            args.report_dir,
            vintages,
        )
    except (ConfigError, InterimError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo construir la tabla ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo escribir la salida ({error.strerror}). ¿Hay algún CSV abierto?",
            file=sys.stderr,
        )
        return 2
    print("\n" + report.summary())
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
