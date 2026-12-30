"""El índice del ciclo bajo cada escenario y el overlay de las ayudas (docs/SPEC_fase3.md §7).

    uv run python -m mortgage_stress_test.satellite.scenarios

No estima nada: toma los coeficientes y el veredicto de `satellite.fit` y les pone la macro de cada escenario.

- **Escenarios:** base y severamente adverso de la Fed 2026, y la repetición de 2007-2011. El «adverso con ayudas» tiene el
  mismo índice que el adverso y solo cambia qué filas llevan el overlay (`overlay.pd_with_aid`).
- **Anclaje (§7.3):** el residuo medio de los últimos snapshots, `r0`, se suma y se desvanece a la mitad cada 2 trimestres.
  Se publican también las versiones sin anclaje y con anclaje constante.
- **Repliegue (§6.3):** un segmento rechazado usa la senda del índice observada en 2007-2011, sin modelo macro. Desde
  P21 (§13, **posterior a los resultados**) se ancla al nivel de hoy como el resto; la prerregistrada se publica al lado.

`scenario_index.csv` es lo que hereda la Fase 4: las filas con `used = true` son las que aplica.

Antes de publicar comprueba que los resultados de `satellite.fit` corresponden al índice y a las series actuales.
"""

import argparse
import csv
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from functools import partial
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.eda import SERIES, _pyplot, _save
from mortgage_stress_test.data.quality_report import write_table
from mortgage_stress_test.data.target import VARIANTS
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.pd.train import write_files
from mortgage_stress_test.satellite.config import Phase3Config, load_phase3_config
from mortgage_stress_test.satellite.criteria import PRICE
from mortgage_stress_test.satellite.fit import (
    MissingIndexError,
    Specification,
    build_design,
    read_index,
    segment_data,
    specifications,
)
from mortgage_stress_test.satellite.index import IndexDataError, _table
from mortgage_stress_test.satellite.macro import (
    MacroData,
    MacroDataError,
    MissingSeriesError,
    load_macro,
    macro_variables,
    quarter_of,
    scenario_series,
)
from mortgage_stress_test.satellite.overlay import (
    MissingInputError,
    OverlayError,
    overlay_rows,
    read_moratorium,
    read_phase2,
)

SCENARIOS = ("baseline", "severely_adverse", "replay")
ANCHORS = ("decay", "none", "constant")  # "decay" es el principal
CONSTANT_TERMS = ("const", "lagged_z")
PATH_HEADER = (
    "specification",
    "segment",
    "scenario",
    "h",
    "snapshot_date",
    "anchor",
    "used",
    "z",
)
OVERLAY_HEADER = (
    "segment",
    "delta_aided",
    "delta_other",
    "overlay",
    "share",
    "from_h",
    "to_h",
)
FIT_FILES = ("coefficients.csv", "residuals.csv", "anchor.csv", "verdict.csv")
FITTED_TOLERANCE = 1e-4  # los CSV van a 6 decimales


class MissingFitError(FileNotFoundError):
    """Faltan las salidas de `satellite.fit` (código 2)."""


class StaleFitError(ValueError):
    """Las salidas de `satellite.fit` no corresponden al índice o a las series actuales (código 1)."""


# --- Las sendas -----------------------------------------------------------------------------------------------------


