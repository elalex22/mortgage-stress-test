"""Entrenamiento del modelo de PD (docs/SPEC_fase2.md §8.1). De momento, las etapas de §4.2-§4.4: binning con WoE y
filtros previos de los dos segmentos. La selección forward, las scorecards y el LightGBM se añadirán aquí.

    uv run python -m mortgage_stress_test.pd.train [--config configs/phase2.yaml]

Lee `data/processed/features/variant=main/data.parquet` (el modelo se entrena con `main`, decisión 51) y escribe en
`reports/pd_model/`, o en `reports/pd_model/dev/` con `sampling.mode: dev` (esa carpeta no se commitea: los
resultados se publican con `full`):

- `binning_{segment}.csv`: tramos de cada variable con filas, préstamos, defaults, tasa, WoE e IV del tramo.
- `filters_{segment}.csv`: IV, PSI máximo, |ρ| máxima, VIF, F1-F3 y estado de cada candidata.
- `psi_by_year_{segment}.csv` y `correlation_{segment}.csv`: el detalle de F2 y de F3.
- `binning_summary.md`: modo, versión de optbinning, convención del WoE, embudo de filtros y hallazgos.

**Protección (§8.5).** Las celdas con menos de 10 préstamos distintos salen como `<10` (`disclosure.mask_row`) y, si
un tramo tiene alguna celda oculta, también su tasa, su WoE y su IV, que permitirían recalcularla. El `loan_id` solo
existe en memoria, para contar préstamos. Todo se calcula antes de escribir; los ficheros se escriben como
temporales y se mueven al final, así que un fallo no deja una mezcla de ejecuciones.

Códigos de salida: 0 si publica, 1 si un binning no cumple la spec y 2 si falta una entrada.
"""

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.disclosure import (
    COMPLEMENTARY,
    SMALL,
    Cell,
    mask,
    mask_row,
)
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.quality_report import Table, markdown_table, write_table
from mortgage_stress_test.data.target import PARQUET_NAME
from mortgage_stress_test.pd.binning import (
    NEUTRAL_RULES,
    OPTBINNING_VERSION,
    BinningError,
    SegmentBinning,
    fit_segment,
)
from mortgage_stress_test.pd.config import Phase2Config, load_phase2_config
from mortgage_stress_test.pd.features import features_partition
from mortgage_stress_test.pd.filters import (
    CANDIDATE,
    FORCED,
    OUT_F1,
    OUT_F2,
    OUT_F3,
    PSI_FLOOR,
    SegmentFilters,
    apply_filters,
)
from mortgage_stress_test.pd.sampling import DERIVED_COLUMNS, DERIVED_FROM, load_rows

TRAINING_VARIANT = "main"
SEGMENTS = ("current", "delinquent")
DEV_DIR = "dev"
KEY_COLUMNS = ("loan_id", "snapshot_date", "default_12m", "segment")
DECIMALS = 6  # redondeo de IV, WoE, PSI, ρ y VIF en los CSV: legibles y estables entre máquinas
SUMMARY_NAME = "binning_summary.md"


class InputError(FileNotFoundError):
    """Falta la tabla de variables, alguna de sus columnas o filas de entrenamiento de un segmento."""


@dataclass(frozen=True, slots=True)
class SegmentResult:
    binning: SegmentBinning
    filters: SegmentFilters


@dataclass(frozen=True, slots=True)
class TrainReport:
    mode: str
    output_dir: Path
    segments: dict[str, SegmentResult]

    def tables(self) -> dict[str, Table]:
        tables: dict[str, Table] = {}
        for name, result in self.segments.items():
            tables[f"binning_{name}"] = binning_table(result.binning)
            tables[f"filters_{name}"] = filters_table(result.filters)
            tables[f"psi_by_year_{name}"] = psi_table(result.filters)
            tables[f"correlation_{name}"] = correlation_table(result.filters)
        return tables

    def markdown(self, config: Phase2Config) -> str:
        return summary_markdown(self, config)

    def summary(self) -> str:
        """Resumen para la terminal: solo agregados enmascarados, nunca identificadores."""
        lines = [f"Binning y filtros (modo {self.mode}) en {self.output_dir}"]
        for name, result in self.segments.items():
            b, counts = result.binning, _funnel(result.filters)
            lines.append(
                f"  {name}: {_fmt(mask(Cell(b.rows, b.loans)))} filas, {_fmt(mask(Cell(b.loans, b.loans)))} "
                f"préstamos; {counts['candidates']} candidatas: {counts[OUT_F1]} fuera por F1, "
                f"{counts[OUT_F2]} por F2, {counts[OUT_F3]} por F3; al forward: {counts[FORCED]} obligatorias y "
                f"{counts[CANDIDATE]} candidatas"
            )
            lines += [f"    hallazgo: {f}" for f in result.filters.findings]
        return "\n".join(lines)


