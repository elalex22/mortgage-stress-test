"""Ingesta raw -> interim: de los ficheros de texto del SFLLD a Parquet tipado (docs/SPEC.md §2).

    uv run python -m mortgage_stress_test.data.ingest --vintage-set dev
    uv run python -m mortgage_stress_test.data.ingest --vintages 2007

Todo se escribe primero en un directorio temporal dentro de interim y solo se publica si ningún control da error.
Así, un fallo deja interim como estaba, y repetir la ejecución sustituye cada partición en lugar de añadirle filas.

Por la terminal salen únicamente recuentos, tiempos y códigos. Los mensajes de DuckDB copian la línea que falla, así
que nunca se muestran.
"""

import argparse
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter

import duckdb

from mortgage_stress_test.data.config import (
    VINTAGE_SETS,
    Config,
    ConfigError,
    load_config,
)
from mortgage_stress_test.data.quality import (
    Issue,
    check_set,
    check_vintage,
    literal,
    null_warnings,
)
from mortgage_stress_test.data.schema import (
    DELIMITER,
    ORIGINATION,
    PERFORMANCE,
    PERFORMANCE_DERIVED,
    Column,
    raw_columns,
)

# Dataset -> (abreviatura en el nombre del fichero, columnas).
DATASETS: dict[str, tuple[str, tuple[Column, ...]]] = {
    "origination": ("orig", ORIGINATION),
    "performance": ("perf", PERFORMANCE),
}
PARQUET_NAME = "data.parquet"

# Códigos que pueden llegar con un dígito y se normalizan a dos (SPEC §2.3, regla 4).
_TWO_DIGIT_CODES = ("delinquency_code", "zero_balance_code")

# Separador imposible en estos ficheros: hace que `read_csv` devuelva cada línea entera en una sola columna.
_NO_DELIMITER = "\x01"


class MissingFilesError(FileNotFoundError):
    """Falta algún fichero raw de los vintages pedidos."""


@dataclass(slots=True)
class FileResult:
    vintage: int
    dataset: str
    read: int = 0
    rejected: int = 0
    written: int = 0


@dataclass(slots=True)
class IngestReport:
    files: list[FileResult] = field(default_factory=list)
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)

    def summary(self) -> str:
        """Resumen agregado: filas leídas, rechazadas y escritas por vintage y fichero."""
        lines = [
            f"{'vintage':<9}{'fichero':<13}{'leídas':>13}{'rechazadas':>13}{'escritas':>13}"
        ]
        lines += [
            f"{f.vintage:<9}{f.dataset:<13}{f.read:>13,}{f.rejected:>13,}{f.written:>13,}"
            for f in self.files
        ]
        for title, issues in (("Errores", self.errors), ("Avisos", self.warnings)):
            if issues:
                lines += ["", f"{title}:", *(f"  {issue}" for issue in issues)]
        if self.errors:
            lines += ["", "No se ha escrito nada: interim queda como estaba."]
        return "\n".join(lines)


def ingest(
    config: Config, vintages: Sequence[int], raw_dir: Path, interim_dir: Path
) -> IngestReport:
    """Convierte los vintages indicados y los publica en `interim_dir` solo si no hay errores Q."""
    sources = locate_files(raw_dir, vintages)
    interim_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=interim_dir))
    try:
        with duckdb.connect() as connection:
            # Por defecto, DuckDB vuelca lo que no cabe en memoria en .tmp, dentro del directorio actual.
            connection.execute(f"SET temp_directory = {literal(staging / 'duckdb')}")
            connection.execute("SET enable_progress_bar = false")
            report = _build(connection, config, sources, staging)
        if not report.errors:
            _publish(report.files, staging, interim_dir)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report


def locate_files(raw_dir: Path, vintages: Sequence[int]) -> dict[tuple[int, str], Path]:
    """Busca cada fichero en `sample_YYYY/` o directamente en `raw_dir`. Si falta alguno, los enumera todos."""
    found, missing = {}, []
    for vintage in vintages:
        for dataset, (short_name, _) in DATASETS.items():
            name = f"sample_{short_name}_{vintage}.txt"
            candidates = (raw_dir / f"sample_{vintage}" / name, raw_dir / name)
            path = next((c for c in candidates if c.is_file()), None)
            if path is None:
                missing.append(name)
            else:
                found[vintage, dataset] = path
    if missing:
        raise MissingFilesError(f"Faltan ficheros en {raw_dir}: {', '.join(missing)}")
    return found


