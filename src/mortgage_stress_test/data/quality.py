"""Controles de calidad sobre el Parquet tipado: Q4-Q8 y W1 de docs/SPEC.md §5.

Q1, Q2 y Q3 comparan con el fichero de texto, así que están en `ingest.py`. Los mensajes contienen solo recuentos
y códigos: nunca identificadores ni filas de préstamos.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

ZERO_BALANCE_CODES = ("01", "02", "03", "09", "15", "16", "96")
DELINQUENCY_PATTERN = r"\d{2}|RA"

# Un código más largo que el campo del layout indica columnas desplazadas: podría ser cualquier dato, incluido un
# identificador, y no se muestra.
_MAX_CODE_LENGTH = 3


@dataclass(frozen=True, slots=True)
class Issue:
    """Un error (Q) o un aviso (W). `vintage` es nulo si afecta al conjunto cargado."""

    control: str
    message: str
    vintage: int | None = None

    def __str__(self) -> str:
        scope = "conjunto" if self.vintage is None else str(self.vintage)
        return f"{self.control} [{scope}] {self.message}"


def literal(value: str | Path) -> str:
    """Escribe un texto como literal SQL. COPY y los Parquet no admiten parámetros en todos los casos."""
    return "'" + str(value).replace("'", "''") + "'"


def check_vintage(
    connection: duckdb.DuckDBPyConnection, vintage: int, orig: Path, perf: Path
) -> list[Issue]:
    """Aplica los controles Q4-Q7 a un vintage."""
    orig_sql, perf_sql = (f"read_parquet({literal(path)})" for path in (orig, perf))
    counts = {
        "Q4": (
            "filas de originación con loan_id nulo o repetido",
            f"""SELECT count(*) - count(DISTINCT loan_id) FROM {orig_sql}""",
        ),
        "Q5": (
            "filas de rendimiento con (loan_id, period) nulo o repetido",
            f"""
            SELECT coalesce(sum(CASE WHEN loan_id IS NULL OR period IS NULL THEN n ELSE n - 1 END), 0)
            FROM (SELECT loan_id, period, count(*) AS n FROM {perf_sql} GROUP BY ALL)
            """,
        ),
        "Q6": (
            "filas de rendimiento sin originación",
            f"""
            SELECT count(*) FROM {perf_sql} AS p
            WHERE p.loan_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM {orig_sql} AS o WHERE o.loan_id = p.loan_id)
            """,
        ),
    }
    issues = []
    for control, (text, query) in counts.items():
        [found] = connection.execute(query).fetchone()
        if found:
            issues.append(Issue(control, f"{found} {text}", vintage))

    valid_zbc = ", ".join(map(literal, ZERO_BALANCE_CODES))
    domains = {
        "delinquency_code": f"NOT regexp_full_match(delinquency_code, {literal(DELINQUENCY_PATTERN)})",
        "zero_balance_code": f"zero_balance_code NOT IN ({valid_zbc})",
    }
    for column, invalid in domains.items():
        unknown = connection.execute(
            f"""
            SELECT CASE WHEN length({column}) <= {_MAX_CODE_LENGTH} THEN {column} END AS code, count(*)
            FROM {perf_sql} WHERE {invalid} GROUP BY code ORDER BY count(*) DESC, code LIMIT 10
            """
        ).fetchall()
        if unknown:
            detail = ", ".join(
                f"{code or '(texto largo, no se muestra)'}: {n}" for code, n in unknown
            )
            issues.append(
                Issue("Q7", f"códigos desconocidos en {column} ({detail})", vintage)
            )
    return issues


def check_set(
    connection: duckdb.DuckDBPyConnection,
    origs: Iterable[Path],
    perfs: Iterable[Path],
    cutoff: date,
) -> list[Issue]:
    """Comprueba lo que solo tiene sentido en el conjunto: `loan_id` entre vintages (Q4) y fin de datos (Q8)."""
    orig_sql, perf_sql = (
        f"read_parquet([{', '.join(map(literal, paths))}])" for paths in (origs, perfs)
    )
    issues = []
    [repeated] = connection.execute(
        f"SELECT count(loan_id) - count(DISTINCT loan_id) FROM {orig_sql}"
    ).fetchone()
    if repeated:
        issues.append(Issue("Q4", f"{repeated} loan_id repetidos en varios vintages"))
    [last] = connection.execute(f"SELECT max(period) FROM {perf_sql}").fetchone()
    if last != cutoff:
        found = "ninguno" if last is None else f"{last:%Y-%m}"
        issues.append(
            Issue("Q8", f"el último periodo es {found} y se esperaba {cutoff:%Y-%m}")
        )
    return issues


def null_warnings(
    connection: duckdb.DuckDBPyConnection, vintage: int, orig: Path, max_pct: float
) -> list[Issue]:
    """W1: porcentaje de nulos en FICO, LTV y DTI.

    El DTI se mide sin las refinanciaciones de ayuda (HARP o no), donde falta siempre por diseño. Un indicador nulo
    no prueba que lo sea, así que ese préstamo sí se cuenta: de ahí `IS DISTINCT FROM` en lugar de `<>`.
    """
    scopes = {
        "classic_fico": "true",
        "orig_ltv": "true",
        "orig_dti": "relief_refinance_indicator IS DISTINCT FROM 'Y'",
    }
    percentages = ", ".join(
        f"100.0 * count(*) FILTER (WHERE {scope} AND {column} IS NULL) / nullif(count(*) FILTER (WHERE {scope}), 0)"
        for column, scope in scopes.items()
    )
    row = connection.execute(
        f"SELECT {percentages} FROM read_parquet({literal(orig)})"
    ).fetchone()
    return [
        Issue("W1", f"{column}: {pct:.1f} % de nulos (umbral {max_pct:g} %)", vintage)
        for column, pct in zip(scopes, row, strict=True)
        if pct is not None and pct > max_pct
    ]
