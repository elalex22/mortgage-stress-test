"""Tablas, informe y figuras de `pd.validate` (docs/SPEC_fase2.md §8.2-§8.5).

Aquí no se calcula nada del modelo: se presentan los resultados de `pd/validation.py`. Todo recuento pasa por
`mask_groups`; donde se oculta un recuento se ocultan también sus medidas (O/E, tasa, Gini...), y en las figuras queda
un hueco.
"""

import math
from collections.abc import Callable, Iterable, Sequence
from datetime import date
from functools import partial
from pathlib import Path

from mortgage_stress_test.data.eda import (
    GRID,
    NEGATIVE,
    NEUTRAL,
    POSITIVE,
    SERIES,
    TEXT,
    TEXT_SECONDARY,
    _note,
    _pyplot,
    _save,
)
from mortgage_stress_test.data.quality_report import Table, markdown_table
from mortgage_stress_test.pd.config import Phase2Config
from mortgage_stress_test.pd.metrics import RED, jeffreys, light
from mortgage_stress_test.pd.train import DECIMALS
from mortgage_stress_test.pd.validation import (
    AGE_TOP,
    MORATORIUM,
    NORMAL,
    SEGMENTS,
    TEST,
    TOTAL,
    TRAIN,
    Check,
    Group,
    Metric,
    Results,
    Shown,
    grade_light,
    mask_groups,
)

MODEL = "scorecard"  # el retador tendrá sus propias filas en metrics.csv
REPORT_NAME = "validation_report.md"
SAMPLE_LABELS = {
    TRAIN: "train",
    TEST: "test in-time",
    MORATORIUM: "OOT moratoria",
    NORMAL: "OOT normal",
}
SEGMENT_LABELS = {
    "current": "al corriente",
    "delinquent": "en mora",
    TOTAL: "total de la cartera",
}
MEASURE_LABELS = {
    "gini_drop_pp": "caída de Gini frente al train (pp)",
    "oe_abs_dev": "desviación del O/E, |O/E − 1|",
    "psi": "PSI por grado",
    "gini": "Gini",
}


def _round(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), DECIMALS) + 0.0