def quarter_start(qidx: int) -> date:
    """El snapshot de un trimestre: 2025T4 → 2025-12-01."""
    return date(qidx // 4, 3 * (qidx % 4) + 3, 1)


def anchor_term(r0: float, h: int, kind: str, half_life: int) -> float:
    """Lo que el anclaje suma al índice en el trimestre `h` (§7.3)."""
    if kind == "none":
        return 0.0
    return r0 * 0.5 ** (h / half_life) if kind == "decay" else r0


def dynamic_path(
    beta: Mapping[str, float],
    variables: Sequence[str],
    x: Mapping[int, np.ndarray],
    z_last: float,
    last: int,
    end: int,
) -> dict[int, float]:
    """La dinámica y las diferencias, trimestre a trimestre desde el último índice observado (`last`), sin anclar (P7).

    `x[last]` es el valor **publicado** y los siguientes, los del escenario: las diferencias van de lo que pasó de verdad a
    lo que supone la senda.
    """
    slopes = np.array([beta[v] for v in variables])
    lagged = "lagged_z" in beta
    z, path = z_last, {}
    for q in range(last + 1, end + 1):
        if lagged:
            z = beta["const"] + beta["lagged_z"] * z + float(slopes @ x[q])
        else:
            z = z + float(slopes @ (x[q] - x[q - 1]))
        path[q] = z
    return path


def fallback_paths(
    config: Phase3Config, index: Mapping[int, float], sample: set[int]
) -> dict[str, dict[str, list[float]]]:
    """El repliegue (§6.3), por versión de anclaje y escenario.

    - `none`, la **prerregistrada** (decisión 92): el adverso y la repetición son la senda observada desde 2006T4.
    - `decay`, la que aplica la Fase 4 (P21, §13, **posterior a los resultados**): a esa senda se le suma el salto entre el
      nivel reciente y 2006T4, que se desvanece como en §7.3. Los tres escenarios arrancan así en el mismo punto.

    El base va en las dos de la media reciente a la media de la muestra, con la misma vida media.
    """
    jump = quarter_of(config.scenarios.jump_off)
    horizon = (
        quarter_of(config.scenarios.last_quarter) - jump - config.satellite.window[1]
    )
    start = quarter_of(config.scenarios.replay_from)
    crisis = [index[start + h] for h in range(horizon + 1)]
    period = config.scenarios.anchor_observed
    recent = np.mean([index[q] for q in range(quarter_of(period.start), quarter_of(period.end) + 1)])  # fmt: skip
    mean = np.mean([index[q] for q in sorted(sample)])
    half_life = config.scenarios.half_life_quarters
    base = [float(mean + anchor_term(recent - mean, h, "decay", half_life)) for h in range(horizon + 1)]  # fmt: skip
    anchored = [float(z + anchor_term(recent - crisis[0], h, "decay", half_life)) for h, z in enumerate(crisis)]  # fmt: skip
    return {
        anchor: {"baseline": base, "severely_adverse": list(path), "replay": list(path)}
        for anchor, path in (("none", crisis), ("decay", anchored))
    }


# --- Entradas -------------------------------------------------------------------------------------------------------


def read_fit(report_dir: Path) -> dict[str, list[dict]]:
    """Las cuatro salidas de `satellite.fit` que hacen falta, como filas de texto."""
    if missing := [n for n in FIT_FILES if not (report_dir / n).is_file()]:
        raise MissingFitError(
            f"Faltan {', '.join(missing)} en {report_dir}: ejecuta antes "
            "uv run python -m mortgage_stress_test.satellite.fit"
        )
    found = {}
    for name in FIT_FILES:
        with (report_dir / name).open(encoding="utf-8", newline="") as f:
            found[name] = list(csv.DictReader(f))
    return found


def _specification(config: Phase3Config, name: str, variables: tuple[str, ...]) -> Specification:  # fmt: skip
    """La definición de una especificación por su nombre; las variables, las que tiene en `coefficients.csv`."""
    known = {s.name: s for s in specifications(config)}
    main = known["main"]
    known["no_price"] = replace(main, name="no_price", variables=tuple(v for v in main.variables if v != PRICE))  # fmt: skip
    known["strict"] = replace(
        main, name="strict", variant="strict", variables=variables
    )
    if name not in known or set(variables) != set(known[name].variables):
        raise StaleFitError(f"coefficients.csv: la especificación {name!r} no es la de esta configuración: vuelve a ejecutar satellite.fit")  # fmt: skip
    return known[name]


def _check_current(design, beta: Mapping[str, float], residuals: list[dict], label: str) -> None:  # fmt: skip
    """El índice y los ajustados que dejó `satellite.fit` tienen que salir de las entradas actuales."""
    fitted = design.base + design.X @ np.array([beta[t] for t in design.terms])
    now = {day.isoformat(): (z, f) for day, z, f in zip(design.days, design.z, fitted, strict=True)}  # fmt: skip
    then = {r["snapshot_date"]: (float(r["z"]), float(r["fitted"])) for r in residuals}
    if set(now) != set(then) or any(
        abs(now[d][0] - then[d][0]) > 1e-6 or abs(now[d][1] - then[d][1]) > FITTED_TOLERANCE
        for d in now
    ):  # fmt: skip
        raise StaleFitError(
            f"{label}: el índice o las series macro han cambiado desde la última estimación: vuelve a ejecutar "
            "uv run python -m mortgage_stress_test.satellite.fit"
        )


# --- Cálculo --------------------------------------------------------------------------------------------------------


def scenario_paths(
    config: Phase3Config,
    macro: MacroData,
    indexes: Mapping[str, pl.DataFrame],
    outputs: Mapping[str, list[dict]],
) -> list[dict]:
    """El índice de cada especificación, segmento, escenario, trimestre y versión de anclaje."""
    coefficients: dict[tuple[str, str], dict[str, float]] = {}
    for row in outputs["coefficients.csv"]:
        coefficients.setdefault((row["specification"], row["segment"]), {})[row["term"]] = float(row["coefficient"])  # fmt: skip
    anchors = {(r["specification"], r["segment"]): float(r["r0"]) for r in outputs["anchor.csv"]}  # fmt: skip
    verdicts = {r["segment"]: r["specification"] for r in outputs["verdict.csv"]}
    if set(verdicts) != set(SEGMENTS):
        raise StaleFitError(
            "verdict.csv no tiene los dos segmentos: vuelve a ejecutar satellite.fit"
        )

    jump = quarter_of(config.scenarios.jump_off)
    last_quarter = quarter_of(config.scenarios.last_quarter)
    observed_until = quarter_of(config.validation.blocks[-1].end)
    half_life = config.scenarios.half_life_quarters
    cache: dict[tuple[str, tuple[int, int]], dict] = {}

    def variables_of(scenario: str, window: tuple[int, int]) -> dict[int, dict]:
        if (scenario, window) not in cache:
            series = macro.observed if scenario == "observed" else scenario_series(config, macro, scenario)  # fmt: skip
            frame = macro_variables(series, window)
            cache[scenario, window] = {
                r["qidx"]: r for r in frame.iter_rows(named=True)
            }
        return cache[scenario, window]

    def rows(specification, segment, scenario, anchor, used, path: Mapping[int, float]):
        return [
            {"specification": specification, "segment": segment, "scenario": scenario, "h": q - jump,
             "snapshot_date": quarter_start(q), "anchor": anchor, "used": used, "z": float(z)}
            for q, z in sorted(path.items())
            if q >= jump
        ]  # fmt: skip

    names = [s.name for s in specifications(config)] + ["no_price", "strict"]
    order = sorted(coefficients, key=lambda k: (SEGMENTS.index(k[1]), names.index(k[0]) if k[0] in names else len(names)))  # fmt: skip
    found: list[dict] = []
    for name, segment in order:
        beta = coefficients[name, segment]
        used_variables = tuple(t for t in beta if t not in CONSTANT_TERMS)
        specification = _specification(config, name, used_variables)
        data = segment_data(
            indexes[specification.variant], macro, specification, segment
        )
        residuals = [r for r in outputs["residuals.csv"] if (r["specification"], r["segment"]) == (name, segment)]  # fmt: skip
        _check_current(
            build_design(data, specification), beta, residuals, f"{name}, {segment}"
        )

        window = specification.window
        end = last_quarter - window[1]  # P11: solo trimestres con la ventana completa
        slopes = np.array([beta[v] for v in used_variables])
        for scenario in SCENARIOS:
            values = variables_of(scenario, window)
            first = observed_until + 1 if specification.dynamics else jump
            x = {q: np.array([values[q][v] for v in used_variables], dtype=float) for q in range(first, end + 1)}  # fmt: skip
            if any(np.isnan(v).any() for v in x.values()):
                raise MacroDataError(
                    f"escenario {scenario}: faltan datos de la senda para {name}"
                )
            if specification.dynamics:
                published = variables_of("observed", window)[observed_until]
                x[observed_until] = np.array(
                    [published[v] for v in used_variables], dtype=float
                )
                z_last = data.filter(pl.col("qidx") == observed_until)["z"].item()
                path = dynamic_path(
                    beta, used_variables, x, z_last, observed_until, end
                )
                found += rows(name, segment, scenario, "none", False, path)
                continue
            r0 = anchors.get((name, segment))
            if r0 is None:
                raise StaleFitError(f"anchor.csv no tiene {name}, {segment}: vuelve a ejecutar satellite.fit")  # fmt: skip
            level = {q: beta["const"] + float(slopes @ x[q]) for q in x}
            for anchor in ANCHORS:
                path = {q: z + anchor_term(r0, q - jump, anchor, half_life) for q, z in level.items()}  # fmt: skip
                used = anchor == "decay" and name == verdicts[segment]
                found += rows(name, segment, scenario, anchor, used, path)

    for segment in SEGMENTS:
        if verdicts[segment] != "fallback":
            continue
        # `strict` sigue lo que decida `main`, también aquí, con su propio índice (§12, P10).
        for variant, label in (("main", "fallback"), ("strict", "strict")):
            own = indexes[variant].filter(pl.col("specification") == "main", pl.col("segment") == segment)  # fmt: skip
            series = {
                quarter_of(d): z
                for d, z in own.select("snapshot_date", "z").iter_rows()
            }
            sample = {
                quarter_of(d) for d in own.filter(~pl.col("excluded"))["snapshot_date"]
            }
            for anchor, paths in fallback_paths(config, series, sample).items():
                used = variant == "main" and anchor == "decay"  # P21
                for scenario, path in paths.items():
                    by_quarter = {jump + h: z for h, z in enumerate(path)}
                    found += rows(label, segment, scenario, anchor, used, by_quarter)
    return found


# --- Salidas --------------------------------------------------------------------------------------------------------


def scenario_figure(index: pl.DataFrame, paths: list[dict], path: Path) -> None:
    """Índice observado y, desde 2025T4, lo que aplica cada escenario (`used`)."""
    plt = _pyplot()
    fig, axes = plt.subplots(len(SEGMENTS), 1, figsize=(8, 6.5), sharex=True)
    labels = {"baseline": "Base", "severely_adverse": "Severamente adverso", "replay": "Repetición 2007-2011"}  # fmt: skip
    for ax, segment in zip(axes, SEGMENTS, strict=True):
        own = index.filter(pl.col("specification") == "main", pl.col("segment") == segment).sort("snapshot_date")  # fmt: skip
        ax.plot(own["snapshot_date"].to_list(), own["z"].to_list(), color="#444444", linewidth=1.2, label="Observado")  # fmt: skip
        for color, scenario in zip(SERIES, SCENARIOS, strict=False):
            rows = [r for r in paths if r["used"] and r["segment"] == segment and r["scenario"] == scenario]  # fmt: skip
            ax.plot([r["snapshot_date"] for r in rows], [r["z"] for r in rows], color=color,
                    linestyle="--" if scenario == "replay" else "-", label=labels[scenario])  # fmt: skip
        registered = [r for r in paths if (r["specification"], r["segment"], r["scenario"], r["anchor"]) == ("fallback", segment, "severely_adverse", "none")]  # fmt: skip
        if registered:  # P21: la que se fijó antes de estimar, a la vista
            ax.plot([r["snapshot_date"] for r in registered], [r["z"] for r in registered], color=SERIES[1],
                    linestyle=":", label="Adverso prerregistrado")  # fmt: skip
        ax.axhline(0, linewidth=0.8, color="#888888")
        ax.set_title(segment)
        ax.set_ylabel("Índice (logit)")
    axes[0].legend(ncols=2)
    fig.suptitle("Índice del ciclo observado y por escenario")
    fig.tight_layout()
    _save(fig, path)
    plt.close(fig)


def publish(
    index: pl.DataFrame, paths: list[dict], overlay: list[dict], report_dir: Path
) -> tuple[Path, ...]:
    """Escribe todas las salidas o ninguna."""
    tables = {"overlay.csv": (overlay, OVERLAY_HEADER), "scenario_index.csv": (paths, PATH_HEADER)}  # fmt: skip
    files = {
        report_dir / name: partial(write_table, _table(pl.DataFrame(rows, infer_schema_length=None), header))
        for name, (rows, header) in tables.items()
    }  # fmt: skip
    files[report_dir / "scenario_index.png"] = partial(scenario_figure, index, paths)
    write_files(files)
    return tuple(files)


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.satellite.scenarios",
        description="Índice del ciclo por escenario y overlay de las ayudas (SPEC_fase3 §7).",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase3.yaml"))
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/satellite"))
    parser.add_argument("--pd-report-dir", type=Path, default=Path("reports/pd_model"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """0 publica; 1 las entradas no cuadran; 2 falta una entrada. Con 1 y 2 no escribe nada."""
    args = _parse_args(argv)
    try:
        config = load_phase3_config(args.config)
        outputs = read_fit(args.report_dir)
        indexes = {v: read_index(args.report_dir, v, config) for v in VARIANTS}
        macro = load_macro(config, args.external_dir)
        paths = scenario_paths(config, macro, indexes, outputs)
        phase2 = read_phase2(args.pd_report_dir)
        overlay = overlay_rows(
            read_moratorium(args.processed_dir, config), phase2, config
        )
        files = publish(indexes["main"], paths, overlay, args.report_dir)
    except (ConfigError, MissingIndexError, MissingSeriesError, MissingFitError, MissingInputError) as error:  # fmt: skip
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except (IndexDataError, MacroDataError, StaleFitError, OverlayError) as error:
        print(f"Error en los datos: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(f"Error: DuckDB no pudo leer las PD o la tabla de variables ({type(error).__name__})", file=sys.stderr)  # fmt: skip
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo leer o escribir ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    print("Escenarios del satélite:")
    for row in overlay:
        print(f"  overlay {row['segment']:<11}{row['overlay']:+.3f} en logit")
    for file in files:
        print(f"  {file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
