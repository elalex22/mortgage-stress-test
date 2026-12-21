"""Lectura de las series externas descargadas a tablas ordenadas (docs/SPEC_fase2.md §2.1-§2.4).

Formato real de cada fichero, comprobado en fhfa.gov el 2026-12-21:

- **HPI zip3** (`hpi_at_zip3.xlsx`, solo existe en Excel): 4 filas de título y la cabecera
  `Three-Digit ZIP Code | Year | Quarter | Index (NSA) | Index Type`. El zip3 viene como NÚMERO (`10`, no `010`), así
  que hay que rellenarlo con ceros. Cuando la muestra de un zip3 es pequeña, FHFA publica en su lugar el índice de su
  área metropolitana o del resto del estado (`Index Type`); para nosotros sigue siendo "el índice del zip3".
- **HPI estatal** (`hpi_at_state.csv`): sin cabecera, `estado,año,trimestre,índice` (50 estados y DC; sin PR).
- **PMMS** (`MORTGAGE30US.csv`, `MORTGAGE15US.csv`): `date,value` semanal, como lo guarda `pd.external`.

Los dos HPI se devuelven como `geo, qidx, hpi`, con `qidx = año × 4 + (trimestre − 1)`: un entero que permite restar
trimestres con una resta normal (4T-2007 − 1T-2005 = 11).
"""

import csv
import re
import zipfile
from collections.abc import Mapping
from datetime import date
from pathlib import Path

import openpyxl
import polars as pl
from openpyxl.utils.exceptions import InvalidFileException

ZIP3_HEADER = ("Three-Digit ZIP Code", "Year", "Quarter", "Index (NSA)", "Index Type")
# Filas en las que se busca la cabecera. Hoy está en la 5.ª; se busca por su texto para tolerar una fila más o menos
# de título, pero no un cambio de columnas.
_HEADER_SEARCH_ROWS = 20
# Marcas de "sin dato" de FHFA (celda vacía) y de FRED (un punto).
_EMPTY = (None, "", ".")

HPI_SCHEMA = {"geo": pl.String, "qidx": pl.Int32, "hpi": pl.Float64}
PMMS_SCHEMA = {"term": pl.Int32, "month": pl.Date, "rate": pl.Float64}


class HpiFormatError(ValueError):
    """El fichero descargado no tiene el formato esperado: FHFA o FRED lo han cambiado."""


def quarter_index(year: int, quarter: int) -> int:
    return year * 4 + quarter - 1


def _number(value, path: Path, line: int, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise HpiFormatError(
            f"{path.name}, fila {line}: {name} {value!r} no es un número"
        ) from None


def _quarter(year, quarter, path: Path, line: int) -> int:
    y, q = _number(year, path, line, "año"), _number(quarter, path, line, "trimestre")
    if not (y.is_integer() and q.is_integer() and 1 <= q <= 4):
        raise HpiFormatError(
            f"{path.name}, fila {line}: trimestre {year}-{quarter} no válido"
        )
    return quarter_index(int(y), int(q))


def read_hpi_zip3(path: Path) -> pl.DataFrame:
    """HPI all-transactions por zip3 (FHFA, XLSX). Las celdas sin índice se descartan."""
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        OSError,
        KeyError,
        ValueError,
    ) as error:
        # Un XLSX es un ZIP: según cómo esté roto, openpyxl falla con uno u otro de estos tipos.
        raise HpiFormatError(
            f"{path.name} no es un Excel legible ({type(error).__name__})"
        ) from None
    try:
        rows = workbook.worksheets[0].iter_rows(values_only=True)
        for header_line, row in enumerate(rows, start=1):
            cells = tuple(
                str(c).strip() if c is not None else None
                for c in row[: len(ZIP3_HEADER)]
            )
            if cells == ZIP3_HEADER:
                break
            if header_line >= _HEADER_SEARCH_ROWS:
                raise HpiFormatError(
                    f"{path.name}: no se encuentra la cabecera {list(ZIP3_HEADER)} en las primeras "
                    f"{_HEADER_SEARCH_ROWS} filas; FHFA ha cambiado el formato"
                )
        else:
            raise HpiFormatError(
                f"{path.name}: sin cabecera; FHFA ha cambiado el formato"
            )

        geos, qidx, values = [], [], []
        for line, row in enumerate(rows, start=header_line + 1):
            zip3, year, quarter, index = (row + (None,) * 4)[:4]
            if zip3 is None and year is None:
                continue  # filas vacías al final de la hoja
            if index in _EMPTY:
                continue
            code = str(zip3).strip()
            if isinstance(zip3, float) and zip3.is_integer():
                code = str(int(zip3))
            if not re.fullmatch(r"\d{1,3}", code):
                raise HpiFormatError(
                    f"{path.name}, fila {line}: zip3 {zip3!r} no válido"
                )
            geos.append(code.zfill(3))
            qidx.append(_quarter(year, quarter, path, line))
            values.append(_number(index, path, line, "índice"))
    finally:
        workbook.close()
    return _hpi_frame(geos, qidx, values, path)