def _rate(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


# --- Tablas ---------------------------------------------------------------------------------------------------------


def _family(sample: str) -> str:
    """Muestras que se enmascaran juntas: los folds, los dos periodos del OOT y los años del OOT."""
    if sample in (MORATORIUM, NORMAL):
        return "oot"
    return sample[:3] if sample[:3] == "cv_" or sample[:4] == "oot_" else sample


def masked_metrics(results: Results) -> dict[tuple[str, str], tuple[Metric, Shown]]:
    families: dict[str, list[Metric]] = {}
    for m in results.metrics.values():
        families.setdefault(_family(m.sample), []).append(m)
    shown = {}
    for own in families.values():
        shown |= mask_groups(own)
    return {
        (sample, segment): (m, shown[segment, sample])
        for (sample, segment), m in results.metrics.items()
    }


def metrics_table(results: Results, config: Phase2Config) -> Table:
    v = config.validation
    header = (
        "model", "sample", "segment", "rows", "loans", "defaults", "default_rate", "mean_pd", "oe", "oe_light",
        "gini", "gini_se", "gini_ci_low", "gini_ci_high", "gini_drop_pp", "gini_drop_se", "gini_drop_ci_low",
        "gini_drop_ci_high", "gini_light", "ks", "brier", "psi", "psi_light",
    )  # fmt: skip
    rows = []
    for (sample, segment), (m, s) in masked_metrics(results).items():
        counts = (MODEL, sample, segment, s.rows, s.loans, s.defaults)
        if s.hidden:
            rows.append((*counts, *[None] * (len(header) - len(counts))))
            continue
        is_train = sample == TRAIN
        rows.append((
            *counts, _round(m.defaults / m.rows), _round(m.expected / m.rows), _round(m.oe),
            light(m.deviation, v.oe_abs_dev), _round(m.gini), *map(_round, m.gini_ci), _round(m.drop),
            *map(_round, m.drop_ci), light(m.drop, v.gini_drop_pp), _round(m.ks), _round(m.brier), _round(m.psi),
            None if is_train else light(m.psi, v.psi),
        ))  # fmt: skip
    return Table(header, rows)


def year_table(results: Results, config: Phase2Config) -> Table:
    """Calibración por año: cada fold de la CV y cada año del OOT."""
    header = (
        "sample",
        "year",
        "segment",
        "rows",
        "defaults",
        "mean_pd",
        "default_rate",
        "oe",
        "light",
    )
    rows = []
    for (sample, segment), (m, s) in masked_metrics(results).items():
        kind, _, year = sample.rpartition("_")
        if not year.isdigit():
            continue
        measures = (
            (None,) * 4
            if s.hidden
            else (
                _round(m.expected / m.rows),
                _round(m.defaults / m.rows),
                _round(m.oe),
                light(m.deviation, config.validation.oe_abs_dev),
            )
        )
        rows.append((kind, int(year), segment, s.rows, s.defaults, *measures))
    return Table(header, rows)


def masked_groups(groups: Iterable[Group]) -> list[tuple[Group, Shown]]:
    by_sample: dict[str, list[Group]] = {}
    for g in groups:
        by_sample.setdefault(g.sample, []).append(g)
    result = []
    for own in by_sample.values():
        shown = mask_groups(own)
        result += [(g, shown[g.segment, g.key]) for g in own]
    order = {s: i for i, s in enumerate(SAMPLE_LABELS)}
    return sorted(result, key=lambda pair: order.get(pair[0].sample, 0))


def grade_table(results: Results, config: Phase2Config) -> Table:
    header = (
        "sample", "segment", "grade", "pd_from", "pd_to", "rows", "loans", "defaults", "expected", "mean_pd",
        "default_rate", "oe", "light", "jeffreys_p",
    )  # fmt: skip
    scale = (0.0, *config.master_scale)
    rows = []
    for g, s in masked_groups(results.grades):
        limits = (scale[g.key - 1], scale[g.key])
        measures = (
            (None,) * 6
            if s.hidden
            else (
                _round(g.expected),
                _round(g.expected / g.rows),
                _round(g.defaults / g.rows),
                _round(g.oe),
                grade_light(g, config.validation),
                _round(jeffreys(g.defaults, g.rows, g.expected / g.rows)),
            )
        )
        rows.append((g.sample, g.segment, g.key, *limits, s.rows, s.loans, s.defaults, *measures))  # fmt: skip
    return Table(header, rows)


def age_table(results: Results) -> Table:
    header = (
        "sample", "segment", "age_year", "rows", "loans", "defaults", "expected", "mean_pd", "default_rate", "oe",
    )  # fmt: skip
    rows = []
    for g, s in masked_groups(results.ages):
        measures = (
            (None,) * 4
            if s.hidden
            else (
                _round(g.expected),
                _round(g.expected / g.rows),
                _round(g.defaults / g.rows),
                _round(g.oe),
            )
        )
        label = f"{AGE_TOP}+" if g.key == AGE_TOP else str(g.key)
        rows.append((g.sample, g.segment, label, s.rows, s.loans, s.defaults, *measures))  # fmt: skip
    return Table(header, rows)


def csi_table(results: Results) -> Table:
    return Table(
        ("sample", "segment", "variable", "csi"),
        [(*key, _round(value)) for key, value in results.csi.items()],
    )


def overlay_table(results: Results) -> Table:
    header = (
        "segment",
        "in_forbearance",
        "rows",
        "loans",
        "defaults",
        "expected",
        "default_rate",
        "oe",
    )
    rows = []
    for g, s in masked_groups(results.overlay):
        measures = (
            (None,) * 3
            if s.hidden
            else (_round(g.expected), _round(g.defaults / g.rows), _round(g.oe))
        )
        rows.append((g.segment, str(g.key).lower(), s.rows, s.loans, s.defaults, *measures))  # fmt: skip
    return Table(header, rows)


def strict_table(results: Results) -> Table:
    """Por trimestre del OOT, total de la cartera: tasa observada y PD media con las dos definiciones."""
    header = (
        "snapshot_date", "rows_main", "defaults_main", "default_rate_main", "mean_pd_main", "rows_strict",
        "defaults_strict", "default_rate_strict", "mean_pd_strict",
    )  # fmt: skip
    cells: dict = {}
    for variant in ("main", "strict"):
        for g, s in masked_groups(results.quarters[variant]):
            if g.segment == TOTAL:
                rates = (
                    (None, None)
                    if s.hidden
                    else (_round(g.defaults / g.rows), _round(g.expected / g.rows))
                )
                cells[g.key, variant] = (s.rows, s.defaults, *rates)
    empty = (None,) * 4
    return Table(
        header,
        [
            (day.isoformat(), *cells.get((day, "main"), empty), *cells.get((day, "strict"), empty))
            for day in sorted({day for day, _ in cells})
        ],
    )  # fmt: skip


def hidden_checks(results: Results) -> set[Check]:
    """Comprobaciones cuyo valor no se publica porque la tabla oculta sus recuentos: con las filas y la PD, el O/E los
    delataría. Se publica solo si se cumplen."""
    grades = {
        (g.sample, g.segment, g.key): s.hidden for g, s in masked_groups(results.grades)
    }
    metrics = masked_metrics(results)
    return {
        c
        for c in results.checks
        if (
            grades[c.sample, c.segment, c.grade]
            if c.grade is not None
            else metrics[c.sample, c.segment][1].hidden
        )
    }


def verdict_table(results: Results) -> Table:
    header = (
        "condition",
        "sample",
        "segment",
        "measure",
        "grade",
        "value",
        "limit",
        "passed",
    )
    hidden = hidden_checks(results)
    rows = [
        (
            c.condition,
            c.sample,
            c.segment,
            c.measure,
            c.grade,
            None if c in hidden else _round(c.value),
            c.limit,
            str(c.passed).lower(),
        )
        for c in results.checks
    ]
    return Table(header, rows)


def tables(results: Results, config: Phase2Config) -> dict[str, Table]:
    found = {
        "metrics": metrics_table(results, config),
        "calibration_by_year": year_table(results, config),
        "calibration_by_grade": grade_table(results, config),
        "calibration_by_age": age_table(results),
    }
    if results.checks:
        found |= {
            "verdict": verdict_table(results),
            "csi": csi_table(results),
            "overlay": overlay_table(results),
            "strict_vs_main": strict_table(results),
        }
    return found


# --- Texto ----------------------------------------------------------------------------------------------------------


def rejected_by(checks: Sequence[Check]) -> tuple[str, ...]:
    return tuple(sorted({c.condition for c in checks if not c.passed}))


def verdict_text(checks: Sequence[Check]) -> str:
    if not checks:
        return "sin veredicto (modo dev)"
    failed = rejected_by(checks)
    return f"RECHAZADO ({', '.join(failed)})" if failed else "ACEPTADO"


def _number(value: float | None, digits: int = 2, scale: float = 1.0) -> str:
    return "-" if value is None else f"{scale * value:.{digits}f}"


def gini_text(m: Metric) -> str:
    """Gini con su intervalo, en %: `57.3 % [55.1, 59.4]`."""
    _, low, high = m.gini_ci
    return (
        f"{_number(m.gini, 1, 100)} % [{_number(low, 1, 100)}, {_number(high, 1, 100)}]"
    )


def a3_lines(results: Results, config: Phase2Config) -> list[str]:
    """El Gini de A3 con su intervalo, y si la distancia al límite es clara (decisión 64)."""
    limit = config.validation.min_gini_current
    lines = []
    for sample in (TEST, NORMAL):
        m = results.metrics.get((sample, "current"))
        if m is None:
            continue
        _, low, high = m.gini_ci
        if low is None:
            reading = "sin intervalo"
        elif low > limit or high < limit:
            reading = f"el {100 * limit:.0f} % queda fuera del intervalo: la distancia es clara"
        else:
            reading = f"el {100 * limit:.0f} % está dentro del intervalo: la distancia no se distingue del ruido"
        state = "cumple" if m.gini is not None and m.gini >= limit - 1e-12 else "NO cumple"  # fmt: skip
        lines.append(f"- {SAMPLE_LABELS[sample]}: {gini_text(m)}, {state}; {reading}.")
    return lines


def _analysis_plan(config: Phase2Config) -> list[str]:
    gap = config.validation.challenger_gap_pp
    return [
        (
            "**Limitación y plan de análisis (decisión 64, escrito antes de ver el resultado).** El modelo no llega al Gini "
            "mínimo en `current`. El umbral no se baja. El LightGBM se comparará con la scorecard en las mismas muestras:"
        ),
        "",
        (
            f"- si la supera en más de {gap:g} puntos, el límite está en la forma del modelo (interacciones, tramos, "
            "segmentación);"
        ),
        "- si la diferencia no se distingue de 0, apunta a la información disponible en el SFLLD;",
        "- entre medias, las dos cosas en parte.",
        "",
    ]


def _light_cell(value: str, colour: str | None) -> str:
    return value if colour is None else f"{value} ({colour})"


def _sample_table(
    results: Results, config: Phase2Config, wanted: Callable[[str], bool]
) -> Table:
    v = config.validation
    rows = []
    for (sample, segment), (m, s) in masked_metrics(results).items():
        if not wanted(sample):
            continue
        label = SAMPLE_LABELS.get(sample, sample.replace("_", " ").replace("oot", "OOT").replace("cv", "CV"))  # fmt: skip
        if s.hidden:
            rows.append((label, segment, *["-"] * 7))
            continue
        is_train = sample == TRAIN
        rows.append((
            label, segment, gini_text(m),
            "-" if is_train else _light_cell(_number(m.drop, 1), light(m.drop, v.gini_drop_pp)),
            _number(m.ks, 1, 100), _number(m.expected / m.rows, 2, 100), _number(m.defaults / m.rows, 2, 100),
            _light_cell(_number(m.oe), light(m.deviation, v.oe_abs_dev)),
            "-" if is_train or m.psi is None else _light_cell(_number(m.psi, 3), light(m.psi, v.psi)),
        ))  # fmt: skip
    header = (
        "muestra", "segmento", "Gini [IC 95 %]", "caída (pp)", "KS (%)", "PD media (%)", "tasa (%)", "O/E", "PSI",
    )  # fmt: skip
    return Table(header, rows)


def _evidence(results: Results, config: Phase2Config) -> list[str]:
    """Rojos que no bloquean (§7.3): calibración por año y cualquier medida en la moratoria."""
    v = config.validation
    lines = []
    for (sample, segment), (m, s) in masked_metrics(results).items():
        if s.hidden or sample in (TRAIN, TEST):
            continue
        name = f"`{sample}`, {SEGMENT_LABELS[segment]}"
        if light(m.deviation, v.oe_abs_dev) == RED:
            lines.append(f"- {name}: O/E {_number(m.oe)}.")
        if sample == MORATORIUM:
            if light(m.drop, v.gini_drop_pp) == RED:
                lines.append(f"- {name}: caída de Gini de {_number(m.drop, 1)} puntos.")
            if light(m.psi, v.psi) == RED:
                lines.append(f"- {name}: PSI {_number(m.psi, 3)}.")
    return lines or ["Ninguno."]


def _small_table(table: Table, columns: dict[str, str], keep=lambda row: True) -> Table:
    """Algunas columnas de una tabla publicada, con títulos en español."""
    index = {name: table.header.index(name) for name in columns}
    return Table(
        tuple(columns.values()),
        [tuple(r[i] for i in index.values()) for r in table.rows if keep(dict(zip(table.header, r, strict=True)))],
    )  # fmt: skip


def _percent(table: Table, *names: str) -> Table:
    position = [table.header.index(n) for n in names]
    rows = [
        tuple(100 * v if i in position and isinstance(v, float) else v for i, v in enumerate(r))
        for r in table.rows
    ]  # fmt: skip
    return Table(table.header, rows)


def markdown(results: Results, config: Phase2Config, names: dict[str, tuple[str, ...]]) -> str:  # fmt: skip
    """`names` son las variables de cada scorecard. Sigue el orden de un informe de validación (§8.4)."""
    v, mode = config.validation, config.sampling.mode
    dev = not results.checks
    found = tables(results, config)
    lines = [
        "# Informe de validación de las scorecards de PD",
        "",
        (f"Generado por `uv run python -m mortgage_stress_test.pd.validate --mode {mode}` (docs/SPEC_fase2.md §7). Cómo "
        "leer cada medida: `docs/validacion_pd.md`."),
        "",
        f"- Modo de muestreo: `{mode}`"
        + (": solo train y validación cruzada. El test in-time y el OOT no se han leído (decisión 65)." if dev else ""),
        (f"- Error estándar del Gini: bootstrap de préstamos, {v.bootstrap_replicates} réplicas, semilla "
        f"{v.bootstrap_seed}; intervalo al 95 % por percentiles (decisión 66). No mide la incertidumbre de haber elegido "
        "y estimado el modelo."),
        "",
        "## 1. Veredicto",
        "",
        f"**{verdict_text(results.checks)}**",
        "",
    ]  # fmt: skip
    if not dev:
        failed = [c for c in results.checks if not c.passed]
        hidden = hidden_checks(results)
        lines += [
            "Un rechazo es un resultado del análisis, no un error de ejecución (decisión 64).",
            "",
            *markdown_table(_verdict_summary(results.checks)),
        ]
        if failed:
            lines += ["Comprobaciones que no se cumplen:", ""]
            for c in failed:
                label = MEASURE_LABELS[c.measure]
                if c.grade is not None:
                    label += f", grado {c.grade}"
                value = "oculto (celda pequeña)" if c in hidden else _number(c.value, 3)
                lines.append(
                    f"- **{c.condition}**, {SAMPLE_LABELS[c.sample]}, {SEGMENT_LABELS[c.segment]}: {label} = {value} "
                    f"(límite {c.limit:g})."
                )
            lines.append("")
        lines += [
            (
                f"**A3: Gini mínimo del {100 * v.min_gini_current:.0f} % en `current`.** Decide el valor puntual; el intervalo "
                "dice si la distancia es clara."
            ),
            "",
            *a3_lines(results, config),
            "",
        ]
        if "A3" in rejected_by(results.checks):
            lines += _analysis_plan(config)
    lines += [
        (f"Semáforo (§7.2): caída de Gini ≤ {v.gini_drop_pp.green:g} pp verde, ≤ {v.gini_drop_pp.amber:g} ámbar; |O/E − 1| "
        f"≤ {v.oe_abs_dev.green:g} y ≤ {v.oe_abs_dev.amber:g}; PSI ≤ {v.psi.green:g} y ≤ {v.psi.amber:g}."),
        "",
        "## 2. Muestras",
        "",
        *markdown_table(
            _small_table(
                found["metrics"],
                {"sample": "muestra", "segment": "segmento", "rows": "filas", "loans": "préstamos", "defaults": "defaults"},
                lambda r: r["sample"] in SAMPLE_LABELS,
            )
        ),
        "Los defaults son filas: un mismo default marca hasta cuatro snapshots de su préstamo.",
        "",
        "## 3. Variables y modelo",
        "",
        *[f"- `{s}`: {', '.join(f'`{n}`' for n in names[s])}." for s in SEGMENTS],
        "",
        ("Filtros, tramos y contraste del LTV indexado con el ELTV: `binning_summary.md` y `features_summary_main.md`. "
        "Recorrido del forward, coeficientes, errores agrupados, VIF y puntos: `scorecard_summary.md`. Figuras: "
        "`woe_current.png` y `woe_delinquent.png`."),
        "",
        "## 4. Discriminación, calibración y estabilidad",
        "",
        *markdown_table(_sample_table(results, config, lambda s: s in SAMPLE_LABELS)),
        ("La caída se mide frente al train, que mezcla todos los años del desarrollo. Parte de la caída de un año suelto viene "
        "de esa diferencia."),
        "",
    ]  # fmt: skip
    if not dev:
        lines += [
            "**CSI por variable** (informativo; mismas bandas que el PSI):",
            "",
            *markdown_table(
                Table(
                    ("muestra", "segmento", "variable", "CSI"),
                    [(SAMPLE_LABELS[s], g, f"`{n}`", _number(x, 3)) for (s, g, n), x in results.csi.items()],
                )
            ),
        ]  # fmt: skip
    lines += [
        "## 5. Calibración por año",
        "",
        ("No se recalibra (decisión 49): la PD está anclada a la media del ciclo. **Debe** fallar por año; esa diferencia es lo "
        "que explicará el satélite de la Fase 3. En la CV, cada año se puntúa con un modelo ajustado solo con su pasado; "
        "las variables, en cambio, se eligieron con cinco de esos años, así que su Gini es algo optimista. Un fold no tiene "
        "PSI: sus grados salen de otro modelo y no se pueden comparar con los del train final."),
        "",
        *markdown_table(_sample_table(results, config, lambda s: s.rpartition("_")[2].isdigit())),
        "**Rojos que no bloquean** (§7.3):",
        "",
        *_evidence(results, config),
        "",
        "## 6. Calibración por grado",
        "",
        (f"Color solo con al menos {v.min_defaults_per_grade} defaults observados o esperados. Jeffreys es informativo: "
        "supone filas independientes. Cerca de 0, la PD se queda corta; cerca de 1, le sobra."),
        "",
    ]  # fmt: skip
    grade_columns = {
        "segment": "segmento", "grade": "grado", "rows": "filas", "defaults": "defaults",
        "mean_pd": "PD media (%)", "default_rate": "tasa (%)", "oe": "O/E", "light": "color", "jeffreys_p": "Jeffreys",
    }  # fmt: skip
    for sample in (TRAIN,) if dev else (TEST, NORMAL):
        lines += [f"### {SAMPLE_LABELS[sample]}", ""]
        own = _small_table(
            _percent(found["calibration_by_grade"], "mean_pd", "default_rate"),
            grade_columns,
            lambda r, sample=sample: r["sample"] == sample and r["segment"] != TOTAL,
        )
        lines += markdown_table(own)
    lines += [
        "## 7. O/E por antigüedad",
        "",
        (
            "Ninguna scorecard incluye la edad del préstamo. Si el O/E cambia con ella, el satélite de la Fase 3 podría "
            "atribuir a la macro lo que es seasoning. Es un indicio, no una prueba: la edad y el calendario van juntos."
        ),
        "",
        *markdown_table(_age_summary(results)),
    ]
    if not dev:
        lines += [
            "## 8. Overlay de la moratoria y variante `strict`",
            "",
            ("O/E del OOT moratoria con y sin forbearance. El de las filas en forbearance es el overlay: se documenta, no se "
            "aplica a la PD (§6.4). El otro separa el efecto de la moratoria del error general del periodo."),
            "",
            *markdown_table(
                _small_table(
                    _percent(found["overlay"], "default_rate"),
                    {
                        "segment": "segmento", "in_forbearance": "en forbearance", "rows": "filas",
                        "defaults": "defaults", "expected": "esperados", "default_rate": "tasa (%)", "oe": "O/E",
                    },
                )
            ),
            ("Tasa observada con `main` y con `strict` frente a la PD, por trimestre: `strict_vs_main.csv` y "
            "`strict_vs_main_oot.png`. El modelo no se reentrena con `strict` (decisión 51)."),
            "",
        ]  # fmt: skip
    lines += [
        "## 9. Retador" if not dev else "## 8. Retador",
        "",
        "Pendiente: el LightGBM se compara con la scorecard en la entrega siguiente (§5.2).",
        "",
        "## 10. Limitaciones" if not dev else "## 9. Limitaciones",
        "",
        "- El modelo es de media del ciclo: su nivel por año no es de fiar hasta la Fase 3.",
        "- El Gini de la CV es optimista y el del train mezcla 17 años (secciones 4 y 5).",
        "- El intervalo del Gini supone el modelo fijo; Jeffreys, filas independientes.",
        "- El resto, en SPEC_fase2 §9.",
        "",
    ]
    return "\n".join(lines)


def _verdict_summary(checks: Sequence[Check]) -> Table:
    titles = {
        "A1": "Sin rojos en el test in-time (Gini, O/E, PSI y O/E por grado)",
        "A2": "Sin rojos de Gini ni de PSI en el OOT normal",
        "A3": "Gini mínimo en `current`, en el test in-time y en el OOT normal",
    }
    rows = []
    for name, title in titles.items():
        own = [c for c in checks if c.condition == name]
        bad = sum(not c.passed for c in own)
        rows.append((name, title, str(len(own)), str(bad), "NO cumple" if bad else "cumple"))  # fmt: skip
    return Table(("condición", "qué exige", "comprobaciones", "no cumplidas", "resultado"), rows)  # fmt: skip


def _age_summary(results: Results) -> Table:
    """O/E por año de antigüedad, con una columna por muestra y segmento."""
    cells = {
        (g.sample, g.segment, g.key): None if s.hidden else g.oe
        for g, s in masked_groups(results.ages)
    }
    samples = [s for s in SAMPLE_LABELS if any(k[0] == s for k in cells)]
    columns = [(s, seg) for s in samples for seg in SEGMENTS]
    header = ("año de antigüedad", *(f"{SAMPLE_LABELS[s]}, {seg}" for s, seg in columns))  # fmt: skip
    rows = [
        (
            f"{AGE_TOP}+" if age == AGE_TOP else str(age),
            *(_number(cells.get((*c, age))) for c in columns),
        )
        for age in sorted({k[2] for k in cells})
    ]
    return Table(header, rows)


def summary(results: Results, config: Phase2Config, output_dir: Path) -> str:
    """Resumen para la terminal: solo agregados, y solo caracteres de cp1252 (consola de Windows)."""
    lines = [
        f"Validacion de las scorecards (modo {config.sampling.mode}) en {output_dir}",
        f"Veredicto: {verdict_text(results.checks)}",
    ]
    if results.checks:
        lines += [f"  A3 {line[2:]}" for line in a3_lines(results, config)]
    for (sample, segment), (m, s) in masked_metrics(results).items():
        if sample not in SAMPLE_LABELS or s.hidden:
            continue
        lines.append(
            f"  {SAMPLE_LABELS[sample]}, {segment}: Gini {gini_text(m)}, O/E {_number(m.oe)}, PSI {_number(m.psi, 3)}"
        )
    cv = [
        m.gini for (s, g), m in results.metrics.items()
        if s.startswith("cv_") and g == "current" and m.gini is not None
    ]  # fmt: skip
    if cv:
        lines.append(
            f"  CV, current: Gini medio de {len(cv)} folds {100 * sum(cv) / len(cv):.1f} %"
        )
    return "\n".join(lines)


# --- Figuras --------------------------------------------------------------------------------------------------------

CV_COLOR, OOT_COLOR = SERIES[0], SERIES[1]
GRADES = range(1, 13)
PD_COLOR, RATE_COLOR = SERIES[0], SERIES[1]


def _by_year(results: Results, segment: str, kind: str):
    """Años y medidas visibles de los folds (`cv`) o del OOT (`oot`); los ocultos se saltan."""
    points = []
    for (sample, seg), (m, s) in masked_metrics(results).items():
        prefix, _, year = sample.rpartition("_")
        if seg == segment and prefix == kind and year.isdigit() and not s.hidden:
            points.append((int(year), m))
    return sorted(points, key=lambda p: p[0])


def _year_axis(ax, results: Results) -> None:
    last = 2025 if results.checks else 2018
    ax.set_xticks(range(2006, last + 1, 3))
    ax.set_xlabel("año del snapshot")


def _shade_moratorium(ax) -> None:
    ax.axvspan(2018.5, 2021.5, color=NEUTRAL, alpha=0.12, linewidth=0)
    ax.annotate(
        "moratoria", xy=(2018.6, 0), xycoords=("data", "axes fraction"), xytext=(0, 4), textcoords="offset points",
        fontsize=7.5, color=TEXT_SECONDARY,
    )  # fmt: skip


def figure_gini(results: Results, config: Phase2Config, path: Path) -> None:
    plt = _pyplot()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    has_oot = bool(results.checks)
    for ax, segment in zip(axes, SEGMENTS, strict=True):
        for kind, color, label in (
            ("cv", CV_COLOR, "validación cruzada (fold de cada año)"),
            ("oot", OOT_COLOR, "fuera de tiempo (OOT)"),
        ):
            points = [(y, m) for y, m in _by_year(results, segment, kind) if m.gini is not None]  # fmt: skip
            if not points:
                continue
            years = [y for y, _ in points]
            ax.plot(years, [100 * m.gini for _, m in points], color=color, marker="o", markersize=5, label=label)  # fmt: skip
            low, high = (
                [100 * (m.gini if m.gini_ci[i] is None else m.gini_ci[i]) for _, m in points]
                for i in (1, 2)
            )  # fmt: skip
            ax.fill_between(years, low, high, color=color, alpha=0.18, linewidth=0)
        if has_oot:
            _shade_moratorium(ax)
        if segment == "current":
            limit = 100 * config.validation.min_gini_current
            ax.axhline(
                limit, color=TEXT_SECONDARY, linewidth=1, linestyle="--", label=f"mínimo de A3 ({limit:.0f} %)"
            )  # fmt: skip
        ax.set_title(f"Segmento {SEGMENT_LABELS[segment]}")
        _year_axis(ax, results)
    axes[0].set_ylabel("Gini (%)")
    axes[0].set_ylim(bottom=min(0, axes[0].get_ylim()[0]))
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncols=3, bbox_to_anchor=(0.5, 1.06))
    _note(fig, "Banda: intervalo al 95 % (bootstrap de préstamos). A3 se mide en el test in-time y en el OOT normal, no por año.")  # fmt: skip
    _save(fig, path)
    plt.close(fig)


