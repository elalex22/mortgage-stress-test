"""Entrenamiento de las scorecards de PD (docs/SPEC_fase2.md §8.1): las etapas de §4.2-§5.1 para los dos segmentos, que
son binning con WoE, filtros previos, selección forward y scorecards. El retador LightGBM va aparte, en
`pd.train_challenger`, para poder ajustarlo sin tocar las scorecards.

    uv run python -m mortgage_stress_test.pd.train [--mode {dev,full}] [--config configs/phase2.yaml]

`--mode` sustituye a `sampling.mode` solo en esta ejecución; sin la opción manda el YAML.

Lee `data/processed/features/variant=main/data.parquet` (el modelo se entrena con `main`, decisión 51) y escribe en
`reports/pd_model/` y `models/`, o en sus carpetas `dev/` con el modo `dev` (no se commitean: los resultados se
publican con `full`):

- `binning_{segment}.csv`: tramos de cada variable con filas, préstamos, defaults, tasa, WoE e IV del tramo.
- `filters_{segment}.csv`: IV, PSI máximo, |ρ| máxima, VIF, F1-F3 y estado de cada candidata.
- `psi_by_year_{segment}.csv` y `correlation_{segment}.csv`: el detalle de F2 y de F3.
- `variable_selection_{segment}.csv`: el recorrido del forward, con lo descartado y por qué.
- `scorecard_{segment}.json`: coeficientes, WoE y puntos. En `models/`, la versión completa para `pd.score`.
- `binning_summary.md` y `scorecard_summary.md`: lo mismo, para leer.

**Protección (§8.5).** Las celdas con menos de 10 préstamos distintos salen como `<10` (`disclosure.mask_row`) y, si
un tramo tiene alguna celda oculta, también su tasa, su WoE, su IV y sus puntos, que permitirían recalcularla. El `loan_id` solo
existe en memoria, para contar préstamos. Todo se calcula antes de escribir; los ficheros se escriben como
temporales y se mueven al final, así que un fallo no deja una mezcla de ejecuciones.

Códigos de salida: 0 si publica, 1 si un binning o una scorecard no cumple la spec y 2 si falta una entrada.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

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
from mortgage_stress_test.pd.config import (
    SAMPLING_MODES,
    Phase2Config,
    load_phase2_config,
)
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
from mortgage_stress_test.pd.scorecard import (
    STATSMODELS_VERSION,
    Scorecard,
    ScorecardError,
    fit_scorecard,
    scorecard_dict,
)
from mortgage_stress_test.pd.selection import (
    OUT_SIGN,
    OUT_VIF,
    ForwardResult,
    SelectionError,
    forward,
    selection_data,
)

TRAINING_VARIANT = "main"
SEGMENTS = ("current", "delinquent")
DEV_DIR = "dev"
KEY_COLUMNS = ("loan_id", "snapshot_date", "default_12m", "segment")
DECIMALS = 6  # redondeo de IV, WoE, PSI, ρ y VIF en los CSV: legibles y estables entre máquinas
SUMMARY_NAME = "binning_summary.md"
SCORECARD_SUMMARY_NAME = "scorecard_summary.md"


class InputError(FileNotFoundError):
    """Falta la tabla de variables, alguna de sus columnas o filas de entrenamiento de un segmento."""


@dataclass(frozen=True, slots=True)
class SegmentResult:
    binning: SegmentBinning
    filters: SegmentFilters
    forward: ForwardResult
    scorecard: Scorecard


@dataclass(frozen=True, slots=True)
class TrainReport:
    mode: str
    output_dir: Path
    models_dir: Path
    segments: dict[str, SegmentResult]

    def tables(self) -> dict[str, Table]:
        tables: dict[str, Table] = {}
        for name, result in self.segments.items():
            tables[f"binning_{name}"] = binning_table(result.binning)
            tables[f"filters_{name}"] = filters_table(result.filters)
            tables[f"psi_by_year_{name}"] = psi_table(result.filters)
            tables[f"correlation_{name}"] = correlation_table(result.filters)
            tables[f"variable_selection_{name}"] = selection_table(result.forward)
        return tables

    def markdown(self, config: Phase2Config) -> str:
        return summary_markdown(self, config)

    def summary(self) -> str:
        """Resumen para la terminal: solo agregados enmascarados, nunca identificadores."""
        lines = [
            f"Binning, filtros y scorecards (modo {self.mode}) en {self.output_dir}",
            f"Scorecards completas, fuera del repositorio, en {self.models_dir}",
        ]
        for name, result in self.segments.items():
            b, counts = result.binning, _funnel(result.filters)
            lines.append(
                f"  {name}: {_fmt(mask(Cell(b.rows, b.loans)))} filas, {_fmt(mask(Cell(b.loans, b.loans)))} "
                f"préstamos; {counts['candidates']} candidatas: {counts[OUT_F1]} fuera por F1, "
                f"{counts[OUT_F2]} por F2, {counts[OUT_F3]} por F3; al forward: {counts[FORCED]} obligatorias y "
                f"{counts[CANDIDATE]} candidatas"
            )
            last = result.forward.path[-1]
            lines.append(
                f"    scorecard: {', '.join(result.forward.selected)}; Gini medio fuera de tiempo "
                f"{100 * last.gini_mean:.1f}; parada: {result.forward.stop_reason}"
            )
            findings = [*result.filters.findings, *result.scorecard.findings]
            lines += [f"    hallazgo: {f}" for f in findings]
        return "\n".join(lines)


# --- Cálculo --------------------------------------------------------------------------------------------------------


def output_dir(config: Phase2Config, base: Path) -> Path:
    """`base`, o su carpeta `dev/` con el modo `dev`. Vale para los informes y para los modelos."""
    return base / DEV_DIR if config.sampling.mode == "dev" else base


def required_columns(config: Phase2Config) -> list[str]:
    columns = [*KEY_COLUMNS]
    for name in config.binning.candidates:
        columns.append(DERIVED_FROM[name] if name in DERIVED_COLUMNS else name)
        if name in NEUTRAL_RULES:
            columns.append(NEUTRAL_RULES[name])
    return list(dict.fromkeys(columns))


def _silent(message: str) -> None:
    pass


def train(
    config: Phase2Config,
    processed_dir: Path,
    report_dir: Path,
    models_dir: Path,
    progress: Callable[[str], None] = _silent,
) -> TrainReport:
    """Binning, filtros, forward y scorecard de los dos segmentos y publicación. `progress` recibe una línea por etapa
    (en modo `full` tarda minutos)."""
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
            segments[name] = _train_segment(frame, config, name, progress)
            del frame
    report = TrainReport(
        config.sampling.mode,
        output_dir(config, report_dir),
        output_dir(config, models_dir),
        segments,
    )
    publish(report, config)
    return report


def _train_segment(
    frame: pl.DataFrame,
    config: Phase2Config,
    name: str,
    progress: Callable[[str], None],
) -> SegmentResult:
    progress(f"{name}: binning y filtros")
    binning = fit_segment(frame, config.binning, name)
    filters = apply_filters(binning, frame, config.selection)
    progress(f"{name}: binning de los folds de seleccion")
    data = selection_data(binning, frame, config, filters.survivors)
    result = forward(data, config.selection, progress)
    del data
    progress(f"{name}: scorecard final")
    card = fit_scorecard(binning, frame, result.selected, config)
    return SegmentResult(binning, filters, result, card)


# --- Tablas ---------------------------------------------------------------------------------------------------------


def _round(value: float | None) -> float | None:
    if value is None or not np.isfinite(value):
        return value
    return round(float(value), DECIMALS) + 0.0  # + 0.0: sin "-0.0"


def masked_counts(
    binning: SegmentBinning, name: str
) -> list[tuple[int | str, int | str, bool]]:
    """Filas y defaults publicables de cada tramo de una variable, y si el tramo queda oculto. Las filas y los defaults
    de los tramos suman el total del segmento, así que se enmascaran como una fila de la Fase 1 (`mask_row`), con
    supresión complementaria. Es la única máscara de los tramos: la usan el CSV del binning y la scorecard."""
    bins = binning.variables[name].bins
    keys = [str(i) for i in range(len(bins))]
    shown_rows = mask_row(
        {k: Cell(b.rows, b.loans) for k, b in zip(keys, bins, strict=True)},
        Cell(binning.rows, binning.loans),
    )
    shown_events = mask_row(
        {k: Cell(b.events, b.event_loans) for k, b in zip(keys, bins, strict=True)},
        Cell(binning.events, binning.event_loans),
    )
    return [
        (
            shown_rows[k],
            shown_events[k],
            isinstance(shown_rows[k], str) or isinstance(shown_events[k], str),
        )
        for k in keys
    ]


def hidden_bins(binning: SegmentBinning) -> dict[str, set[int]]:
    """Tramos cuyo WoE y puntos no se publican, por variable."""
    return {
        name: {
            i for i, (_, _, hidden) in enumerate(masked_counts(binning, name)) if hidden
        }
        for name in binning.variables
    }


def binning_table(binning: SegmentBinning) -> Table:
    """Una fila por tramo, con la máscara de `masked_counts`."""
    header = (
        "variable", "kind", "trend", "bin", "bin_kind", "rows", "loans", "defaults", "default_rate", "woe", "iv",
        "note",
    )  # fmt: skip
    rows = []
    for vb in binning.variables.values():
        shown = masked_counts(binning, vb.name)
        for b, (r, e, hidden) in zip(vb.bins, shown, strict=True):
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


def selection_table(result: ForwardResult) -> Table:
    """El recorrido completo del forward: una fila por paso y candidata. Sin recuentos."""
    header = (
        "step", "variable", "decision", "gini_mean", "gain_pp", *(f"gini_{y}" for y in result.years),
        "folds_improved", "folds_wrong_sign", "folds_constant", "max_vif", "max_vif_variable", "reason",
    )  # fmt: skip
    rows = [
        (
            s.step, s.variable, s.decision, _round(s.gini_mean), _round(s.gain_pp),
            *(_round(s.gini_by_fold.get(y)) for y in result.years),
            s.folds_improved, s.folds_wrong_sign, s.folds_constant, _round(s.max_vif), s.max_vif_variable, s.reason,
        )
        for s in result.steps
    ]  # fmt: skip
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
            f"{vb.name}, tramo {bin_.label}: {bin_.note}"
            for vb in b.variables.values()
            for bin_ in vb.bins
            if bin_.kind != "relief_refinance" and bin_.note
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


def _decimals(value: float | None, digits: int) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _forward_findings(result: SegmentResult) -> list[str]:
    """Lo que conviene mirar del forward: variables elegidas que fueron inestables o constantes en algún fold, y
    candidatas descartadas por signo o VIF que habrían mejorado el Gini."""
    folds = len(result.forward.years)
    findings = []
    for s in result.forward.path:
        if s.folds_wrong_sign:
            findings.append(
                f"al entrar {s.variable}, algún coeficiente tenía el signo incorrecto en {s.folds_wrong_sign} de "
                f"{folds} folds (no bloquea, decisión 60)"
            )
        if s.folds_constant:
            findings.append(
                f"{s.variable}: un solo tramo en {s.folds_constant} de {folds} folds, donde no aporta (decisión 61)"
            )
    last = max(s.step for s in result.forward.steps)
    findings += [
        f"{s.variable}: descartada en el último paso; añadirla cambiaría el Gini medio en "
        f"{_decimals(s.gain_pp, 2)} puntos. Motivo: {s.reason}"
        for s in result.forward.steps
        if s.step == last and s.decision in (OUT_SIGN, OUT_VIF)
    ]
    return [*findings, *result.scorecard.findings]


def scorecard_markdown(report: TrainReport, config: Phase2Config) -> str:
    s, p = config.selection, config.scorecard_points
    lines = [
        "# Selección forward y scorecards",
        "",
        f"- Modo de muestreo: `{report.mode}`"
        + (
            " (iteración: los resultados se publican con `full`)"
            if report.mode == "dev"
            else ""
        ),
        (
            "- Forward (§4.5): en cada paso entra la candidata con mayor Gini medio en el test de los folds, si con "
            f"ella todos los coeficientes son negativos y todos los VIF < {s.max_vif:g} en el desarrollo completo. "
            f"Parada: mejora < {s.min_gini_gain_pp:g} puntos o {s.max_variables} variables."
        ),
        (
            f"- Modelo final: logit de statsmodels {STATSMODELS_VERSION} sobre los WoE. El error estándar agrupado "
            "por préstamo es el válido; el error sin agrupar trata como independientes los snapshots de un mismo "
            "préstamo y solo se muestra para comparar."
        ),
        (
            f"- Puntos (§5.1): {p.base_points:g} a odds {p.base_odds:g}:1 y {p.pdo:g} más cada vez que los odds se "
            "doblan. Más puntos = menos riesgo. Aquí van redondeados; en los JSON, no."
        ),
        "- Los p-valores son optimistas: no descuentan que las variables se eligieron con los mismos datos.",
        "",
    ]
    for name, result in report.segments.items():
        card = result.scorecard
        path = Table(
            ("paso", "variable", "Gini medio", "mejora (pp)")
            + tuple(str(y) for y in result.forward.years)
            + ("folds en que mejora",),
            [
                (
                    str(x.step),
                    x.variable,
                    _decimals(100 * x.gini_mean, 1),
                    _decimals(x.gain_pp, 2),
                    *(
                        _decimals(100 * x.gini_by_fold[y], 1)
                        for y in result.forward.years
                    ),
                    "-" if x.folds_improved is None else str(x.folds_improved),
                )
                for x in result.forward.path
            ],
        )
        coefficients = Table(
            (
                "variable",
                "coeficiente",
                "error agrupado",
                "error sin agrupar",
                "z",
                "p-valor",
                "IC 95 %",
                "VIF",
            ),
            [
                (
                    c.name,
                    _decimals(c.coefficient, 4),
                    _decimals(c.std_error, 4),
                    _decimals(c.std_error_naive, 4),
                    _decimals(c.z, 1),
                    "< 0.001" if c.p_value < 0.001 else _decimals(c.p_value, 3),
                    f"[{c.ci_low:.4f}, {c.ci_high:.4f}]",
                    _decimals(c.vif, 2),
                )
                for c in (card.intercept, *card.coefficients)
            ],
        )
        hidden = hidden_bins(card.binning)
        points = Table(
            ("variable", "tramo", "WoE", "puntos"),
            [
                (
                    variable,
                    b.label,
                    COMPLEMENTARY if i in hidden[variable] else _decimals(b.woe, 3),
                    COMPLEMENTARY if i in hidden[variable] else _decimals(x, 0),
                )
                for variable in card.names
                for i, (b, x) in enumerate(
                    zip(
                        card.binning.variables[variable].bins,
                        card.bin_points(variable),
                        strict=True,
                    )
                )
            ],
        )
        findings = _forward_findings(result)
        lines += [
            f"## Segmento `{name}`",
            "",
            "### Recorrido del forward (Gini en %)",
            "",
            *markdown_table(path),
            f"Parada: {result.forward.stop_reason}.",
            "",
            "### Coeficientes",
            "",
            *markdown_table(coefficients),
            "### Puntos por tramo",
            "",
            *markdown_table(points),
            "### Hallazgos",
            "",
            *([f"- {x}" for x in findings] if findings else ["Ninguno."]),
            "",
        ]
    return "\n".join(lines)


# --- Escritura ------------------------------------------------------------------------------------------------------


def _json(content: dict) -> str:
    return json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def publish(report: TrainReport, config: Phase2Config) -> None:
    """Escribe todo como temporales, en `reports/` y en `models/`, y solo al final los mueve a su nombre definitivo."""
    out, models = report.output_dir, report.models_dir
    texts = {
        out / SUMMARY_NAME: report.markdown(config),
        out / SCORECARD_SUMMARY_NAME: scorecard_markdown(report, config),
    }
    for name, result in report.segments.items():
        card = result.scorecard
        file_name = f"scorecard_{name}.json"
        hidden = hidden_bins(card.binning)
        texts[out / file_name] = _json(scorecard_dict(card, report.mode, hidden))
        texts[models / file_name] = _json(scorecard_dict(card, report.mode))
    files = {path: text_writer(text) for path, text in texts.items()}
    for name, table in report.tables().items():
        files[out / f"{name}.csv"] = partial(write_table, table)
    write_files(files)


def text_writer(text: str) -> Callable[[Path], None]:
    def write(path: Path) -> None:
        path.write_text(text, encoding="utf-8", newline="\n")

    return write


def write_files(files: Mapping[Path, Callable[[Path], None]]) -> None:
    """Escribe cada fichero como temporal en su carpeta y solo al final los mueve todos a su nombre definitivo: si falla
    alguno (un CSV abierto en Excel, por ejemplo), no se ha cambiado nada."""
    pending: list[tuple[Path, Path]] = []
    try:
        for final, write in files.items():
            final.parent.mkdir(parents=True, exist_ok=True)
            # La extensión se conserva: matplotlib elige el formato por ella.
            temporary = final.with_name(f".tmp-{final.name}")
            pending.append((temporary, final))
            write(temporary)
        for temporary, final in pending:
            os.replace(temporary, final)
    finally:
        for temporary, _ in pending:
            temporary.unlink(missing_ok=True)


# --- Terminal -------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.train",
        description="Binning, filtros, forward y scorecards de los dos segmentos (SPEC_fase2 §4.2-§5.1).",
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
        report = train(
            config,
            args.processed_dir,
            args.report_dir,
            args.models_dir,
            progress=lambda message: print(message, file=sys.stderr, flush=True),
        )
    except (ConfigError, InputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except BinningError as error:
        print(f"Error en el binning: {error}", file=sys.stderr)
        return 1
    except (SelectionError, ScorecardError) as error:
        print(f"Error en la scorecard: {error}", file=sys.stderr)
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
