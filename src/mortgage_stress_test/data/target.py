"""Tabla de modelización: snapshots, población y target `default_12m` (docs/SPEC.md §3 y §4).

    uv run python -m mortgage_stress_test.data.target --variant main
    uv run python -m mortgage_stress_test.data.target --variant strict --vintages 2007 2008

Lee la capa interim y escribe, por variante:
- `data/processed/modeling_table/variant={main|strict}/data.parquet`: una fila por préstamo y snapshot válido.
- `reports/target/funnel_{variante}.csv`: embudo de exclusiones por `snapshot_date` y motivo (§4.6).
- `reports/target/censored_{variante}.csv`: fechas descartadas enteras por censura (`incomplete_window`).

**Estado: esqueleto (parte A).** Las constantes son definitivas; las funciones fijan el contrato y lanzan
`NotImplementedError`. Los tests de aceptación (`tests/test_target.py`) están marcados como xfail hasta la parte B.

Cómo se reparte el trabajo:
1. `snapshot_dates` decide qué fechas existen y cuáles se censuran (§4.2).
2. `classify_candidates` es el núcleo: una fila por candidata con sus variables, su resultado y su motivo de exclusión.
   Calcula también las filas excluidas, porque solo así se puede contar el embudo y probar que ninguna variable usa
   datos posteriores a `t`.
3. `exclusion_funnel` y `censored_summary` cuentan, con valores reales, lo que Q9 comprueba.
4. `funnel_tables` enmascara esos recuentos antes de publicarlos (§5.3).
5. `build_modeling_table` junta todo, comprueba Q9 y publica todo o nada, como la ingesta.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import duckdb

from mortgage_stress_test.data.config import VARIANTS, Config
from mortgage_stress_test.data.quality import Issue
from mortgage_stress_test.data.quality_report import Table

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
        """Resumen para la terminal: filas finales, exclusiones por motivo y errores Q9."""
        raise NotImplementedError


# --- Cálculo ----------------------------------------------------------------------------------------------------


def snapshot_dates(config: Config, start: date) -> SnapshotCalendar:
    """Fechas de snapshot desde `start` hasta el fin de datos (SPEC §4.2).

    - `quarterly`: marzo, junio, septiembre y diciembre; `monthly`: todos los meses. Siempre con día 1.
    - Una fecha `t` es válida si `t + horizon_months <= performance_cutoff`; si no, está censurada. Con la
      Release 48, la última válida es 2025-06.
    - `start` suele ser el primer periodo de los datos cargados; las fechas anteriores no tendrían candidatas.
    """
    raise NotImplementedError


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
    """
    raise NotImplementedError


def exclusion_funnel(candidates: duckdb.DuckDBPyRelation) -> list[FunnelRow]:
    """Embudo por `snapshot_date`, con valores reales y una fila por fecha válida, en orden (SPEC §4.6)."""
    raise NotImplementedError


def censored_summary(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    interim_dir: Path,
    vintages: Sequence[int],
) -> list[CensoredDate]:
    """Fechas censuradas con los préstamos que tienen registro en ellas (SPEC §4.6, "se listan aparte")."""
    raise NotImplementedError


def funnel_tables(
    funnel: Sequence[FunnelRow], censored: Sequence[CensoredDate]
) -> dict[str, Table]:
    """Tablas publicables `funnel` y `censored`, enmascaradas con `disclosure.mask_row` (SPEC §5.3).

    En cada fecha, los motivos y las filas finales suman las candidatas, así que se protegen como una fila: una
    celda de 1 a 9 préstamos sale como `<10` y se ocultan las que permitirían deducirla.
    """
    raise NotImplementedError


def check_modeling_table(
    connection: duckdb.DuckDBPyConnection,
    table: duckdb.DuckDBPyRelation,
    funnel: Sequence[FunnelRow],
) -> list[Issue]:
    """Q9 (SPEC §5.1): clave (`loan_id`, `snapshot_date`) duplicada, target nulo o embudo que no cuadra.

    Los mensajes solo contienen recuentos y fechas, nunca un `loan_id`.
    """
    raise NotImplementedError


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
    """
    raise NotImplementedError


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. Devuelve 0 si se publica, 1 si Q9 da error y 2 si no se pudo empezar.

    Argumentos: `--variant {main,strict}` (obligatorio), `--vintages YYYY ...` (por defecto, los de interim),
    `--config`, `--interim-dir`, `--processed-dir` y `--report-dir`.
    """
    raise NotImplementedError


if __name__ == "__main__":
    import sys

    sys.exit(main())