def partition(root: Path, dataset: str, vintage: int) -> Path:
    return root / dataset / f"vintage={vintage}"


def _build(
    connection: duckdb.DuckDBPyConnection,
    config: Config,
    sources: dict[tuple[int, str], Path],
    staging: Path,
) -> IngestReport:
    """Escribe y comprueba todos los vintages en staging. Sigue tras un error, para informar de todos a la vez."""
    report = IngestReport()
    start = perf_counter()

    for number, ((vintage, dataset), source) in enumerate(sources.items(), start=1):
        file_start = perf_counter()
        target = partition(staging, dataset, vintage) / PARQUET_NAME
        result = FileResult(vintage, dataset)
        report.files.append(result)
        try:
            report.errors += _convert(connection, source, target, result)
        except duckdb.Error as error:
            # Se omite el mensaje original a propósito: puede contener la línea del fichero.
            message = f"{dataset}: DuckDB no pudo leer o escribir el fichero ({type(error).__name__})"
            report.errors.append(Issue("Q1", message, vintage))
        now = perf_counter()
        print(
            f"[{number}/{len(sources)}] {vintage} {dataset:<12}{now - file_start:>8.1f} s"
            f"  (total {now - start:.1f} s)",
            flush=True,
        )

    paths = {key: partition(staging, key[1], key[0]) / PARQUET_NAME for key in sources}
    failed = {issue.vintage for issue in report.errors}
    for vintage in dict.fromkeys(vintage for vintage, _ in sources):
        if vintage in failed:
            continue
        orig, perf = (paths[vintage, dataset] for dataset in DATASETS)
        report.errors += check_vintage(connection, vintage, orig, perf)
        report.warnings += null_warnings(
            connection, vintage, orig, config.max_null_pct_key_fields
        )
    if not report.errors:
        origs, perfs = (
            [path for key, path in paths.items() if key[1] == dataset]
            for dataset in DATASETS
        )
        report.errors += check_set(connection, origs, perfs, config.performance_cutoff)
    return report


def _convert(
    connection: duckdb.DuckDBPyConnection,
    source: Path,
    target: Path,
    result: FileResult,
) -> list[Issue]:
    """Comprueba Q1-Q3 y escribe un fichero tipado. Con un error de estructura o conversión no llega a escribir."""
    columns = DATASETS[result.dataset][1]

    result.read, result.rejected = _count_lines(connection, source, len(columns))
    if result.rejected:
        message = f"{result.dataset}: {result.rejected} líneas no tienen {len(columns)} columnas"
        return [Issue("Q1", message, result.vintage)]

    cleaned = _cleaned_query(source, columns)
    typed = {column.name: _typed(column) for column in columns}

    failures = connection.execute(
        "SELECT "
        + ", ".join(
            f"count(*) FILTER (WHERE {name} IS NOT NULL AND ({expression}) IS NULL)"
            for name, expression in typed.items()
        )
        + f" FROM ({cleaned})"
    ).fetchone()
    issues = [
        Issue(
            "Q2",
            f"{result.dataset}.{column.name}: {count} valores no se convierten a {column.dtype}",
            result.vintage,
        )
        for column, count in zip(columns, failures, strict=True)
        if count
    ]
    if issues:
        return issues

    if result.dataset == "performance":
        typed = _with_delinquency_months(typed)
    select = ", ".join(f"{expression} AS {name}" for name, expression in typed.items())
    target.parent.mkdir(parents=True)
    connection.execute(
        f"COPY (SELECT {select} FROM ({cleaned})) TO {literal(target)} (FORMAT parquet, COMPRESSION zstd)"
    )
    [in_parquet] = connection.execute(
        f"SELECT count(*) FROM read_parquet({literal(target)})"
    ).fetchone()
    if in_parquet != result.read:
        message = f"{result.dataset}: {result.read} líneas en raw y {in_parquet} filas en Parquet"
        return [Issue("Q3", message, result.vintage)]
    return []


def _count_lines(
    connection: duckdb.DuckDBPyConnection, source: Path, num_columns: int
) -> tuple[int, int]:
    """Q1: cuenta las líneas del fichero y las que no tienen `num_columns - 1` separadores.

    Se cuentan los separadores en lugar de confiar en el lector de CSV porque DuckDB acepta uno de más si no le
    sigue nada. Una línea vacía llega como NULL y cuenta como rechazada.
    """
    separators = f"length(line) - length(replace(line, {literal(DELIMITER)}, ''))"
    return connection.execute(
        f"""
        SELECT count(*), count(*) FILTER (WHERE coalesce({separators}, 0) <> {num_columns - 1})
        FROM {_read_text(source, {"line": "VARCHAR"}, _NO_DELIMITER)}
        """
    ).fetchone()


