"""Validación de las scorecards (docs/SPEC_fase2.md §7 y §8; decisiones 50, 51 y 64-66).

    uv run python -m mortgage_stress_test.pd.validate [--mode {dev,full}] [--config configs/phase2.yaml]

No ajusta ni cambia el modelo: lee las scorecards que dejó `pd.train` en `models/` y mide cómo funcionan. Hace lo mismo con
los retadores LightGBM de `pd.train_challenger` y los compara en las mismas filas (§7.6). El veredicto es solo de la
scorecard. Escribe en `reports/pd_model/` (o en su carpeta `dev/`) las métricas, la calibración, el veredicto, la
comparación, las figuras y `validation_report.md`.

**El modo `dev` no abre el test in-time ni el OOT** (decisión 65). Sirve para comprobar el proceso con el train y la CV
sin gastar la prueba: si se mira su resultado mientras se depura, deja de ser una prueba limpia. `full` exige el modelo
definitivo: el JSON de `models/` tiene que ser el mismo que el publicado en `reports/pd_model/`, y los ficheros del retador,
tener el SHA-256 publicado.

**Códigos de salida:** 0 si publica el informe, con el modelo aceptado O rechazado (un rechazo es un resultado, decisión
64); 1 si el modelo de un fold no se puede ajustar, y 2 si falta una entrada o algún modelo no es el definitivo. En los
dos últimos casos no escribe nada.
"""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

import duckdb

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.quality_report import write_table
from mortgage_stress_test.data.target import PARQUET_NAME
from mortgage_stress_test.pd.challenger import ChallengerError, load_challengers
from mortgage_stress_test.pd.config import (
    SAMPLING_MODES,
    SEGMENTS,
    Phase2Config,
    load_phase2_config,
)
from mortgage_stress_test.pd.features import features_partition
from mortgage_stress_test.pd.sampling import DERIVED_COLUMNS, DERIVED_FROM
from mortgage_stress_test.pd.scorecard import (
    Scorecard,
    ScorecardError,
    columns_needed,
    read_scorecard,
)
from mortgage_stress_test.pd.selection import SelectionError
from mortgage_stress_test.pd.train import (
    KEY_COLUMNS,
    TRAINING_VARIANT,
    InputError,
    output_dir,
    text_writer,
    write_files,
)
from mortgage_stress_test.pd.validation import (
    AGE,
    FORBEARANCE,
    Check,
    Metric,
    Results,
    evaluate,
)
from mortgage_stress_test.pd.validation_report import (
    REPORT_NAME,
    figures,
    markdown,
    rejected_by,
    summary,
    tables,
)


@dataclass(frozen=True, slots=True)
class ValidationReport:
    results: Results
    config: Phase2Config
    output_dir: Path

    @property
    def metrics(self) -> dict[tuple[str, str], Metric]:
        return self.results.metrics

    @property
    def checks(self) -> tuple[Check, ...]:
        return self.results.checks

    @property
    def rejected_by(self) -> tuple[str, ...]:
        return rejected_by(self.checks)

    @property
    def accepted(self) -> bool:
        """Con `dev` no hay comprobaciones: ni aceptado ni rechazado."""
        return bool(self.checks) and not self.rejected_by

    def summary(self) -> str:
        return summary(self.results, self.config, self.output_dir)


# --- Entradas -------------------------------------------------------------------------------------------------------


def load_models(
    config: Phase2Config, report_dir: Path, models_dir: Path
) -> tuple[dict[str, Scorecard], dict[str, dict]]:
    """Scorecards completas de `models/` y sus JSON publicados, después de comprobar que son el mismo modelo y que se
    ajustó con el modo y los parámetros de la configuración."""
    mode = config.sampling.mode
    again = f"Ejecuta antes `uv run python -m mortgage_stress_test.pd.train --mode {mode}`"  # fmt: skip
    cards, published = {}, {}
    for segment in SEGMENTS:
        name = f"scorecard_{segment}.json"
        paths = (models_dir / name, report_dir / name)
        for path in paths:
            if not path.exists():
                raise InputError(f"No existe {path}. {again}")
        try:
            card, card_mode = read_scorecard(paths[0])
            complete, public = (
                json.loads(p.read_text(encoding="utf-8")) for p in paths
            )
            same = _hide_like(complete, public) == public
        except (ScorecardError, ValueError, KeyError, TypeError) as error:
            raise InputError(f"{paths[0]}: no se puede usar ({error}). {again}") from None  # fmt: skip
        if card_mode != mode:
            raise InputError(
                f"{paths[0]} se ajustó con el modo {card_mode}, no {mode}. {again}"
            )
        if not same:
            raise InputError(
                f"{paths[0]} no es el modelo publicado en {paths[1]}: no es el definitivo. {again}"
            )
        if (card.master_scale, card.points) != (
            config.master_scale,
            config.scorecard_points,
        ):
            raise InputError(
                f"{paths[0]} tiene otra escala maestra u otros puntos que la configuración. {again}"
            )
        cards[segment], published[segment] = card, public
    return cards, published