# --- Cálculo --------------------------------------------------------------------------------------------------------


def output_dir(config: Phase2Config, report_dir: Path) -> Path:
    return report_dir / DEV_DIR if config.sampling.mode == "dev" else report_dir


def required_columns(config: Phase2Config) -> list[str]:
    columns = [*KEY_COLUMNS]
    for name in config.binning.candidates:
        columns.append(DERIVED_FROM[name] if name in DERIVED_COLUMNS else name)
        if name in NEUTRAL_RULES:
            columns.append(NEUTRAL_RULES[name])
    return list(dict.fromkeys(columns))


def train(config: Phase2Config, processed_dir: Path, report_dir: Path) -> TrainReport:
    """Binning y filtros de los dos segmentos y publicación de los informes."""
    source_path = features_partition(processed_dir, TRAINING_VARIANT) / PARQUET_NAME
    if not source_path.exists():
        raise InputError(
            f"No existe la tabla de variables {source_path}. Ejecuta antes "
            f"`uv run python -m mortgage_stress_test.pd.features --variant {TRAINING_VARIANT}`"
        )
    source = f"read_parquet({literal(source_path)})"
    candidates = config.binning.candidates
    with duckdb.connect() as connection:
        present = {
            row[0]
            for row in connection.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
        }
        if missing := [c for c in required_columns(config) if c not in present]:
            raise InputError(
                f"A la tabla de variables le faltan columnas: {', '.join(missing)}"
            )
        extra = [flag for name, flag in NEUTRAL_RULES.items() if name in candidates]
        segments = {}
        for name in SEGMENTS:
            frame = load_rows(
                connection, config, source, [*candidates, *extra], segment=name
            )
            if frame.height == 0:
                raise InputError(
                    f"El segmento {name} no tiene filas de entrenamiento con target"
                )
            binning = fit_segment(frame, config.binning, name)
            segments[name] = SegmentResult(
                binning, apply_filters(binning, frame, config.selection)
            )
            del frame
    report = TrainReport(config.sampling.mode, output_dir(config, report_dir), segments)
    publish(report, config)
    return report


# --- Tablas ---------------------------------------------------------------------------------------------------------


def _round(value: float | None) -> float | None:
    if value is None or not np.isfinite(value):
        return value
    return round(float(value), DECIMALS) + 0.0  # + 0.0: sin "-0.0"


def binning_table(binning: SegmentBinning) -> Table:
    """Una fila por tramo. Por variable, las filas y los defaults de sus tramos suman el total del segmento, así que se
    enmascaran como una fila de la Fase 1 (`mask_row`), con supresión complementaria."""
    header = (
        "variable", "kind", "trend", "bin", "bin_kind", "rows", "loans", "defaults", "default_rate", "woe", "iv",
        "note",
    )  # fmt: skip
    total_rows = Cell(binning.rows, binning.loans)
    total_events = Cell(binning.events, binning.event_loans)
    rows = []
    for vb in binning.variables.values():
        keys = [str(i) for i in range(len(vb.bins))]
        shown_rows = mask_row(
            {k: Cell(b.rows, b.loans) for k, b in zip(keys, vb.bins, strict=True)},
            total_rows,
        )
        shown_events = mask_row(
            {
                k: Cell(b.events, b.event_loans)
                for k, b in zip(keys, vb.bins, strict=True)
            },
            total_events,
        )
        for k, b in zip(keys, vb.bins, strict=True):
            r, e = shown_rows[k], shown_events[k]
            hidden = isinstance(r, str) or isinstance(e, str)
            loans = (
                SMALL
                if 0 < b.loans < 10
                else (COMPLEMENTARY if r == COMPLEMENTARY else b.loans)
            )
            rows.append((
                vb.name, vb.kind, vb.trend, b.label, b.kind, r, loans, e,
                None if hidden or b.event_rate is None else _round(b.event_rate),
                None if hidden else _round(b.woe),
                None if hidden else _round(b.iv),
                b.note,
            ))  # fmt: skip
    return Table(header, rows)


