"""Entrenamiento del retador LightGBM (docs/SPEC_fase2.md §5.2 y §8; decisiones 68-72).

    uv run python -m mortgage_stress_test.pd.train_challenger [--mode {dev,full}] [--config configs/phase2.yaml]

Va aparte de `pd.train` para no reajustar las scorecards: las lee, con la misma comprobación que `pd.validate`, porque
LGBM-A usa sus variables. **Solo lee las filas `train` y `calibration` del desarrollo**, en los dos modos. El test in-time y
el OOT los abre `pd.validate`, que compara los modelos.

Por cada variante y segmento: rejilla en los folds de selección, ajuste con todo el train, calibración isotónica y SHAP.
Escribe en `models/` los árboles y las isotónicas (fuera del repositorio) y en `reports/pd_model/`:

- `challenger_models.json`: variables, hiperparámetros, versiones y el SHA-256 de los ficheros de `models/`.
- `challenger_grid.csv`: el Gini de cada combinación en cada fold.
- `challenger_shap.csv`, `challenger_interactions.csv` y `challenger_shap.png`: importancia y pares principales.
- `challenger_summary.md`: lo mismo, para leer.

Ninguna salida tiene recuentos ni valores de un préstamo. En la terminal, cada ajuste de la rejilla dice por dónde va.

Códigos de salida: 0 si publica, 1 si un ajuste falla o los SHAP no cuadran y 2 si falta una entrada o la scorecard no es
la definitiva. Con 1 y 2 no escribe nada.
"""

import argparse
import json
import math
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from importlib.metadata import version
from pathlib import Path

import duckdb

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.eda import SERIES, _note, _pyplot, _save
from mortgage_stress_test.data.quality_report import Table, markdown_table, write_table
from mortgage_stress_test.pd.challenger import (
    MODELS_FILE,
    VARIANTS,
    Challenger,
    ChallengerError,
    GridRow,
    check_columns,
    choose,
    edge_text,
    fit_challenger,
    label,
    model_files,
    published_dict,
    segments_of,
    variables_for,
)
from mortgage_stress_test.pd.config import (
    SAMPLING_MODES,
    SEGMENTS,
    Phase2Config,
    load_phase2_config,
)
from mortgage_stress_test.pd.explain import explain
from mortgage_stress_test.pd.sampling import load_rows
from mortgage_stress_test.pd.train import (
    TRAINING_VARIANT,
    InputError,
    output_dir,
    text_writer,
    write_files,
)
from mortgage_stress_test.pd.validate import feature_source, load_models

SUMMARY_NAME = "challenger_summary.md"
DECIMALS = 6
SHOWN = 10  # variables por panel en la figura y en el resumen
LIBRARIES = ("lightgbm", "shap", "scikit-learn")


@dataclass(frozen=True, slots=True)
class ChallengerReport:
    models: list[Challenger]
    grids: dict[tuple[str, str], list[GridRow]]
    config: Phase2Config
    output_dir: Path

    def summary(self) -> str:
        """Resumen para la terminal, con caracteres de cp1252."""
        lines = [
            f"Retador LightGBM (modo {self.config.sampling.mode}) en {self.output_dir}"
        ]
        for m in self.models:
            h = m.hyper
            edge = "; en un limite de capacidad" if m.at_capacity else ""
            lines.append(
                f"  {label(m.variant)}, {m.segment}: Gini medio de CV {100 * m.cv_gini:.1f} % con {h.num_leaves} hojas, "
                f"{h.min_data_in_leaf} filas por hoja y {h.trees} arboles{edge}"
            )
        lines.append("La comparacion con la scorecard la hace pd.validate.")
        return "\n".join(lines)


# --- Entrenamiento --------------------------------------------------------------------------------------------------


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


