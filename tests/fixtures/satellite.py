"""Series macro sintéticas con el MISMO formato que las reales (Fase 3).

- FRED: CSV `date,value`, como lo guarda `satellite.external` tras convertir el JSON. Un dato ausente queda vacío.
- Fed: los tres CSV de 2026, con su cabecera literal (comprobada en federalreserve.gov el 2026-12-29), fin de línea CRLF,
  `Date` como `2026 Q1` y los huecos vacíos.

Los valores son inventados y deterministas (dependen solo de la fecha), para que los tests puedan calcular a mano lo que
esperan. Ningún test descarga nada: `FakeServer` sustituye a `urlopen`.
"""

import io
import json
import math
import urllib.error
from bisect import bisect_left
from collections.abc import Callable, Iterable, Mapping
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
import polars as pl
from fixtures.pd_external import quarters, write_state_csv

FED_HEADER = (
    "Scenario Name,Date,Real GDP growth,Nominal GDP growth,Real disposable income growth,"
    "Nominal disposable income growth,Unemployment rate,CPI inflation rate,3-month Treasury rate,"
    "5-year Treasury yield,10-year Treasury yield,BBB corporate yield,Mortgage rate,Prime rate,"
    "Dow Jones Total Stock Market Index (Level),House Price Index (Level),"
    "Commercial Real Estate Price Index (Level),Market Volatility Index (Level)"
)
FED_FILES = {
    "historic": "2026_Final_Historic_Domestic.csv",
    "baseline": "2026_Final_Supervisory_Baseline_Domestic.csv",
    "severely_adverse": "2026_Final_Supervisory_Severely_Adverse_Domestic.csv",
}
FED_NAMES = {
    "historic": "Actual",
    "baseline": "Supervisory Baseline",
    "severely_adverse": "Supervisory Severely Adverse",
}
# Último mes publicado y último trimestre del HPI en las series observadas sintéticas.
LAST_MONTH = (2026, 9)
LAST_QUARTER = (2026, 3)
MISSING_MONTH = (2025, 10)  # sin paro por el cierre del Gobierno, como en la realidad


def unemployment(year: int, month: int) -> float:
    return round(4 + (year % 7) * 0.5 + month * 0.01, 4)


def fhfa_index(year: int, quarter: int) -> float:
    return float(100 + (year - 1975) * 4 + quarter)


def history_row(year: int, quarter: int) -> dict[str, float]:
    """Una fila de la historia de la Fed. El paro y los precios no coinciden con FRED a propósito."""
    return {
        "Real GDP growth": round((year % 5) + quarter * 0.1, 4),
        "Unemployment rate": round(4 + (year % 7) * 0.5 + quarter * 0.03, 4),
        "House Price Index (Level)": float(200 + (year - 1976) * 4 + quarter),
        "Mortgage rate": round(3 + (year % 9) * 0.4 + quarter * 0.05, 4),
        "BBB corporate yield": round(5 + (year % 4) * 0.3 + quarter * 0.02, 4),
        "10-year Treasury yield": round(2 + (year % 6) * 0.2, 4),
    }


def scenario_row(name: str) -> Callable[[int, int], dict[str, float]]:
    """Filas de un escenario: `h` es el número de trimestres desde 2025T4."""
    slope = {"baseline": 0.01, "severely_adverse": 0.4}[name]
    price = {"baseline": 0.005, "severely_adverse": -0.02}[name]
    jump = history_row(2025, 4)["House Price Index (Level)"]

    def row(year: int, quarter: int) -> dict[str, float]:
        h = year * 4 + quarter - 1 - (2025 * 4 + 3)
        return {
            "Real GDP growth": round(2 - h * slope, 4),
            "Unemployment rate": round(4.5 + h * slope, 4),
            "House Price Index (Level)": round(jump * (1 + price * h), 4),
            "Mortgage rate": round(6 + h * slope / 4, 4),
            "BBB corporate yield": round(5 + h * slope / 2, 4),
            "10-year Treasury yield": 4.0,
        }

    return row


def fed_text(
    name: str,
    rows: Iterable[tuple[int, int]],
    values: Callable[[int, int], Mapping[str, float | None]],
    header: str = FED_HEADER,
) -> str:
    columns = header.split(",")
    lines = [header]
    for year, quarter in rows:
        known = {"Scenario Name": name, "Date": f"{year} Q{quarter}"}
        cells = values(year, quarter)
        line = []
        for column in columns:
            value = known.get(column, cells.get(column, 1))
            line.append("" if value is None else str(value))
        lines.append(",".join(line))
    return "\r\n".join(lines) + "\r\n"