def figure_years(results: Results, path: Path) -> None:
    plt = _pyplot()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for ax, segment in zip(axes, SEGMENTS, strict=True):
        for kind in ("cv", "oot"):  # sin unir la CV con el OOT: son modelos distintos
            points = _by_year(results, segment, kind)
            years = [y for y, _ in points]
            first = kind == "cv"
            ax.plot(years, [100 * m.expected / m.rows for _, m in points], color=PD_COLOR, marker="o", markersize=5,
                    label="PD media" if first else None)  # fmt: skip
            ax.plot(years, [100 * m.defaults / m.rows for _, m in points], color=RATE_COLOR, marker="o", markersize=5,
                    label="tasa de default observada" if first else None)  # fmt: skip
        ax.axvspan(2006.5, 2010.5, color=NEUTRAL, alpha=0.12, linewidth=0)
        ax.annotate("crisis", xy=(2006.6, 0), xycoords=("data", "axes fraction"), xytext=(0, 4),
                    textcoords="offset points", fontsize=7.5, color=TEXT_SECONDARY)  # fmt: skip
        if results.checks:
            _shade_moratorium(ax)
        ax.set_ylim(bottom=0)
        ax.set_title(f"Segmento {SEGMENT_LABELS[segment]}")
        _year_axis(ax, results)
    axes[0].set_ylabel("% de filas")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncols=2, bbox_to_anchor=(0.5, 1.06))
    _note(fig, "2005-2018: cada año con el modelo ajustado solo con su pasado. Desde 2019: scorecard final. Escalas verticales distintas."
          if results.checks else "Cada año, con el modelo ajustado solo con su pasado. Escalas verticales distintas.")  # fmt: skip
    _save(fig, path)
    plt.close(fig)