def train_challenger(
    config: Phase2Config,
    processed_dir: Path,
    report_dir: Path,
    models_dir: Path,
    progress: Callable[[str], None] = lambda message: None,
) -> ChallengerReport:
    """Ajusta y publica las variantes. Las entradas se comprueban antes de leer una sola fila."""
    out, models_out = output_dir(config, report_dir), output_dir(config, models_dir)
    cards, _ = load_models(config, out, models_out)
    jobs = [(v, s) for s in SEGMENTS for v in VARIANTS if s in segments_of(v)]
    names = {(v, s): variables_for(v, s, cards, config) for v, s in jobs}
    grid = config.challenger.grid
    folds = len(config.periods.cv_selection_years)
    fits = {
        (v, s): len(grid[s].num_leaves) * len(grid[s].min_data_in_leaf) * folds
        for v, s in jobs
    }
    # Los de la rejilla y el final de cada modelo.
    total, done, start = sum(fits.values()) + len(jobs), 0, time.monotonic()

    def tell(message: str) -> None:
        progress(f"[{_clock(time.monotonic() - start)}] {message}")

    def before_fit(message: str) -> None:
        nonlocal done
        done += 1
        tell(f"ajuste {done}/{total}: {message}")

    models, grids = [], {}
    with duckdb.connect() as connection:
        columns = {
            s: list(dict.fromkeys(n for (_, t), own in names.items() if t == s for n in own))
            for s in SEGMENTS
        }  # fmt: skip
        source = feature_source(connection, processed_dir, TRAINING_VARIANT, columns)
        for segment in SEGMENTS:
            tell(f"{segment}: lectura de las filas de train y de calibracion")
            train, calibration = (
                load_rows(connection, config, source, columns[segment], segment=segment, split=split)
                for split in ("train", "calibration")
            )  # fmt: skip
            for frame in (train, calibration):
                check_columns(frame, columns[segment], config)
            for variant in (v for v, s in jobs if s == segment):
                model, rows = fit_challenger(
                    variant,
                    segment,
                    names[variant, segment],
                    train,
                    calibration,
                    config,
                    before_fit,
                )
                tell(f"{label(variant)}, {segment}: SHAP e interacciones")
                explanation = explain(model.booster, model.encoder, train, config)
                models.append(replace(model, explanation=explanation))
                grids[variant, segment] = rows
    report = ChallengerReport(models, grids, config, out)
    tell("tablas y figura")
    publish(report, models_out)
    return report


# --- Salidas --------------------------------------------------------------------------------------------------------


def grid_table(report: ChallengerReport) -> Table:
    years = report.config.periods.cv_selection_years
    header = (
        "variant", "segment", "num_leaves", "min_data_in_leaf", "trees", "gini_mean",
        *(f"gini_{y}" for y in years), "chosen",
    )  # fmt: skip
    rows = []
    for (variant, segment), own in report.grids.items():
        best = choose(own).hyper
        for r in sorted(own, key=lambda r: (r.hyper.num_leaves, r.hyper.min_data_in_leaf, r.hyper.trees)):  # fmt: skip
            h = r.hyper
            rows.append((
                variant, segment, h.num_leaves, h.min_data_in_leaf, h.trees, round(r.mean, DECIMALS),
                *(round(g, DECIMALS) for g in r.ginis), str(h == best).lower(),
            ))  # fmt: skip
    return Table(header, rows)


def shap_table(report: ChallengerReport) -> Table:
    rows = []
    for m in report.models:
        total = sum(v for _, v in m.explanation.importance)
        for name, value in m.explanation.importance:
            share = value / total if total else 0.0
            rows.append((m.variant, m.segment, name, round(value, DECIMALS), round(share, DECIMALS)))  # fmt: skip
    return Table(("variant", "segment", "variable", "mean_abs_shap", "share"), rows)


def interaction_table(report: ChallengerReport) -> Table:
    return Table(
        ("variant", "segment", "rank", "variable_1", "variable_2", "mean_abs_interaction"),
        [
            (m.variant, m.segment, i, a, b, round(v, DECIMALS))
            for m in report.models
            for i, (a, b, v) in enumerate(m.explanation.pairs, 1)
        ],
    )  # fmt: skip


def findings(model: Challenger) -> list[str]:
    """Bordes de la rejilla y nulos que el modelo no sabe tratar."""
    lines = [edge_text(e) + "." for e in model.edges]
    if model.nulls_as_zero:
        names = ", ".join(f"`{n}`" for n in model.nulls_as_zero)
        lines.append(
            f"Sin nulos al ajustar: {names}. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas."
        )
    return lines