def read_hpi_state(path: Path) -> pl.DataFrame:
    """HPI all-transactions por estado (FHFA, CSV sin cabecera)."""
    geos, qidx, values = [], [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for line, row in enumerate(csv.reader(f), start=1):
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != 4:
                raise HpiFormatError(
                    f"{path.name}, fila {line}: se esperaban 4 campos (estado, año, trimestre, índice) y hay "
                    f"{len(row)}; FHFA ha cambiado el formato"
                )
            state, year, quarter, index = (cell.strip() for cell in row)
            if not re.fullmatch(r"[A-Z]{2}", state):
                raise HpiFormatError(
                    f"{path.name}, fila {line}: estado {state!r} no válido"
                )
            if index in _EMPTY:
                continue
            geos.append(state)
            qidx.append(_quarter(year, quarter, path, line))
            values.append(_number(index, path, line, "índice"))
    return _hpi_frame(geos, qidx, values, path)


def _hpi_frame(geos: list, qidx: list, values: list, path: Path) -> pl.DataFrame:
    frame = pl.DataFrame({"geo": geos, "qidx": qidx, "hpi": values}, schema=HPI_SCHEMA)
    if frame.is_empty():
        raise HpiFormatError(f"{path.name} no tiene ningún índice")
    if frame.select(pl.struct("geo", "qidx").is_duplicated().any()).item():
        raise HpiFormatError(
            f"{path.name}: hay trimestres repetidos para una misma zona"
        )
    if (frame["hpi"] <= 0).any():
        raise HpiFormatError(f"{path.name}: hay índices no positivos")
    return frame.sort("geo", "qidx")


def read_pmms(path: Path) -> pl.DataFrame:
    """PMMS semanal → media mensual (§2.4). Las semanas sin dato no cuentan en la media."""
    weeks: list[tuple[date, float]] = []
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        if next(reader, None) != ["date", "value"]:
            raise HpiFormatError(f"{path.name}: la cabecera debe ser date,value")
        for line, row in enumerate(reader, start=2):
            if not row:
                continue
            if len(row) != 2:
                raise HpiFormatError(f"{path.name}, fila {line}: se esperaban 2 campos")
            day, value = row
            if value.strip() in _EMPTY:
                continue
            try:
                weeks.append((date.fromisoformat(day), float(value)))
            except ValueError:
                raise HpiFormatError(
                    f"{path.name}, fila {line}: {row!r} no válido"
                ) from None
    if not weeks:
        raise HpiFormatError(f"{path.name} no tiene ninguna observación")
    return (
        pl.DataFrame(weeks, schema={"day": pl.Date, "rate": pl.Float64}, orient="row")
        .group_by(pl.col("day").dt.truncate("1mo").alias("month"))
        .agg(pl.col("rate").mean())
        .sort("month")
    )


def pmms_table(paths: Mapping[int, Path]) -> pl.DataFrame:
    """Une las series mensuales, cada una marcada con su plazo en años (30 o 15): `term, month, rate`."""
    frames = [
        read_pmms(path).with_columns(pl.lit(term).alias("term"))
        for term, path in sorted(paths.items())
    ]
    return pl.concat(frames).select(pl.col("term").cast(pl.Int32), "month", "rate")