def _by_grade(results: Results, sample: str, segment: str) -> dict[int, Group]:
    return {
        g.key: g
        for g, s in masked_groups(results.grades)
        if (g.sample, g.segment) == (sample, segment) and not s.hidden
    }


def figure_grades(results: Results, path: Path) -> None:
    plt = _pyplot()
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), sharex=True, sharey=True)
    for row, segment in zip(axes, SEGMENTS, strict=True):
        for ax, sample in zip(row, (TEST, NORMAL), strict=True):
            groups = _by_grade(results, sample, segment)
            # Un grado oculto o vacío deja un hueco: la línea no lo atraviesa. Una tasa de 0 tampoco existe en escala
            # logarítmica.
            means = [
                100 * groups[g].expected / groups[g].rows if g in groups else math.nan
                for g in GRADES
            ]
            rates = [
                100 * groups[g].defaults / groups[g].rows
                if g in groups and groups[g].defaults
                else math.nan
                for g in GRADES
            ]
            ax.plot(
                GRADES,
                means,
                color=PD_COLOR,
                marker="o",
                markersize=5,
                label="PD media del grado",
            )
            ax.plot(
                GRADES,
                rates,
                color=RATE_COLOR,
                marker="o",
                markersize=5,
                label="tasa de default observada",
            )
            ax.set_yscale("log")
            ax.set_title(f"{SAMPLE_LABELS[sample]}, {SEGMENT_LABELS[segment]}")
        row[0].set_ylabel("% (escala logarítmica)")
    for ax in axes[1]:
        ax.set_xlabel("grado de la escala maestra (1 = menos riesgo)")
        ax.set_xticks(GRADES)
    axes[0][0].yaxis.set_major_formatter(lambda x, _: f"{x:g}")
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncols=2, bbox_to_anchor=(0.5, 0.97))
    _note(fig, "Huecos: grados sin filas, sin defaults o con menos de 10 préstamos.")
    _save(fig, path)
    plt.close(fig)


