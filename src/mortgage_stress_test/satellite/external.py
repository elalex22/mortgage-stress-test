"""Descarga las series de FRED y los CSV de la Fed a data/external/ (docs/SPEC_fase3.md §2 y §8.1).

    uv run python -m mortgage_stress_test.satellite.external [--refresh]

Mismas reglas que `pd.external`, del que reutiliza las piezas: idempotente salvo con `--refresh`, cada fichero con su
`.meta.json`, se escribe en temporal y solo sustituye al anterior si pasa los lectores de `satellite.macro`, y la clave de
FRED no sale nunca del proceso. El HPI de FHFA por estado y zip3 no se repite aquí: lo baja `pd.external`.

Al terminar imprime un resumen de datos **públicos** para contrastarlo con los hechos anotados en la 0003.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from functools import partial
from pathlib import Path
from urllib.parse import urlencode

import polars as pl

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.pd.external import (
    DownloadStatus,
    ExternalError,
    _fetch,
    _fred_csv,
    _publish,
    fred_api_key,
)
from mortgage_stress_test.satellite.config import Phase3Config, load_phase3_config
from mortgage_stress_test.satellite.macro import (
    MacroData,
    MacroDataError,
    MissingSeriesError,
    load_macro,
    macro_paths,
    months_per_quarter,
    observed_range,
    quarter_label,
    quarter_of,
    read_history,
    read_observed,
    read_scenario,
)


def download_all(
    config: Phase3Config, external_dir: Path, *, refresh: bool, env_file: Path
) -> list[DownloadStatus]:
    """Descarga lo que falte (o todo, con `refresh`). Devuelve qué se hizo con cada fichero."""
    paths = macro_paths(config, external_dir)
    fred = config.phase2.external
    observed = {
        path.stem: path
        for path in (paths.unemployment, paths.hpi, *paths.states.values())
    }
    pending = {s for s, path in observed.items() if refresh or not path.exists()}
    # La clave se comprueba ANTES de descargar nada, tampoco los CSV de la Fed: todo o nada al arrancar.
    key = fred_api_key(fred.fred_api_key_env, env_file) if pending else None

    statuses = []
    for series_id, path in observed.items():
        if series_id not in pending:
            statuses.append(DownloadStatus(series_id, path, skipped=True))
            continue
        query = urlencode({"series_id": series_id, "api_key": key, "file_type": "json"})
        label = f"FRED {series_id}"
        payload = _fetch(
            f"{fred.fred_base_url}?{query}", fred.timeout_seconds, label, secret=key
        )
        content = _fred_csv(payload, label).encode("utf-8")
        validate = partial(read_observed, config, name="value")
        meta = {"source": fred.fred_base_url, "series": series_id}
        try:
            _publish(content, path, validate, meta)
        except ExternalError as error:
            raise ExternalError(f"{series_id}: {error}") from None
        statuses.append(DownloadStatus(series_id, path, skipped=False))

    for name, path in paths.fed.items():
        if path.exists() and not refresh:
            statuses.append(DownloadStatus(name, path, skipped=True))
            continue
        url = config.external.fed_scenarios[name]
        content = _fetch(url, fred.timeout_seconds, f"Fed {name}")
        read = read_history if name == "historic" else read_scenario
        try:
            _publish(content, path, partial(read, config), {"source": url})
        except ExternalError as error:
            raise ExternalError(f"Fed {name}: {error}") from None
        statuses.append(DownloadStatus(name, path, skipped=False))
    return statuses


def incomplete_quarters(config: Phase3Config, external_dir: Path) -> list[str]:
    """Trimestres con menos de 3 meses de paro, desde el primero que usa alguna ventana.

    No cambia ninguna regla: la media se sigue calculando con los meses que haya. Los posteriores al último trimestre que
    pide una ventana se marcan, porque no entran en ningún cálculo.
    """
    first, last = observed_range(config)
    paths = macro_paths(config, external_dir)

    def short(path: Path) -> list[tuple[int, int]]:
        counts = months_per_quarter(path)
        return [(q, n) for q, n in counts.items() if q >= first and n < 3]

    def item(quarter: int, months: int, series: int | None = None) -> str:
        detail = [f"{months} {'mes' if months == 1 else 'meses'}"]
        if series is not None:
            detail.append(f"{series} {'serie' if series == 1 else 'series'}")
        if quarter > last:
            detail.append("fuera de las ventanas")
        return f"{quarter_label(quarter)} ({', '.join(detail)})"

    national = [item(q, n) for q, n in short(paths.unemployment)]
    # Las 51 series estatales suelen tener los mismos huecos: se agrupan por trimestre y número de meses.
    states = Counter(pair for path in paths.states.values() for pair in short(path))
    grouped = [item(q, n, series) for (q, n), series in sorted(states.items())]
    return [
        "  Trimestres con menos de 3 meses (se usa la media de los meses disponibles):",
        f"    {config.external.fred_series['unemployment']}: {', '.join(national) or 'ninguno'}",
        f"    paro estatal: {', '.join(grouped) or 'ninguno'}",
    ]


def summary_lines(
    config: Phase3Config, external_dir: Path, macro: MacroData
) -> list[str]:
    """Datos públicos para contrastar a ojo con la 0003: hasta dónde llega cada serie, 2025T4 y el peor trimestre."""
    jump = quarter_of(config.scenarios.jump_off)
    label = quarter_label(jump)

    def last(frame: pl.DataFrame, column: str) -> str:
        return quarter_label(frame.drop_nulls(column)["qidx"].max())

    def at_jump(frame: pl.DataFrame, column: str) -> float:
        return frame.filter(pl.col("qidx") == jump)[column].item()

    paths = macro_paths(config, external_dir)
    series = config.external.fred_series
    states = [
        read_observed(config, path, "unemp")["qidx"].max()
        for path in paths.states.values()
    ]
    unemployment = (
        f"  FRED {series['unemployment']}: hasta {last(macro.observed, 'unemp')}; "
        f"{label}: paro {at_jump(macro.observed, 'unemp'):.2f}"
    )
    history = (
        f"  Fed historia: hasta {last(macro.history, 'hpi')}; {label}: paro "
        f"{at_jump(macro.history, 'unemp'):.1f}, precios Z.1 {at_jump(macro.history, 'hpi'):.1f}"
    )
    lines = [
        unemployment,
        f"  FRED {series['hpi']}: hasta {last(macro.observed, 'hpi')}",
        f"  FRED paro estatal: {len(states)} series; la más corta llega a {quarter_label(min(states))}",
        history,
    ]
    for name, title in (
        ("baseline", "base"),
        ("severely_adverse", "severamente adverso"),
    ):
        path = macro.scenarios[name]
        worst_u = path.row(path["unemp"].arg_max(), named=True)
        worst_h = path.row(path["hpi"].arg_min(), named=True)
        lines.append(
            f"  Fed {title}: {quarter_label(path['qidx'].min())} a {quarter_label(path['qidx'].max())}; "
            f"paro máximo {worst_u['unemp']:.1f} ({quarter_label(worst_u['qidx'])}), "
            f"precios mínimos {worst_h['hpi']:.1f} ({quarter_label(worst_h['qidx'])})"
        )
    return lines + incomplete_quarters(config, external_dir)


# --- Terminal ------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.satellite.external",
        description="Descarga las series de FRED y los escenarios de la Fed a data/external/.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="descarga de nuevo aunque el fichero exista",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase3.yaml"))
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """0 si todo está en disco y cumple la spec; 1 si un fichero que ya estaba no la cumple; 2 si falta algo."""
    args = _parse_args(argv)
    try:
        config = load_phase3_config(args.config)
        statuses = download_all(
            config, args.external_dir, refresh=args.refresh, env_file=args.env_file
        )
        macro = load_macro(config, args.external_dir)
        lines = summary_lines(config, args.external_dir, macro)
    except (ConfigError, ExternalError, MissingSeriesError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except MacroDataError as error:
        print(f"Error: {error}. Vuelve a descargar con --refresh.", file=sys.stderr)
        return 1
    except OSError as error:
        print(
            f"Error: no se pudo escribir en {args.external_dir} ({error.strerror})",
            file=sys.stderr,
        )
        return 2
    downloaded = sum(not status.skipped for status in statuses)
    print(
        f"{len(statuses)} ficheros: {downloaded} descargados, {len(statuses) - downloaded} ya existían"
    )
    print("Resumen de datos públicos (contrástalo con los hechos de la 0003):")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