def markdown(report: ChallengerReport) -> str:
    config = report.config
    c, mode = config.challenger, config.sampling.mode
    libraries = ", ".join(f"{n} {version(n)}" for n in LIBRARIES)
    lines = [
        "# Retador LightGBM: entrenamiento",
        "",
        (f"Generado por `uv run python -m mortgage_stress_test.pd.train_challenger --mode {mode}` (docs/SPEC_fase2.md §5.2; "
         "decisiones 68-72)."),
        "",
        f"- Modo de muestreo: `{mode}`. Solo se leen las filas de train y de calibración.",
        f"- {libraries}. Semilla {c.seed}, learning rate {c.learning_rate:g}, sin restricciones monótonas.",
        ("- Es un diagnóstico: no sustituye a la scorecard. La comparación está en `validation_report.md` y no se puede "
         "deducir de estos Gini, que son de los folds con los que se eligió la rejilla."),
        "",
        "## Modelos elegidos",
        "",
        *markdown_table(
            Table(
                ("modelo", "segmento", "variables", "hojas", "filas por hoja", "árboles", "Gini medio de CV (%)", "reserva"),
                [
                    (
                        label(m.variant), m.segment, str(len(m.names)), str(m.hyper.num_leaves),
                        str(m.hyper.min_data_in_leaf), str(m.hyper.trees), f"{100 * m.cv_gini:.1f}",
                        "sí" if m.at_capacity else "no",
                    )
                    for m in report.models
                ],
            )
        ),
        ("**Reserva por capacidad (decisión 70):** el modelo eligió el valor más complejo de algún hiperparámetro, así que "
         "pudo quedarse corto. Un empate suyo con la scorecard no bastaría para concluir que falta información. La "
         "ganancia frente al valor contiguo ayuda a juzgar si importa. La rejilla no se amplía."),
        "",
    ]  # fmt: skip
    for m in report.models:
        lines += [
            f"## {label(m.variant)}, `{m.segment}`",
            "",
            f"Variables: {', '.join(f'`{n}`' for n in m.names)}.",
            "",
            "**Hallazgos**",
            "",
            *([f"- {t}" for t in findings(m)] or ["Ninguno."]),
            "",
            f"**Importancia** (media de |SHAP|, en log-odds; las {SHOWN} primeras)",
            "",
            *markdown_table(
                Table(
                    ("variable", "media de abs(SHAP)"),
                    [(f"`{n}`", f"{v:.3f}") for n, v in m.explanation.importance[:SHOWN]],
                )
            ),
            "**Pares con mayor interacción** (media en valor absoluto, en log-odds)",
            "",
            *markdown_table(
                Table(
                    ("variable 1", "variable 2", "interacción media"),
                    [(f"`{a}`", f"`{b}`", f"{v:.3f}") for a, b, v in m.explanation.pairs],
                )
            ),
        ]  # fmt: skip
    lines += [
        "## Cómo leer SHAP",
        "",
        ("- Describe la predicción del modelo, no su Gini. Una variable que mueve mucho a pocas filas, como la mora pasada en "
         "`current`, sale con poca importancia aunque ayude a ordenar. Lo que aporta lo mide B − C."),
        "- Las variables correlacionadas (`orig_ltv`, `orig_cltv`, `ltv_indexed`) se reparten el mérito.",
        (f"- Submuestra fija del train: {c.shap.rows} filas para la importancia y {c.shap.interaction_rows} para las "
         "interacciones."),
        "",
    ]  # fmt: skip
    return "\n".join(lines)


def figure_shap(report: ChallengerReport, path: Path) -> None:
    plt = _pyplot()
    fig, axes = plt.subplots(len(SEGMENTS), len(VARIANTS), figsize=(13, 7), squeeze=False)  # fmt: skip
    models = {(m.segment, m.variant): m for m in report.models}
    limit = max(
        (v for m in report.models for _, v in m.explanation.importance[:1]), default=0
    )
    for row, segment in zip(axes, SEGMENTS, strict=True):
        for ax, variant in zip(row, VARIANTS, strict=True):
            if (model := models.get((segment, variant))) is None:
                ax.set_visible(False)
                continue
            top = model.explanation.importance[:SHOWN]
            ax.barh([n for n, _ in top], [v for _, v in top], height=0.65, color=SERIES[0])  # fmt: skip
            ax.invert_yaxis()
            ax.set_xlim(0, 1.05 * limit if limit and math.isfinite(limit) else 1)
            ax.set_title(f"{label(variant)}, {segment}")
            ax.grid(visible=False, axis="y")
            ax.grid(visible=True, axis="x")
            ax.set_xlabel("media de |SHAP| (log-odds)")
    fig.tight_layout()
    _note(fig, f"Submuestra fija del train. Hasta {SHOWN} variables por modelo. Misma escala horizontal en todos.")  # fmt: skip
    _save(fig, path)
    plt.close(fig)


def publish(report: ChallengerReport, models_out: Path) -> None:
    out, config = report.output_dir, report.config
    content = published_dict(report.models, config, {n: version(n) for n in LIBRARIES})  # fmt: skip
    files = {
        models_out / name: text_writer(text)
        for m in report.models
        for name, text in model_files(m).items()
    }
    files |= {
        out / "challenger_grid.csv": partial(write_table, grid_table(report)),
        out / "challenger_shap.csv": partial(write_table, shap_table(report)),
        out / "challenger_interactions.csv": partial(write_table, interaction_table(report)),
        out / "challenger_shap.png": partial(figure_shap, report),
        out / SUMMARY_NAME: text_writer(markdown(report)),
        out / MODELS_FILE: text_writer(json.dumps(content, indent=2, ensure_ascii=False) + "\n"),
    }  # fmt: skip
    write_files(files)


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.train_challenger",
        description="Retador LightGBM: rejilla, ajuste, calibracion y SHAP (SPEC_fase2 §5.2).",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument(
        "--mode",
        choices=SAMPLING_MODES,
        help="muestreo de esta ejecucion; sustituye a sampling.mode del YAML",
    )
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    parser.add_argument("--models-dir", type=Path, default=Path("models"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        config = load_phase2_config(args.config)
        if args.mode is not None:
            config = replace(config, sampling=replace(config.sampling, mode=args.mode))
        report = train_challenger(
            config,
            args.processed_dir,
            args.report_dir,
            args.models_dir,
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except ChallengerError as error:
        print(f"Error en el retador: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo leer la tabla de variables ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo escribir la salida ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    print(report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