def figure_scores(results: Results, shares: dict, path: Path) -> None:
    plt = _pyplot()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for ax, segment in zip(axes, SEGMENTS, strict=True):
        for color, sample in zip(SERIES, SAMPLE_LABELS, strict=False):
            points = shares.get((sample, segment), {})
            ys = [100 * points[g] if g in points else math.nan for g in GRADES]
            ax.plot(
                GRADES,
                ys,
                color=color,
                marker="o",
                markersize=5,
                label=SAMPLE_LABELS[sample],
            )
        ax.set_ylim(bottom=0)
        ax.set_xticks(GRADES)
        ax.set_title(f"Segmento {SEGMENT_LABELS[segment]}")
        ax.set_xlabel("grado de la escala maestra (1 = menos riesgo)")
    axes[0].set_ylabel("% de las filas de la muestra")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncols=4, bbox_to_anchor=(0.5, 1.06))
    _note(
        fig,
        "El PSI mide cuánto se aleja cada distribución de la del train. Huecos: grados ocultos (menos de 10 préstamos) o vacíos.",
    )
    _save(fig, path)
    plt.close(fig)


def figure_woe(card: dict, path: Path) -> None:
    """WoE por tramo, del JSON publicado: los tramos ocultos quedan sin barra."""
    plt = _pyplot()
    variables = card["variables"]
    height = sum(len(v["bins"]) for v in variables)
    fig, axes = plt.subplots(
        len(variables), 1, figsize=(8, 0.3 * height + 0.7 * len(variables)), sharex=True, squeeze=False,
        gridspec_kw={"height_ratios": [len(v["bins"]) + 1 for v in variables], "hspace": 0.35},
    )  # fmt: skip
    for ax, variable in zip(axes[:, 0], variables, strict=True):
        bins = variable["bins"]
        values = [0.0 if b["woe"] is None else b["woe"] for b in bins]
        colors = [NEGATIVE if x >= 0 else POSITIVE for x in values]
        ax.barh(range(len(bins)), values, height=0.7, color=colors)
        ax.axvline(0, color=TEXT_SECONDARY, linewidth=1)
        for i, (x, b) in enumerate(zip(values, bins, strict=True)):
            text = "oculto" if b["woe"] is None else f"{x:.2f}"
            ax.annotate(text, xy=(x, i), xytext=(4 if x >= 0 else -4, 0), textcoords="offset points", va="center",
                        ha="left" if x >= 0 else "right", fontsize=7.5, color=TEXT)  # fmt: skip
        ax.set_yticks(range(len(bins)), [b["label"] for b in bins], fontsize=8)
        ax.invert_yaxis()
        ax.set_title(variable["name"])
        ax.grid(visible=False, axis="y")
        ax.grid(visible=True, axis="x", color=GRID)
    axes[0, 0].margins(x=0.12)
    axes[-1, 0].set_xlabel(
        "WoE (azul, tramo más seguro que la media; rojo, más arriesgado)"
    )
    _save(fig, path)
    plt.close(fig)


