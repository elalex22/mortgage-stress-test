"""Series macro, variables y sendas de escenario (docs/SPEC_fase3.md §2.2 y §7.1).

Biblioteca: lee data/external/ y devuelve tablas; no escribe nada. La descarga está en `satellite.external`.

**El tiempo** es `qidx = año × 4 + trimestre − 1`, como en `pd/hpi.py`: restar trimestres es una resta. Un snapshot de
2025-06 es el trimestre 2025T2.

**Los lectores son también la validación de la descarga:** cada uno comprueba el formato y que la serie cubre los
trimestres que alguna ventana va a pedir. Así, una respuesta truncada no sustituye a un fichero bueno, y un fichero viejo
no llega a la regresión con trimestres nulos sin que nadie lo vea.
"""

import csv
import operator
import re
from dataclasses import dataclass
from datetime import date
from functools import reduce
from pathlib import Path
from urllib.parse import urlsplit

import polars as pl

from mortgage_stress_test.pd.external import FRED_DIR, HPI_DIR, HPI_STATE_FILE
from mortgage_stress_test.pd.hpi import HpiFormatError, quarter_index, read_hpi_state
from mortgage_stress_test.satellite.config import Phase3Config

FED_DIR = "fed"
# Sensibilidad de ventana (§4.3). Son constantes del código: §10 no tiene claves para las sensibilidades (§12, P8).
SENSITIVITY_WINDOWS = {"t_t4": (0, 4), "t2_t2": (-2, 2)}
# Columna interna -> columna del CSV de la Fed (cabecera comprobada el 2026-12-29).
FED_COLUMNS = {
    "unemp": "Unemployment rate",
    "hpi": "House Price Index (Level)",
    "gdp_growth": "Real GDP growth",
    "mortgage_rate": "Mortgage rate",
    "bbb": "BBB corporate yield",
    "treasury_10y": "10-year Treasury yield",
}
# Las series de las que salen las variables. `spread` es BBB menos el Tesoro a 10 años.
SERIES = ("unemp", "hpi", "gdp_growth", "mortgage_rate", "spread")


class MacroDataError(HpiFormatError):
    """Una serie no tiene el formato o la cobertura que pide la spec (código 1).

    Hereda de `HpiFormatError` para que la escritura atómica de `pd.external` la reconozca y conserve el fichero anterior.
    """


class MissingSeriesError(FileNotFoundError):
    """Falta un fichero de data/external/ (código 2)."""


@dataclass(frozen=True, slots=True)
class MacroPaths:
    unemployment: Path
    hpi: Path
    states: dict[str, Path]  # estado -> paro estatal
    fed: dict[str, Path]  # historic, baseline, severely_adverse
    state_hpi: Path  # el HPI estatal de FHFA, que descarga `pd.external`


@dataclass(frozen=True, slots=True)
class MacroData:
    observed: pl.DataFrame  # qidx, unemp, hpi (FRED)
    history: pl.DataFrame  # historia de la Fed
    scenarios: dict[str, pl.DataFrame]  # baseline y severely_adverse, desde 2026T1


