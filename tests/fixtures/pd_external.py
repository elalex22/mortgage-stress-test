"""Series externas sintéticas con el MISMO formato que las reales (comprobado en fhfa.gov el 2026-12-21).

- HPI zip3: XLSX con 4 filas de título, la cabecera en la 5.ª y el zip3 como NÚMERO (`10`, no `010`).
- HPI estatal: CSV sin cabecera, `estado,año,trimestre,índice`.
- PMMS: CSV `date,value` semanal, como lo guarda `pd.external` tras convertir el JSON de FRED.

Ningún test descarga nada: estas funciones escriben los ficheros que la descarga habría dejado en data/external/.
"""

from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

import openpyxl
import polars as pl

ZIP3_TITLE_ROWS = (
    "FHFA HPI® for Three-Digit ZIP Codes (All-Transactions Index)\nDevelopmental Indexes",
    None,
    "* These indexes should be considered developmental.",
    "Not Seasonally Adjusted (NSA) ",
)
ZIP3_HEADER = ("Three-Digit ZIP Code", "Year", "Quarter", "Index (NSA)", "Index Type")
NATIVE = "Native 3-Digit ZIP index"

# (zip3 como número, año, trimestre, índice o None)
Zip3Row = tuple[int, int, int, float | None]
# (estado, año, trimestre, índice)
StateRow = tuple[str, int, int, float]


def write_zip3_xlsx(
    path: Path, rows: Iterable[Zip3Row], header: tuple[str, ...] = ZIP3_HEADER
) -> Path:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "HPI_AT_3zip"
    for title in ZIP3_TITLE_ROWS:
        sheet.append([title])
    sheet.append(list(header))
    for zip3, year, quarter, index in rows:
        sheet.append([zip3, year, quarter, index, NATIVE])
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


def write_state_csv(path: Path, rows: Iterable[StateRow]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{s},{y},{q},{i:.2f}" for s, y, q, i in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_pmms_csv(path: Path, weeks: Mapping[date, float | None]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["date,value"] + [
        f"{d.isoformat()},{'' if v is None else v}" for d, v in sorted(weeks.items())
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def quarters(first: tuple[int, int], last: tuple[int, int]) -> list[tuple[int, int]]:
    """Trimestres (año, trimestre) de `first` a `last`, ambos incluidos."""
    start, end = first[0] * 4 + first[1] - 1, last[0] * 4 + last[1] - 1
    return [(q // 4, q % 4 + 1) for q in range(start, end + 1)]


def hpi_frame(series: Mapping[str, Mapping[tuple[int, int], float]]) -> pl.DataFrame:
    """Tabla `geo, qidx, hpi` como la devuelven los lectores de `pd.hpi`, para tests de SQL sin ficheros."""
    rows = [
        {"geo": geo, "qidx": year * 4 + quarter - 1, "hpi": float(value)}
        for geo, values in series.items()
        for (year, quarter), value in values.items()
    ]
    return pl.DataFrame(
        rows, schema={"geo": pl.String, "qidx": pl.Int32, "hpi": pl.Float64}
    )


def pmms_frame(monthly: Mapping[tuple[int, date], float]) -> pl.DataFrame:
    """Tabla `term, month, rate` como la de `pd.hpi.pmms_table`."""
    rows = [
        {"term": term, "month": month, "rate": rate}
        for (term, month), rate in monthly.items()
    ]
    return pl.DataFrame(
        rows, schema={"term": pl.Int32, "month": pl.Date, "rate": pl.Float64}
    )