def _hide_like(complete: dict, public: dict) -> dict:
    """La versión completa con los mismos tramos ocultos que la publicada: si es el mismo modelo, son iguales."""
    variables = []
    for own, other in zip(complete["variables"], public["variables"], strict=True):
        bins = [
            {**b, "woe": None, "points": None, "hidden": True} if o["hidden"] else b
            for b, o in zip(own["bins"], other["bins"], strict=True)
        ]
        variables.append({**own, "bins": bins})
    return {**complete, "variables": variables}


def feature_source(
    connection: duckdb.DuckDBPyConnection,
    processed_dir: Path,
    variant: str,
    columns: Mapping[str, Sequence[str]],
) -> str:
    """`read_parquet` de la tabla de variables, tras comprobar que existe y que tiene las columnas de cada segmento."""
    path = features_partition(processed_dir, variant) / PARQUET_NAME
    if not path.exists():
        raise InputError(
            f"No existe la tabla de variables {path}. Ejecuta antes "
            f"`uv run python -m mortgage_stress_test.pd.features --variant {variant}`"
        )
    source = f"read_parquet({literal(path)})"
    present = {
        row[0]
        for row in connection.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
    }
    wanted = list(KEY_COLUMNS)
    for names in columns.values():
        wanted += [DERIVED_FROM[n] if n in DERIVED_COLUMNS else n for n in names]
    if missing := sorted({c for c in wanted if c not in present}):
        raise InputError(
            f"A la tabla de variables ({variant}) le faltan columnas: {', '.join(missing)}"
        )
    return source


# --- Cálculo y escritura --------------------------------------------------------------------------------------------


def validate(
    config: Phase2Config,
    processed_dir: Path,
    report_dir: Path,
    models_dir: Path,
    progress: Callable[[str], None] = lambda message: None,
) -> ValidationReport:
    """Valida las scorecards, las compara con el retador y publica el informe. Todas las entradas se comprueban antes de
    leer una sola fila."""
    out, models_out = output_dir(config, report_dir), output_dir(config, models_dir)
    cards, published = load_models(config, out, models_out)
    models = load_challengers(config, out, models_out, cards)
    # `strict` solo se puntúa con las scorecards: no necesita las columnas del retador.
    own = {s: [*columns_needed(cards, s), AGE, FORBEARANCE] for s in SEGMENTS}
    every = {
        s: [*own[s], *(n for (_, t), m in models.items() if t == s for n in m.names)]
        for s in SEGMENTS
    }
    with duckdb.connect() as connection:
        main_source = feature_source(connection, processed_dir, TRAINING_VARIANT, every)
        strict_source = (
            None
            if config.sampling.mode == "dev"
            else feature_source(connection, processed_dir, "strict", own)
        )
        results = evaluate(
            connection, config, cards, main_source, strict_source, progress, models
        )
    progress("informe y figuras")
    names = {segment: card.names for segment, card in cards.items()}
    text = markdown(results, config, names)
    write_files(
        {
            **{
                out / f"{name}.csv": partial(write_table, table)
                for name, table in tables(results, config).items()
            },
            **{
                out / name: draw
                for name, draw in figures(results, config, published).items()
            },
            out / REPORT_NAME: text_writer(text),
        }
    )
    return ValidationReport(results, config, out)


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.validate",
        description="Validacion de las scorecards de PD: metricas, semaforo, veredicto e informe (SPEC_fase2 §7).",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument(
        "--mode",
        choices=SAMPLING_MODES,
        help="dev: solo train y validacion cruzada; full: tambien el test in-time y el OOT",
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
        report = validate(
            config,
            args.processed_dir,
            args.report_dir,
            args.models_dir,
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except SelectionError as error:
        print(f"Error en la validacion cruzada: {error}", file=sys.stderr)
        return 1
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