def figure_strict(results: Results, path: Path) -> None:
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(9, 4.2))
    rows = strict_table(results).rows
    days = [date.fromisoformat(r[0]) for r in rows]
    # strict debajo y más gruesa, main encima: donde coinciden se ven las dos (como en el EDA).
    for column, color, width, label in (
        (7, SERIES[1], 4.5, "tasa observada, strict"),
        (3, SERIES[0], 1.8, "tasa observada, main"),
        (4, SERIES[2], 1.8, "PD media, main"),
    ):
        ys = [math.nan if r[column] is None else 100 * r[column] for r in rows]
        ax.plot(days, ys, color=color, linewidth=width, label=label)
    ax.set_ylim(bottom=0)
    ax.set_title("Tasa de default con las dos definiciones y PD media, OOT")
    ax.set_ylabel("% de filas (total de la cartera)")
    ax.legend(loc="upper right")
    _note(fig, "Fecha = snapshot t; la ventana es t+1…t+12. strict cuenta como default la mora con ayuda.")  # fmt: skip
    _save(fig, path)
    plt.close(fig)


def grade_shares(results: Results) -> dict[tuple[str, str], dict[int, float]]:
    """Peso de cada grado visible en cada muestra, sobre todas sus filas."""
    shares: dict = {}
    for g, s in masked_groups(results.grades):
        if not s.hidden:
            total = results.metrics[g.sample, g.segment].rows
            shares.setdefault((g.sample, g.segment), {})[g.key] = g.rows / total
    return shares


def figures(
    results: Results, config: Phase2Config, published: dict[str, dict]
) -> dict[str, Callable[[Path], None]]:
    """Una función por figura, que recibe la ruta. `published` son los JSON publicados de las scorecards."""
    found: dict[str, Callable[[Path], None]] = {
        "gini_by_year.png": partial(figure_gini, results, config),
        "calibration_by_year.png": partial(figure_years, results),
        **{f"woe_{s}.png": partial(figure_woe, published[s]) for s in SEGMENTS},
    }
    if results.checks:
        found |= {
            "calibration_by_grade.png": partial(figure_grades, results),
            "score_distribution.png": partial(
                figure_scores, results, grade_shares(results)
            ),
            "strict_vs_main_oot.png": partial(figure_strict, results),
        }
    return found