def filters_table(filters: SegmentFilters) -> Table:
    header = (
        "variable", "kind", "trend", "forced", "iv", "max_psi", "max_psi_year", "max_abs_corr", "max_corr_with",
        "vif", "f1_iv", "f2_psi", "f2_exempt", "f3_corr", "status", "finding",
    )  # fmt: skip
    rows = [
        (
            v.name,
            v.kind,
            v.trend,
            v.forced,
            _round(v.iv),
            _round(v.max_psi),
            v.max_psi_year,
            _round(v.max_corr),
            v.max_corr_with,
            _round(v.vif),
            v.f1,
            v.f2,
            v.psi_exempt,
            v.f3,
            v.status,
            v.finding,
        )
        for v in filters.variables.values()
    ]
    return Table(header, rows)


def psi_table(filters: SegmentFilters) -> Table:
    years = sorted({y for v in filters.variables.values() for y in v.psi_by_year})
    rows = [
        (v.name, *(_round(v.psi_by_year.get(y)) for y in years))
        for v in filters.variables.values()
    ]
    return Table(("variable", *(str(y) for y in years)), rows)


def correlation_table(filters: SegmentFilters) -> Table:
    names = filters.correlated
    rows = [
        (a, *(_round(filters.correlation[i, j]) for j in range(len(names))))
        for i, a in enumerate(names)
    ]
    return Table(("variable", *names), rows)


def _funnel(filters: SegmentFilters) -> dict[str, int]:
    statuses = [v.status for v in filters.variables.values()]
    counts = {s: statuses.count(s) for s in (FORCED, CANDIDATE, OUT_F1, OUT_F2, OUT_F3)}
    return {"candidates": len(statuses), **counts}


def _fmt(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}".replace(",", ".")
    return str(value)