def fed_payload(key: str) -> str:
    if key == "historic":
        return fed_text(
            FED_NAMES[key], quarters((1976, 1), (2025, 4)), history_row
        )  # fmt: skip
    return fed_text(FED_NAMES[key], quarters((2026, 1), (2029, 1)), scenario_row(key))


def months(first: tuple[int, int], last: tuple[int, int]) -> list[tuple[int, int]]:
    start, end = first[0] * 12 + first[1] - 1, last[0] * 12 + last[1] - 1
    return [(m // 12, m % 12 + 1) for m in range(start, end + 1)]


def monthly_observations() -> list[tuple[str, str]]:
    return [
        (
            date(y, m, 1).isoformat(),
            "." if (y, m) == MISSING_MONTH else str(unemployment(y, m)),
        )
        for y, m in months((2000, 1), LAST_MONTH)
    ]


def quarterly_observations() -> list[tuple[str, str]]:
    return [
        (date(y, 3 * q - 2, 1).isoformat(), str(fhfa_index(y, q)))
        for y, q in quarters((1999, 1), LAST_QUARTER)
    ]


def write_fred_csv(path: Path, observations: Iterable[tuple[str, str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["date,value"] + [f"{d},{'' if v == '.' else v}" for d, v in observations]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_fed_csv(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("ascii"))
    return path


def write_external(directory: Path, states: Iterable[str]) -> Path:
    """Un data/external/ completo, como lo dejarían `satellite.external` y `pd.external`."""
    states = list(states)
    write_fred_csv(directory / "fred" / "UNRATE.csv", monthly_observations())
    write_fred_csv(directory / "fred" / "USSTHPI.csv", quarterly_observations())
    for state in states:
        write_fred_csv(directory / "fred" / f"{state}UR.csv", monthly_observations())
    for key, filename in FED_FILES.items():
        write_fed_csv(directory / "fed" / filename, fed_payload(key))
    write_state_csv(
        directory / "hpi" / "hpi_at_state.csv",
        [
            (state, y, q, fhfa_index(y, q) + i)
            for i, state in enumerate(states)
            for y, q in quarters((1999, 1), LAST_QUARTER)
        ],
    )
    return directory


class FakeServer:
    """Responde a FRED y a la Fed según la URL y anota las peticiones.

    `fail` hace que FRED devuelva un error HTTP. `fed` y `fred` sustituyen la respuesta de un fichero concreto.
    """

    def __init__(self, fail: bool = False):
        self.requests: list[str] = []
        self.fail = fail
        self.fed: dict[str, str] = {}
        self.fred: dict[str, list[tuple[str, str]]] = {}

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requests.append(url)
        if "stlouisfed" in url:
            if self.fail:
                raise urllib.error.HTTPError(url, 400, f"Bad Request {url}", {}, None)
            series = parse_qs(urlsplit(url).query)["series_id"][0]
            default = (
                quarterly_observations()
                if series == "USSTHPI"
                else monthly_observations()
            )
            observations = [
                {"date": d, "value": v} for d, v in self.fred.get(series, default)
            ]
            return io.BytesIO(json.dumps({"observations": observations}).encode())
        filename = url.rsplit("/", 1)[-1]
        for key, known in FED_FILES.items():
            if filename == known:
                return io.BytesIO(self.fed.get(key, fed_payload(key)).encode("ascii"))
        raise AssertionError(f"URL inesperada: {url}")


# --- Celdas para la etapa 1 ----------------------------------------------------------------------------------------

SEGMENTS = ("current", "delinquent")
INDEX_QUARTERS = [
    date(y, m, 1)
    for y in range(2002, 2026)
    for m in (3, 6, 9, 12)
    if date(y, m, 1) <= date(2025, 6, 1)
]
COHORT_UPPER_YEARS = (2002, 2004, 2008, 2012, 2019)
# Efectos verdaderos: uno por grupo de edad (0..6, 7-9, 10+) y uno por grupo de cosecha.
TRUE_AGE = (-0.9, -0.3, 0.0, 0.2, 0.3, 0.35, 0.3, 0.1, -0.2)
TRUE_COHORT = (-0.2, 0.1, 0.5, -0.3, -0.4, -0.1)
BANDS = (-20, -16, -12)  # PD de 0,8 %, 2 % y 5 %


def age_group(age_year: int) -> int:
    return age_year if age_year <= 6 else (7 if age_year <= 9 else 8)


def true_index(segment: str, day: date) -> float:
    """Un índice con crisis en 2009 y algo de oscilación; en mora, con menos amplitud."""
    year = day.year + (day.month - 3) / 12
    shape = 0.9 * math.exp(-(((year - 2009.5) / 1.5) ** 2)) + 0.15 * math.sin(year) - 0.2  # fmt: skip
    return shape if segment == "current" else 0.6 * shape + 0.1


def cell_pd(band: int) -> float:
    return 1 / (1 + math.exp(-(0.25 * band + 0.125)))


def make_cells(
    *, rows: int = 4000, seed: int | None = None, aided: bool = False
) -> pl.DataFrame:
    """Celdas con el formato de `oe_cells`, generadas con índice, edad y cosecha conocidos.

    Sin `seed`, los defaults son los esperados exactos (sin ruido); con `seed`, un sorteo binomial. Con `aided`, además,
    filas en ayuda activa de 2019-06 a 2021-12 con muchos más defaults, que la etapa 1 no debe ver.
    """
    rng = np.random.default_rng(seed)
    out = []
    for segment in SEGMENTS:
        for day in INDEX_QUARTERS:
            for age_year in range(11):
                # La cosecha es el año del snapshot menos la edad, o uno menos según el mes: como en los datos.
                for vintage in (day.year - age_year, day.year - age_year - 1):
                    if vintage < 1999:
                        continue
                    shift = (
                        true_index(segment, day)
                        + TRUE_AGE[age_group(age_year)]
                        + TRUE_COHORT[bisect_left(COHORT_UPPER_YEARS, vintage)]
                    )
                    for band in BANDS:
                        pd = cell_pd(band)
                        p = 1 / (1 + (1 - pd) / pd * math.exp(-shift))
                        cell = {
                            "snapshot_date": day,
                            "segment": segment,
                            "age_year": age_year,
                            "vintage": vintage,
                            "pd_band": band,
                            "in_forbearance": None if day.year < 2014 else False,
                            "no_hpi": False,
                            "rows": rows,
                            "defaults": rows * p if seed is None else float(rng.binomial(rows, p)),
                            "expected": rows * pd,
                        }  # fmt: skip
                        out.append(cell)
                        if aided and date(2019, 6, 1) <= day <= date(2021, 12, 1):
                            out.append({**cell, "in_forbearance": True, "defaults": rows * min(1.0, 8 * p)})  # fmt: skip
    return pl.DataFrame(
        out,
        schema={
            "snapshot_date": pl.Date,
            "segment": pl.String,
            "age_year": pl.Int32,
            "vintage": pl.Int16,
            "pd_band": pl.Int32,
            "in_forbearance": pl.Boolean,
            "no_hpi": pl.Boolean,
            "rows": pl.Int64,
            "defaults": pl.Float64,
            "expected": pl.Float64,
        },
    )


def write_cells(
    processed_dir: Path, cells: pl.DataFrame, variant: str = "main"
) -> Path:
    path = processed_dir / "oe_cells" / f"variant={variant}" / "data.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    cells.write_parquet(path)
    return path


# --- Etapa 2: un mundo con crisis y un índice con coeficientes conocidos -------------------------------------------

INDEX_SPECIFICATIONS = {
    "main": ("main", "no_cohort", "cohort_pairs", "without_2021"),
    "strict": ("main",),
}


def crisis_unemployment(year: int, month: int) -> float:
    t = year + (month - 1) / 12
    return round(5 + 4 * math.exp(-(((t - 2010) / 1.5) ** 2)) + 0.5 * math.sin(1.7 * t), 4)  # fmt: skip


def crisis_hpi(year: int, quarter: int) -> float:
    t = year + (quarter - 1) / 4
    return round(200 + 5 * (t - 2000) + 40 * math.exp(-(((t - 2006.5) / 2) ** 2)) + 3 * math.sin(2.3 * t), 4)  # fmt: skip


def write_crisis_external(directory: Path) -> Path:
    """Como `write_external`, pero con una crisis en el paro y en los precios (mismo formato y mismo hueco)."""
    write_external(directory, ["CA"])
    write_fred_csv(
        directory / "fred" / "UNRATE.csv",
        [
            (
                date(y, m, 1).isoformat(),
                "." if (y, m) == MISSING_MONTH else str(crisis_unemployment(y, m)),
            )
            for y, m in months((2000, 1), LAST_MONTH)
        ],
    )
    write_fred_csv(
        directory / "fred" / "USSTHPI.csv",
        [
            (date(y, 3 * q - 2, 1).isoformat(), str(crisis_hpi(y, q)))
            for y, q in quarters((1999, 1), LAST_QUARTER)
        ],
    )
    return directory


def true_variables(day: date) -> tuple[float, float, float]:
    """`unemp_level`, `unemp_change` y `hpi_growth` de la ventana `t-1` a `t+3`, calculados aparte del código."""
    t = day.year * 4 + day.month // 3 - 1

    def unemployment_of(q: int) -> float:
        year, first = q // 4, 3 * (q % 4) + 1
        values = [
            crisis_unemployment(year, m)
            for m in range(first, first + 3)
            if (year, m) != MISSING_MONTH
        ]
        return sum(values) / len(values)

    def price_of(q: int) -> float:
        return crisis_hpi(q // 4, q % 4 + 1)

    window = [unemployment_of(t + k) for k in range(-1, 4)]
    return (
        sum(window) / 5,
        window[-1] - window[0],
        math.log(price_of(t + 3) / price_of(t - 1)),
    )


def linear_index(
    beta: tuple[float, float, float, float], *, noise: float = 0.005, seed: int = 1
) -> dict[tuple[str, date], float]:
    """`z = β0 + β1·nivel + β2·cambio + β3·precio + ruido`; en mora, el mismo por 0,6."""
    rng = np.random.default_rng(seed)
    out = {}
    for segment, scale in zip(SEGMENTS, (1.0, 0.6), strict=True):
        for day in INDEX_QUARTERS:
            fitted = beta[0] + sum(
                b * x for b, x in zip(beta[1:], true_variables(day), strict=True)
            )
            out[segment, day] = scale * (fitted + noise * rng.standard_normal())
    return out


def write_index(
    report_dir: Path, variant: str, index: Mapping[tuple[str, date], float]
) -> Path:
    """El `index_by_quarter_{v}.csv` que dejaría `satellite.index`, con sus trimestres excluidos."""
    lines = ["specification,segment,snapshot_date,z,std_error,excluded"]
    for specification in INDEX_SPECIFICATIONS[variant]:
        last_excluded = (
            date(2021, 12, 1) if specification == "without_2021" else date(2021, 3, 1)
        )
        for (segment, day), z in index.items():
            excluded = str(date(2019, 6, 1) <= day <= last_excluded).lower()
            lines.append(
                f"{specification},{segment},{day.isoformat()},{z:.6f},0.01,{excluded}"
            )
    path = report_dir / f"index_by_quarter_{variant}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_world(
    directory: Path, beta: tuple[float, float, float, float]
) -> tuple[Path, Path]:
    """Carpetas `external/`, `reports/` y `processed/` con las que puede correr `satellite.fit`."""
    external = write_crisis_external(directory / "external")
    reports = directory / "reports"
    write_index(reports, "main", linear_index(beta))
    write_index(reports, "strict", linear_index(beta, seed=2))
    write_state_inputs(external, directory / "processed", reports)
    return external, reports


# --- La moratoria: PD por fila, ayuda y el overlay.csv de la Fase 2 ------------------------------------------------

# (segmento, en ayuda) -> (filas, PD media, O/E). Los signos del overlay, como en la Fase 2: + al corriente, − en mora.
MORATORIUM_GROUPS = {
    ("current", False): (4000, 0.01, 0.4),
    ("current", True): (500, 0.02, 1.8),
    ("delinquent", False): (600, 0.30, 0.45),
    ("delinquent", True): (1500, 0.55, 0.15),
}


def write_moratorium(processed_dir: Path, pd_report_dir: Path, seed: int = 3) -> None:
    """`pd_scores`, la tabla de variables y el `overlay.csv` de la Fase 2, coherentes entre sí."""
    rng = np.random.default_rng(seed)
    scores, features, summary = [], [], []
    number = 0
    for (segment, aided), (rows, mean_pd, oe) in MORATORIUM_GROUPS.items():
        pds = np.clip(mean_pd * rng.lognormal(0, 0.4, rows), 1e-4, 0.95)
        defaults = round(oe * pds.sum())
        y = np.zeros(rows, dtype=np.int8)
        y[rng.choice(rows, defaults, replace=False)] = 1
        for i in range(rows):
            day = date(2020, 3 * (i % 4) + 3, 1)
            scores.append(
                (f"L{number:06d}", day, segment, "oot_moratorium", float(pds[i]))
            )
            # Sin ayuda, unas filas la tienen a falso y otras sin informar.
            features.append(
                (
                    f"L{number:06d}",
                    day,
                    int(y[i]),
                    True if aided else (False if i % 2 else None),
                )
            )
            number += 1
        summary.append(
            (
                segment,
                str(aided).lower(),
                rows,
                rows,
                defaults,
                round(float(pds.sum()), 6),
            )
        )
    # Una fila de otro periodo que el overlay no debe ver.
    scores.append(("L999999", date(2023, 3, 1), "current", "oot_normal", 0.5))
    features.append(("L999999", date(2023, 3, 1), 1, True))
    for name, records, schema in (
        (
            "pd_scores",
            scores,
            {
                "loan_id": pl.String,
                "snapshot_date": pl.Date,
                "segment": pl.String,
                "period": pl.String,
                "pd_scorecard": pl.Float64,
            },
        ),
        (
            "features",
            features,
            {
                "loan_id": pl.String,
                "snapshot_date": pl.Date,
                "default_12m": pl.Int8,
                "in_forbearance": pl.Boolean,
            },
        ),
    ):
        path = processed_dir / name / "variant=main" / "data.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pl.DataFrame(records, schema=schema, orient="row").write_parquet(path)
    lines = ["segment,in_forbearance,rows,loans,defaults,expected,default_rate,oe"]
    for segment, aided, rows, loans, defaults, expected in summary:
        lines.append(
            f"{segment},{aided},{rows},{loans},{defaults},{expected},{defaults / rows:.6f},{defaults / expected:.6f}"
        )
    pd_report_dir.mkdir(parents=True, exist_ok=True)
    (pd_report_dir / "overlay.csv").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


# --- Contraste por estado ------------------------------------------------------------------------------------------

STATES = [
    "AK",
    "AL",
    "AR",
    "AZ",
    "CA",
    "CO",
    "CT",
    "DC",
    "DE",
    "FL",
    "GA",
    "HI",
    "IA",
    "ID",
    "IL",
    "IN",
    "KS",
    "KY",
    "LA",
    "MA",
    "MD",
    "ME",
    "MI",
    "MN",
    "MO",
    "MS",
    "MT",
    "NC",
    "ND",
    "NE",
    "NH",
    "NJ",
    "NM",
    "NV",
    "NY",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VA",
    "VT",
    "WA",
    "WI",
    "WV",
    "WY",
]
STATE_BETA = (0.15, 0.1, -1.0)  # nivel del paro, cambio del paro, precio
AGE_LABELS = ("0", "1", "2", "3", "4", "5", "6", "7-9", "10+")
COHORT_LABELS = ("<=2002", "2003-04", "2005-08", "2009-12", "2013-19", "2020+")


def state_unemployment(number: int, year: int, month: int) -> float:
    t = year + (month - 1) / 12
    return round(
        crisis_unemployment(year, month)
        + 0.8 * math.sin(1.1 * t + number)
        + 0.3 * (number % 5),
        4,
    )


def state_hpi(number: int, year: int, quarter: int) -> float:
    t = year + (quarter - 1) / 4
    return round(
        crisis_hpi(year, quarter) + 25 * math.sin(0.9 * t + number), 2
    )  # como en el CSV


def state_variables(number: int, day: date) -> tuple[float, float, float]:
    """Las tres variables de un estado con la ventana `t-1` a `t+3`, calculadas aparte del código."""
    t = day.year * 4 + day.month // 3 - 1

    def unemployment_of(q: int) -> float:
        year, first = q // 4, 3 * (q % 4) + 1
        values = [
            state_unemployment(number, year, m)
            for m in range(first, first + 3)
            if (year, m) != MISSING_MONTH
        ]
        return sum(values) / len(values)

    window = [unemployment_of(t + k) for k in range(-1, 4)]
    growth = math.log(
        state_hpi(number, (t + 3) // 4, (t + 3) % 4 + 1)
        / state_hpi(number, (t - 1) // 4, (t - 1) % 4 + 1)
    )
    return sum(window) / 5, window[-1] - window[0], growth


def state_cells(*, time_effects: bool = True) -> pl.DataFrame:
    """Celdas de `oe_cells_state` con defaults exactos (sin sorteo) a partir de `STATE_BETA`.

    Además del efecto de cada estado, un efecto de cada trimestre que no tiene que ver con la macro (`time_effects`). Lleva
    filas en ayuda y de Puerto Rico con defaults disparatados, que el contraste no debe ver.
    """
    rng = np.random.default_rng(11)
    state_effect = rng.normal(0, 0.2, len(STATES))
    quarter_effect = rng.normal(0, 0.3, len(INDEX_QUARTERS)) * time_effects
    cohort_upper = list(COHORT_UPPER_YEARS)
    records = []
    for segment in SEGMENTS:
        band = -16 if segment == "current" else -4
        for number, state in enumerate(STATES):
            for i, day in enumerate(INDEX_QUARTERS):
                x = state_variables(number, day)
                macro = sum(b * v for b, v in zip(STATE_BETA, x, strict=True))
                for age in (1, 4):
                    vintage = max(day.year - age, 1999)
                    cohort = bisect_left(cohort_upper, vintage)
                    expected_pd = cell_pd(band)
                    logit = (
                        math.log(expected_pd / (1 - expected_pd))
                        + TRUE_AGE[age_group(age)]
                        + TRUE_COHORT[cohort]
                        - 1.0
                        + state_effect[number]
                        + quarter_effect[i]
                        + macro
                    )
                    p = 1 / (1 + math.exp(-logit))
                    base = {
                        "property_state": state,
                        "snapshot_date": day,
                        "segment": segment,
                        "age_year": age,
                        "vintage": vintage,
                        "pd_band": band,
                        "no_hpi": False,
                        "rows": 2000,
                        "expected": 2000 * expected_pd,
                    }
                    records.append(
                        base
                        | {
                            "in_forbearance": None if day.year < 2014 else False,
                            "defaults": 2000 * p,
                        }
                    )
                if number == 0:
                    garbage = base | {"defaults": 1500.0}
                    records.append(garbage | {"in_forbearance": True})
                    records.append(
                        garbage
                        | {
                            "property_state": "PR",
                            "in_forbearance": False,
                            "no_hpi": True,
                        }
                    )
    return pl.DataFrame(records, schema_overrides={"in_forbearance": pl.Boolean})


def write_state_inputs(
    external: Path, processed: Path, reports: Path, *, time_effects: bool = True
) -> None:
    """Paro y HPI de los 51 estados, `oe_cells_state` y los efectos de edad y cosecha de la etapa 1."""
    for number, state in enumerate(STATES):
        write_fred_csv(
            external / "fred" / f"{state}UR.csv",
            [
                (
                    date(y, m, 1).isoformat(),
                    "."
                    if (y, m) == MISSING_MONTH
                    else str(state_unemployment(number, y, m)),
                )
                for y, m in months((2000, 1), LAST_MONTH)
            ],
        )
    write_state_csv(
        external / "hpi" / "hpi_at_state.csv",
        [
            (state, y, q, state_hpi(number, y, q))
            for number, state in enumerate(STATES)
            for y, q in quarters((1999, 1), LAST_QUARTER)
        ],
    )
    path = processed / "oe_cells_state" / "variant=main" / "data.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    state_cells(time_effects=time_effects).write_parquet(path)
    lines = ["specification,segment,effect,level,value,std_error,weight_share"]
    for segment in SEGMENTS:
        for effect, labels, values in (
            ("age", AGE_LABELS, TRUE_AGE),
            ("cohort", COHORT_LABELS, TRUE_COHORT),
        ):
            lines += [
                f"main,{segment},{effect},{label},{v},0.01,0.1"
                for label, v in zip(labels, values, strict=True)
            ]
    reports.mkdir(parents=True, exist_ok=True)
    (reports / "age_cohort_effects_main.csv").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