def quarter_of(day: date) -> int:
    return quarter_index(day.year, (day.month - 1) // 3 + 1)


def quarter_label(qidx: int) -> str:
    return f"{qidx // 4}T{qidx % 4 + 1}"


def macro_paths(config: Phase3Config, external_dir: Path) -> MacroPaths:
    series = config.external.fred_series
    fred = external_dir / FRED_DIR
    suffix = series["state_unemployment_suffix"]
    return MacroPaths(
        unemployment=fred / f"{series['unemployment']}.csv",
        hpi=fred / f"{series['hpi']}.csv",
        states={s: fred / f"{s}{suffix}.csv" for s in config.phase2.features.classified_states},
        fed={
            name: external_dir / FED_DIR / Path(urlsplit(url).path).name
            for name, url in config.external.fed_scenarios.items()
        },
        state_hpi=external_dir / HPI_DIR / HPI_STATE_FILE,
    )  # fmt: skip


# --- Lectores ------------------------------------------------------------------------------------------------------


def _fred_values(path: Path) -> dict[int, list[float]]:
    """Los datos de un CSV `date,value` de FRED agrupados por trimestre. Las filas sin dato no cuentan."""
    values: dict[int, list[float]] = {}
    seen: set[date] = set()
    try:
        with path.open(encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            if next(reader, None) != ["date", "value"]:
                raise MacroDataError(f"{path.name}: la cabecera debe ser date,value")
            for record in reader:
                if not record:
                    continue
                text, value = record
                day = date.fromisoformat(text)
                if day in seen:
                    raise MacroDataError(f"{path.name}: fecha repetida {text}")
                seen.add(day)
                if value.strip() in ("", "."):
                    continue
                number = float(value)
                if not number > 0:  # también rechaza NaN
                    raise MacroDataError(
                        f"{path.name}: valor no positivo {value} en {text}"
                    )
                values.setdefault(quarter_of(day), []).append(number)
    except MacroDataError:
        raise
    except (ValueError, csv.Error) as error:
        raise MacroDataError(f"{path.name}: fila no válida ({error})") from None
    return values


def read_fred(path: Path, name: str) -> pl.DataFrame:
    """CSV `date,value` de FRED, mensual o trimestral → `qidx, {name}`: media de los datos disponibles de cada trimestre.

    Un mes sin dato no cuenta (en 2025T4 falta octubre, §2.2); un trimestre sin ningún dato no aparece.
    """
    values = _fred_values(path)
    quarters = sorted(values)
    return pl.DataFrame(
        {"qidx": quarters, name: [sum(values[q]) / len(values[q]) for q in quarters]},
        schema={"qidx": pl.Int32, name: pl.Float64},
    )


def months_per_quarter(path: Path) -> dict[int, int]:
    """Meses con dato de cada trimestre de una serie **mensual**, del primero al último que tienen alguno.

    Solo informa: la media se calcula con los que haya (§2.2). Sirve para ver en el resumen de la descarga un trimestre a
    medias, que la comprobación de cobertura no distingue de uno completo.
    """
    values = _fred_values(path)
    if not values:
        return {}
    return {q: len(values.get(q, ())) for q in range(min(values), max(values) + 1)}


def read_fed(path: Path) -> pl.DataFrame:
    """CSV de la Fed (historia o escenario) → `qidx` y las series de `SERIES`, con nulo donde el CSV deja el hueco."""
    rows = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or []
            if missing := [
                c for c in ("Date", *FED_COLUMNS.values()) if c not in header
            ]:
                raise MacroDataError(
                    f"{path.name}: faltan las columnas {missing}; la Fed ha cambiado el formato"
                )
            for line, record in enumerate(reader, start=2):
                if None in record or None in record.values():
                    raise MacroDataError(
                        f"{path.name}, fila {line}: número de campos distinto"
                    )
                match = re.fullmatch(r"(\d{4}) Q([1-4])", record["Date"])
                if not match:
                    raise MacroDataError(
                        f"{path.name}, fila {line}: fecha no válida {record['Date']!r}"
                    )
                cells = {
                    key: float(record[column]) if record[column].strip() else None
                    for key, column in FED_COLUMNS.items()
                }
                rows.append(
                    {"qidx": quarter_index(int(match[1]), int(match[2])), **cells}
                )
    except MacroDataError:
        raise
    except (ValueError, csv.Error) as error:
        raise MacroDataError(f"{path.name}: fichero no válido ({error})") from None
    if not rows:
        raise MacroDataError(f"{path.name}: no tiene ninguna fila")
    frame = pl.DataFrame(
        rows,
        schema={"qidx": pl.Int32, **dict.fromkeys(FED_COLUMNS, pl.Float64)},
        orient="row",
    )
    if any(step != 1 for step in frame["qidx"].diff().drop_nulls()):
        raise MacroDataError(f"{path.name}: los trimestres no van seguidos")
    return frame.select(
        "qidx",
        "unemp",
        "hpi",
        "gdp_growth",
        "mortgage_rate",
        spread=pl.col("bbb") - pl.col("treasury_10y"),
    )


# --- Cobertura -----------------------------------------------------------------------------------------------------


def observed_range(config: Phase3Config) -> tuple[int, int]:
    """Del primer al último trimestre observado que pide alguna ventana, la principal o las de sensibilidad.

    Con los valores de hoy: 2001T3 (dos antes de 2002T1) a 2026T2 (cuatro después de 2025T2).
    """
    windows = (config.satellite.window, *SENSITIVITY_WINDOWS.values())
    first = quarter_of(config.representative_from) + min(w[0] for w in windows)
    last = quarter_of(config.validation.blocks[-1].end) + max(w[1] for w in windows)
    return first, last


def _require_quarters(
    frame: pl.DataFrame, columns: tuple[str, ...], first: int, last: int, name: str
) -> None:
    present = set(frame.drop_nulls(list(columns))["qidx"])
    if missing := [q for q in range(first, last + 1) if q not in present]:
        shown = ", ".join(quarter_label(q) for q in missing[:4])
        more = f" y {len(missing) - 4} más" if len(missing) > 4 else ""
        raise MacroDataError(f"{name}: faltan datos de {shown}{more}")


def read_observed(config: Phase3Config, path: Path, name: str) -> pl.DataFrame:
    """Una serie de FRED (paro o HPI) con todos los trimestres que hacen falta."""
    frame = read_fred(path, name)
    _require_quarters(frame, (name,), *observed_range(config), path.name)
    return frame


def read_history(config: Phase3Config, path: Path) -> pl.DataFrame:
    frame = read_fed(path)
    first, _ = observed_range(config)
    jump = quarter_of(config.scenarios.jump_off)
    _require_quarters(frame, SERIES, first, jump, path.name)
    return frame


def read_scenario(config: Phase3Config, path: Path) -> pl.DataFrame:
    frame = read_fed(path)
    jump = quarter_of(config.scenarios.jump_off)
    last = quarter_of(config.scenarios.last_quarter)
    _require_quarters(frame, SERIES, jump + 1, last, path.name)
    return frame


def _require_files(paths: tuple[Path, ...]) -> None:
    if missing := [p for p in paths if not p.exists()]:
        names = ", ".join(p.name for p in missing[:5])
        raise MissingSeriesError(
            f"Faltan series macro ({names}) en {missing[0].parent}: ejecuta "
            "uv run python -m mortgage_stress_test.satellite.external"
        )


def load_macro(config: Phase3Config, external_dir: Path) -> MacroData:
    """Las series nacionales, ya validadas."""
    paths = macro_paths(config, external_dir)
    _require_files((paths.unemployment, paths.hpi, *paths.fed.values()))
    observed = read_observed(config, paths.unemployment, "unemp").join(
        read_observed(config, paths.hpi, "hpi"), on="qidx", how="full", coalesce=True
    )
    return MacroData(
        observed=observed.sort("qidx"),
        history=read_history(config, paths.fed["historic"]),
        scenarios={
            name: read_scenario(config, paths.fed[name])
            for name in ("baseline", "severely_adverse")
        },
    )


def load_state_series(config: Phase3Config, external_dir: Path) -> pl.DataFrame:
    """`geo, qidx, unemp, hpi` por estado: paro de FRED y el HPI estatal de FHFA que ya bajó `pd.external`."""
    paths = macro_paths(config, external_dir)
    _require_files((*paths.states.values(), paths.state_hpi))
    unemployment = pl.concat(
        read_observed(config, path, "unemp").with_columns(geo=pl.lit(state))
        for state, path in sorted(paths.states.items())
    )
    prices = read_hpi_state(paths.state_hpi).filter(
        pl.col("geo").is_in(list(paths.states))
    )
    first, last = observed_range(config)
    for state in sorted(paths.states):
        own = prices.filter(pl.col("geo") == state)
        _require_quarters(
            own, ("hpi",), first, last, f"{paths.state_hpi.name}, {state}"
        )
    return (
        unemployment.join(prices, on=["geo", "qidx"], how="full", coalesce=True)
        .select("geo", "qidx", "unemp", "hpi")
        .sort("geo", "qidx")
    )  # fmt: skip


# --- Variables -----------------------------------------------------------------------------------------------------


def macro_variables(series: pl.DataFrame, window: tuple[int, int]) -> pl.DataFrame:
    """Variables del trimestre `t` con la ventana `t+window[0]` … `t+window[1]` (§2.2, decisión 79).

    Calcula las que permiten las columnas de entrada (`SERIES`), y por geografía si hay columna `geo`: la misma función
    sirve para el nacional, las alternativas, los estados y las sendas. Si falta **cualquier** trimestre de la ventana,
    la variable es nula, también en los cambios, que solo usan los extremos: la ventana no se recorta.
    """
    start, end = window
    by = ["geo"] if "geo" in series.columns else []
    columns = [c for c in SERIES if c in series.columns]
    # Rejilla sin huecos: un trimestre que falta tiene que verse como un nulo, no desplazar a los siguientes.
    bounds = [pl.col("qidx").min().alias("lo"), pl.col("qidx").max().alias("hi")]
    grid = series.group_by(by).agg(bounds) if by else series.select(bounds)
    wide = grid.select(
        *by, qidx=pl.int_ranges("lo", pl.col("hi") + 1, dtype=pl.Int32)
    ).explode("qidx")
    for offset in range(start, end + 1):
        shifted = series.select(
            *by,
            (pl.col("qidx") - offset).cast(pl.Int32).alias("qidx"),
            *(pl.col(c).alias(f"{c}@{offset}") for c in columns),
        )
        wide = wide.join(shifted, on=[*by, "qidx"], how="left")

    def inside(column: str) -> list[pl.Expr]:
        return [pl.col(f"{column}@{k}") for k in range(start, end + 1)]

    def mean(column: str) -> pl.Expr:
        # Sumar una a una propaga el nulo; `sum_horizontal` lo ignoraría y promediaría una ventana recortada.
        return reduce(operator.add, inside(column)) / (end - start + 1)

    def between_ends(column: str, change: pl.Expr) -> pl.Expr:
        complete = pl.all_horizontal(e.is_not_null() for e in inside(column))
        return pl.when(complete).then(change)

    def difference(column: str) -> pl.Expr:
        first, last = pl.col(f"{column}@{start}"), pl.col(f"{column}@{end}")
        return between_ends(column, last - first)

    out: dict[str, pl.Expr] = {}
    if "unemp" in columns:
        out["unemp_level"] = mean("unemp")
        out["unemp_change"] = difference("unemp")
    if "hpi" in columns:
        ratio = pl.col(f"hpi@{end}") / pl.col(f"hpi@{start}")
        out["hpi_growth"] = between_ends("hpi", ratio.log())
    if "gdp_growth" in columns:
        out["gdp_growth"] = mean("gdp_growth")
    if "mortgage_rate" in columns:
        out["mortgage_rate_change"] = difference("mortgage_rate")
    if "spread" in columns:
        out["bbb_spread"] = mean("spread")
    return wide.select(*by, "qidx", **out).sort(*by, "qidx")


# --- Escenarios ----------------------------------------------------------------------------------------------------


def _at(frame: pl.DataFrame, qidx: int, column: str) -> float:
    return frame.filter(pl.col("qidx") == qidx)[column].item()


def price_ratios(config: Phase3Config, macro: MacroData, scenario: str) -> pl.DataFrame:
    """`qidx, ratio`: precios de cada trimestre de la senda respecto a 2025T4 (§7.1). En 2025T4, 1.

    El nivel de la Fed (Z.1) no es el de FHFA: solo se usa su variación. La Fase 4 aplica el mismo cociente a los índices
    por zip3 y estado. En la repetición de 2007-2011 el cociente es el del FHFA nacional desde 2006T4.
    """
    jump = quarter_of(config.scenarios.jump_off)
    horizon = quarter_of(config.scenarios.last_quarter) - jump
    if scenario == "replay":
        start = quarter_of(config.scenarios.replay_from)
        base = _at(macro.observed, start, "hpi")
        ratios = [
            _at(macro.observed, start + h, "hpi") / base for h in range(horizon + 1)
        ]
    else:
        base = _at(macro.history, jump, "hpi")
        path = macro.scenarios[scenario]
        ratios = [1.0] + [
            _at(path, jump + h, "hpi") / base for h in range(1, horizon + 1)
        ]
    return pl.DataFrame(
        {"qidx": [jump + h for h in range(horizon + 1)], "ratio": ratios},
        schema={"qidx": pl.Int32, "ratio": pl.Float64},
    )  # fmt: skip


def scenario_series(
    config: Phase3Config, macro: MacroData, scenario: str
) -> pl.DataFrame:
    """Senda trimestral de un escenario: observado hasta 2025T4 y proyectado después, hasta `last_quarter`.

    Columnas `qidx` y `SERIES`; las variables salen de pasarla por `macro_variables`. Lo que FRED ya publicó de 2026 **no**
    entra en la senda: el escenario empieza en 2026T1. (La estimación sí lo usa: es macro realizada.)
    """
    jump = quarter_of(config.scenarios.jump_off)
    horizon = quarter_of(config.scenarios.last_quarter) - jump
    observed = (
        macro.observed.join(
            macro.history.select("qidx", "gdp_growth", "mortgage_rate", "spread"),
            on="qidx",
            how="full",
            coalesce=True,
        )
        .filter(pl.col("qidx") <= jump)
        .select("qidx", *SERIES)
        .sort("qidx")
    )
    price = _at(macro.observed, jump, "hpi")
    ratios = price_ratios(config, macro, scenario)["ratio"].to_list()
    rows = []
    for h in range(1, horizon + 1):
        if scenario == "replay":
            # Regla aditiva (§7.1 y §12, P6): el cambio desde 2006T4 sobre el nivel de 2025T4. El PIB ya es una tasa.
            start = quarter_of(config.scenarios.replay_from)
            values = {
                column: _at(frame, jump, column)
                + _at(frame, start + h, column)
                - _at(frame, start, column)
                for column, frame in (
                    ("unemp", macro.observed),
                    ("mortgage_rate", macro.history),
                    ("spread", macro.history),
                )
            }
            values["gdp_growth"] = _at(macro.history, start + h, "gdp_growth")
        else:
            path = macro.scenarios[scenario]
            values = {
                column: _at(path, jump + h, column)
                for column in ("unemp", "gdp_growth", "mortgage_rate", "spread")
            }
        rows.append({"qidx": jump + h, "hpi": price * ratios[h], **values})
    projected = pl.DataFrame(rows, schema=observed.schema, orient="row")
    return pl.concat([observed, projected.select(observed.columns)])