def summary_markdown(report: TrainReport, config: Phase2Config) -> str:
    s = config.selection
    lines = [
        "# Binning con WoE y filtros previos al forward",
        "",
        f"- Modo de muestreo: `{report.mode}`"
        + (
            " (iteración: los resultados se publican con `full`)"
            if report.mode == "dev"
            else ""
        ),
        "- Filas: snapshots del desarrollo con split `train` y target informado, por segmento.",
        (
            f"- optbinning {OPTBINNING_VERSION}, solver `cp`. Convención: `WoE = ln(%no eventos / %eventos)`; un WoE "
            "alto es un tramo seguro (§4.2)."
        ),
        f"- Filtros (§4.4): F1 IV ≥ {s.min_iv}; F2 PSI máximo por año < {s.max_psi} (suelo de {PSI_FLOOR} en las "
        f"proporciones); F3 |ρ de Spearman| ≤ {s.max_abs_corr}, voraz: obligatorias primero y después por IV. "
        f"VIF informativo (decisión 56; el límite {s.max_vif} se aplica en el forward). Obligatorias: "
        + ", ".join(f"`{v}`" for v in s.forced_variables)
        + ". Exentas de F2 por composición de la cartera (decisión 59; su PSI se publica): "
        + (", ".join(f"`{v}`" for v in s.psi_exempt) or "ninguna")
        + ". El PSI del DTI excluye las Relief Refinance (decisión 57)"
        + ".",
        "",
    ]
    for name, result in report.segments.items():
        b, f = result.binning, result.filters
        counts = _funnel(f)
        lines += [
            f"## Segmento `{name}`",
            "",
            (
                f"{_fmt(mask(Cell(b.rows, b.loans)))} filas, {_fmt(mask(Cell(b.loans, b.loans)))} préstamos y "
                f"{_fmt(mask(Cell(b.events, b.event_loans)))} defaults."
            ),
            "",
            "| Paso | Variables |",
            "|---|---|",
            f"| Candidatas | {counts['candidates']} |",
            f"| Fuera por F1 (IV) | {counts[OUT_F1]} |",
            f"| Fuera por F2 (PSI) | {counts[OUT_F2]} |",
            f"| Fuera por F3 (correlación) | {counts[OUT_F3]} |",
            f"| Al forward: obligatorias | {counts[FORCED]} |",
            f"| Al forward: candidatas | {counts[CANDIDATE]} |",
            "",
        ]
        table = Table(
            (
                "variable",
                "iv",
                "max_psi",
                "max_psi_year",
                "max_abs_corr",
                "max_corr_with",
                "vif",
                "status",
            ),
            [
                (
                    v.name,
                    _round(v.iv),
                    _round(v.max_psi),
                    None if v.max_psi_year is None else str(v.max_psi_year),
                    _round(v.max_corr),
                    v.max_corr_with,
                    _round(v.vif),
                    v.status,
                )
                for v in sorted(f.variables.values(), key=lambda v: (-v.iv, v.name))
            ],
        )
        lines += markdown_table(table)
        findings = list(f.findings)
        findings += [
            f"{vb.name}: el solver terminó con estado {vb.status} (solución válida, quizá no óptima)"
            for vb in b.variables.values()
            if vb.status
            not in (
                "OPTIMAL",
                "binary",
                "binary_merged",
                "categories",
                "grouped",
                "constant",
                "all_missing",
            )
        ]
        findings += [
            f"{vb.name}: {bin_.note}"
            for vb in b.variables.values()
            for bin_ in vb.bins
            if bin_.kind == "missing" and bin_.note
        ]
        findings += [
            f"{vb.name}: binaria con una categoría sin los mínimos de la decisión 55; tramo único, IV 0"
            for vb in b.variables.values()
            if vb.status == "binary_merged"
        ]
        findings += [
            f"{vb.name}: categorías fusionadas por los mínimos de la decisión 55 (o por max_n_bins); grupos: "
            + " | ".join(bin_.label for bin_ in vb.regular)
            for vb in b.variables.values()
            if vb.status == "grouped"
        ]
        lines += ["### Hallazgos", ""]
        lines += [f"- {x}" for x in findings] if findings else ["Ninguno."]
        lines.append("")
    return "\n".join(lines)


# --- Escritura ------------------------------------------------------------------------------------------------------


def publish(report: TrainReport, config: Phase2Config) -> None:
    """Escribe todo como temporales y solo al final los mueve a su nombre definitivo."""
    out = report.output_dir
    out.mkdir(parents=True, exist_ok=True)
    pending: list[tuple[Path, Path]] = []
    try:
        for name, table in report.tables().items():
            temporary = out / f".{name}.csv.tmp"
            write_table(table, temporary)
            pending.append((temporary, out / f"{name}.csv"))
        temporary = out / f".{SUMMARY_NAME}.tmp"
        temporary.write_text(report.markdown(config), encoding="utf-8", newline="\n")
        pending.append((temporary, out / SUMMARY_NAME))
        for temporary, final in pending:
            os.replace(temporary, final)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.train",
        description="Binning con WoE y filtros previos de las dos scorecards (SPEC_fase2 §4.2-§4.4).",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        config = load_phase2_config(args.config)
        report = train(config, args.processed_dir, args.report_dir)
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except BinningError as error:
        print(f"Error en el binning: {error}", file=sys.stderr)
        return 1
    except duckdb.Error as error:
        # Se omite el mensaje original a propósito: puede contener datos.
        print(
            f"Error: DuckDB no pudo leer la tabla de variables ({type(error).__name__})",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(f"Error: no se pudo escribir la salida ({error.strerror}). ¿Hay algún fichero abierto?",
              file=sys.stderr)  # fmt: skip
        return 2
    print(report.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