def _read_text(source: Path, columns: dict[str, str], delimiter: str) -> str:
    """Lectura sin inferencia de tipos ni comillas especiales: un nombre puede contener `"`."""
    names = ", ".join(
        f"{literal(name)}: {literal(dtype)}" for name, dtype in columns.items()
    )
    return (
        f"read_csv({literal(source)}, columns = {{{names}}}, delim = {literal(delimiter)}, header = false, "
        "auto_detect = false, quote = '', escape = '')"
    )


def _cleaned_query(source: Path, columns: tuple[Column, ...]) -> str:
    """Texto sin espacios en los extremos, con el vacío y los códigos "no disponible" de cada columna como NULL."""
    expressions = []
    for column in columns:
        expression = f"nullif(trim({column.name}), '')"
        for code in column.null_codes:
            expression = f"nullif({expression}, {literal(code)})"
        expressions.append(f"{expression} AS {column.name}")
    return f"SELECT {', '.join(expressions)} FROM {_read_text(source, raw_columns(columns), DELIMITER)}"


def _typed(column: Column) -> str:
    """Expresión SQL que convierte el texto ya limpio; da NULL si no es convertible, lo que detecta Q2."""
    name = column.name
    if column.dtype == "DATE":
        return (
            f"CASE WHEN regexp_full_match({name}, '\\d{{6}}') "
            f"THEN CAST(try_strptime({name} || '01', '%Y%m%d') AS DATE) END"
        )
    if column.dtype == "SMALLINT":
        # Sin el patrón, TRY_CAST redondearía '75.4' a 75 sin avisar.
        return f"CASE WHEN regexp_full_match({name}, '[+-]?\\d+') THEN TRY_CAST({name} AS SMALLINT) END"
    if name in _TWO_DIGIT_CODES:
        return f"CASE WHEN length({name}) = 1 AND regexp_full_match({name}, '\\d') THEN '0' || {name} ELSE {name} END"
    return f"TRY_CAST({name} AS {column.dtype})"


def _with_delinquency_months(typed: dict[str, str]) -> dict[str, str]:
    """Añade `delinquency_months` justo después del código del que sale. RA y XX no tienen meses."""
    [(derived, dtype)] = PERFORMANCE_DERIVED.items()
    code = "delinquency_code"
    months = f"CASE WHEN regexp_full_match({code}, '\\d{{1,2}}') THEN CAST({code} AS {dtype}) END"
    result = {}
    for name, expression in typed.items():
        result[name] = expression
        if name == code:
            result[derived] = months
    return result


def _publish(files: list[FileResult], staging: Path, interim_dir: Path) -> None:
    """Sustituye la partición entera de cada fichero. Las de vintages no pedidos no se tocan."""
    for result in files:
        source = partition(staging, result.dataset, result.vintage)
        target = partition(interim_dir, result.dataset, result.vintage)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.rename(staging / f"old-{result.dataset}-{result.vintage}")
        source.rename(target)
        result.written = result.read


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.data.ingest",
        description="Convierte los ficheros de texto del SFLLD en Parquet tipado.",
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--vintage-set",
        choices=VINTAGE_SETS,
        help="lista de vintages de la configuración (por defecto, data.vintage_set)",
    )
    which.add_argument(
        "--vintages",
        type=int,
        nargs="+",
        metavar="YYYY",
        help="solo estos años, por ejemplo --vintages 2007 2008",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase1.yaml"))
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--interim-dir", type=Path, default=Path("data/interim"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. Devuelve 0 si se ha publicado, 1 si hay errores de datos y 2 si no se pudo empezar."""
    args = _parse_args(argv)
    try:
        config = load_config(args.config)
        if args.vintages:
            vintages = tuple(sorted(set(args.vintages)))
            if unknown := set(vintages) - set(config.vintages_full):
                raise ConfigError(f"Años fuera de vintages_full: {sorted(unknown)}")
        else:
            vintages = config.vintages(args.vintage_set)
        report = ingest(config, vintages, args.raw_dir, args.interim_dir)
    except (ConfigError, MissingFilesError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print("\n" + report.summary())
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
