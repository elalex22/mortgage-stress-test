"""El informe del satélite y la figura del índice observado y ajustado (docs/SPEC_fase3.md §8.2).

Solo formatea lo que ya calculó `satellite.fit`: no estima ni lee nada. El informe no interpreta los resultados: la lectura
va en docs/decisions/0003-modelo-satelite.md, escrita después de verlos.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from mortgage_stress_test.data.eda import SERIES, _pyplot, _save
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.satellite.config import Phase3Config

SPECIFICATION_LABELS = {
    "main": "principal",
    "no_cohort": "sin cosecha",
    "cohort_pairs": "cosechas de dos en dos",
    "without_2021": "sin el resto de 2021",
    "window_t_t4": "ventana t a t+4",
    "window_t2_t2": "ventana t−2 a t+2",
    "lagged_index": "con el índice anterior",
    "differences": "en diferencias",
    "only_change": "paro: solo el cambio",
    "only_level": "paro: solo el nivel",
    "gdp_growth": "PIB en lugar del paro",
    "mortgage_rate_change": "con el tipo hipotecario",
    "bbb_spread": "con el diferencial BBB",
    "from_2013": "desde 2013-03",
    "no_price": "sin precio (repliegue, paso 2)",
    "strict": "definición estricta",
}
TERM_LABELS = {
    "const": "constante",
    "lagged_z": "índice anterior",
    "unemp_level": "paro, nivel",
    "unemp_change": "paro, cambio",
    "hpi_growth": "precio",
    "gdp_growth": "PIB",
    "mortgage_rate_change": "tipo hipotecario",
    "bbb_spread": "diferencial BBB",
}
CHECK_LABELS = {
    "sign_unemp_level": "signo del nivel del paro (> 0)",
    "sign_unemp_change": "signo del cambio del paro (> 0)",
    "best_interval_low": "el mejor límite inferior de los dos del paro (> 0)",
    "price_interval_low": "límite inferior del precio (≤ 0)",
    "blocks": "error fuera de bloque frente al de la media (menor)",
    "crisis_direction": "sin 2007-11: ẑ de 2008-09 frente a 2005-06 (mayor)",
    "crisis_rise": "subida ajustada en la crisis frente a la mínima (≥)",
    "adverse_minus_baseline": "mínimo de adverso − base (≥ 0)",
}
# Las que solo cambian la cosecha, juntas: cómo se reparte la tendencia entre cosecha y periodo.
COHORT_VIEWS = ("main", "no_cohort", "cohort_pairs")
RECENT_YEARS = (2022, 2023, 2024, 2025)

LIMITATIONS = (
    "**Una sola crisis.** La respuesta a la macro sale casi entera de 2007-2011, y un escenario peor extrapola.",
    "**Trimestres muy correlacionados:** los intervalos pueden quedarse cortos.",
    "**No queda periodo sin mirar:** la serie O/E se conocía al diseñar el satélite.",
    "**La restricción edad-periodo-cosecha es un supuesto** que los datos no pueden contrastar.",
    "**El nivel del paro es persistente:** riesgo de regresión espuria.",
    "**La etapa 2 ignora el error de la etapa 1.**",
    "**Dos índices de precios:** se estima con FHFA, más suave que un índice de compraventas, y los escenarios vienen en Z.1.",
    "**Series revisadas:** se usa la última publicación, no la que había en cada momento.",
    "**Paro de 2025T4** con solo dos meses, justo en el punto de partida.",
    "**Quien salió de una ayuda sigue en el índice,** sobre todo en mora en 2021-2022; las moras por desastre tampoco se separan.",
    "**El overlay sale de un solo episodio,** y el de las hipotecas al corriente, de muy pocos impagos.",
    "**Selección por prepago** sin separar del efecto cosecha.",
    "**La scorecard está rechazada** y no ve a los préstamos recién curados.",
    "**Juicio experto:** los 2/3 de la prueba de tamaño, la vida media del anclaje y los cortes de las cosechas.",
)


@dataclass(frozen=True, slots=True)
class ReportData:
    """Las mismas filas que van a los CSV."""

    coefficients: pl.DataFrame
    criteria: Sequence[dict]
    blocks: Sequence[dict]
    residuals: Sequence[dict]
    anchors: Sequence[dict]
    verdict: Sequence[dict]
    state: Sequence[dict]
    price_correlation: float


def _number(value: float) -> str:
    return f"{value:.3f}"


def _interval(value: float, low: float, high: float) -> str:
    return f"{value:.3f} [{low:.3f}; {high:.3f}]"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(row) + " |" for row in rows] + [""]


def _cells(coefficients: pl.DataFrame, segment: str) -> dict[tuple[str, str], str]:
    """`(especificación, término) → coeficiente [intervalo que decide]`."""
    return {
        (r["specification"], r["term"]): _interval(r["coefficient"], r["low"], r["high"])
        for r in coefficients.filter(pl.col("segment") == segment).iter_rows(named=True)
    }  # fmt: skip


def _verdict_section(data: ReportData) -> list[str]:
    lines = ["## 1. Veredicto", ""]
    lines += _table(
        ("segmento", "usa en la Fase 4", "paso", "estado"),
        [(v["segment"], f"`{v['specification']}`", str(v["step"]), v["status"]) for v in data.verdict],
    )  # fmt: skip
    lines += [
        (
            "`main` es el principal; `no_price`, el principal sin el precio; `fallback`, el repliegue: la senda del índice "
            "observada en 2007-2011, **sin modelo macro**. Un rechazo es un resultado, no un error (decisión 92)."
        ),
        "",
    ]
    if any(v["specification"] == "fallback" for v in data.verdict):
        lines += [
            (
                "**Cambio posterior a los resultados (P21, 2026-12-29; SPEC_fase3 §13).** La senda de repliegue prerregistrada "
                "arrancaba en el nivel de 2006T4, por debajo del base. La que aplica la Fase 4 le suma el salto con el nivel "
                "reciente, que se desvanece como en §7.3. `scenario_index.csv` publica las dos, con `specification = fallback`: "
                "`anchor = none`, la prerregistrada, y `anchor = decay`, la corregida (`used = true`). No cambia el veredicto, "
                "los criterios ni los coeficientes."
            ),
            "",
        ]
    return lines


def _criteria_section(data: ReportData) -> list[str]:
    lines = ["## 2. Criterios y pruebas de uso", ""]
    lines += _table(
        ("paso", "segmento", "criterio", "comprobación", "valor", "límite", "cumple"),
        [
            (str(c["step"]), c["segment"], c["criterion"], CHECK_LABELS[c["check"]], _number(c["value"]),
             _number(c["limit"]), "sí" if c["passed"] else "**no**")
            for c in data.criteria
        ],
    )  # fmt: skip
    lines += ["### Bloques fuera (U1)", ""]
    lines += _table(
        ("paso", "segmento", "bloque", "crisis", "error del modelo", "error de la media"),
        [
            (str(b["step"]), b["segment"], f"{b['block_start']:%Y-%m} a {b['block_end']:%Y-%m}",
             "sí" if b["crisis"] else "no", _number(b["model_error"]), _number(b["reference_error"]))
            for b in data.blocks
        ],
    )  # fmt: skip
    return lines


def _cohort_section(data: ReportData) -> list[str]:
    lines = [
        "## 3. Coeficientes: las tres especificaciones de cosecha",
        "",
        (
            "Coeficiente e intervalo al 95 % que decide (el más ancho entre Newey-West y el bootstrap). Edad, periodo y "
            "cosecha no se pueden separar sin un supuesto: comparar las tres columnas muestra cuánto depende de él."
        ),
        "",
    ]
    for segment in SEGMENTS:
        cells = _cells(data.coefficients, segment)
        terms = [t for t in TERM_LABELS if any((s, t) in cells for s in COHORT_VIEWS)]
        lines += [f"### {segment}", ""]
        lines += _table(
            ("término", *(SPECIFICATION_LABELS[s] for s in COHORT_VIEWS)),
            [(TERM_LABELS[t], *(cells.get((s, t), "—") for s in COHORT_VIEWS)) for t in terms],
        )  # fmt: skip
    return lines


def _sensitivity_section(data: ReportData) -> list[str]:
    lines = [
        "## 4. Sensibilidades",
        "",
        (
            "Se publican todas; ninguna puede sustituir al principal. La tabla completa, con todos los intervalos, está en "
            "`coefficients.csv`."
        ),
        "",
    ]
    fixed = ("unemp_level", "unemp_change", "hpi_growth")
    for segment in SEGMENTS:
        cells = _cells(data.coefficients, segment)
        own = data.coefficients.filter(pl.col("segment") == segment)
        size = dict(own.select("specification", "n").unique(maintain_order=True).iter_rows())  # fmt: skip
        rows = []
        for specification, label in SPECIFICATION_LABELS.items():
            if specification not in size:
                continue
            others = "; ".join(
                f"{TERM_LABELS[t]} {cells[specification, t]}"
                for t in TERM_LABELS
                if t != "const" and t not in fixed and (specification, t) in cells
            )  # fmt: skip
            rows.append((label, str(size[specification]), *(cells.get((specification, t), "—") for t in fixed), others or "—"))  # fmt: skip
        lines += [f"### {segment}", ""]
        lines += _table(("especificación", "n", *(TERM_LABELS[t] for t in fixed), "otros"), rows)  # fmt: skip
    return lines


def _recent_section(data: ReportData) -> list[str]:
    lines = [
        "## 5. Años recientes: residuos y residuo de partida",
        "",
        (
            "Residuo medio (`z − ẑ`) de cada año y `r0`, el residuo de 2024-09 a 2025-06 del que arranca la proyección. En la "
            "dinámica y en las diferencias el residuo es a un paso, partiendo del índice observado el trimestre anterior, y no "
            "se anclan: no son comparables con las demás. El detalle trimestral está en `residuals.csv`."
        ),
        "",
    ]
    anchors = {(a["specification"], a["segment"]): a["r0"] for a in data.anchors}
    for segment in SEGMENTS:
        own: dict[str, list[dict]] = {}
        for r in data.residuals:
            if r["segment"] == segment:
                own.setdefault(r["specification"], []).append(r)
        rows = []
        for specification, label in SPECIFICATION_LABELS.items():
            if specification not in own:
                continue
            means = []
            for year in RECENT_YEARS:
                found = [
                    r["residual"]
                    for r in own[specification]
                    if r["snapshot_date"].year == year
                ]
                means.append(_number(float(np.mean(found))) if found else "—")
            r0 = anchors.get((specification, segment))
            rows.append((label, *means, "—" if r0 is None else _number(r0)))
        lines += [f"### {segment}", ""]
        lines += _table(("especificación", "2022", "2023", "2024", "2025 (ene-jun)", "r0"), rows)  # fmt: skip
    return lines


def _excluded_section(data: ReportData) -> list[str]:
    lines = [
        "## 6. Trimestres excluidos (COVID)",
        "",
        (
            "No estiman nada. Su índice se calcula con la edad y la cosecha fijas y sin las filas en ayuda, así que la "
            "diferencia con lo predicho no recoge todo el efecto de las ayudas, y quienes no la pidieron son un grupo "
            "seleccionado."
        ),
        "",
    ]
    for segment in SEGMENTS:
        rows = [
            (f"{r['snapshot_date']:%Y-%m}", _number(r["z"]), _number(r["fitted"]), _number(r["residual"]))
            for r in data.residuals
            if r["segment"] == segment and r["specification"] == "main" and r["excluded"]
        ]  # fmt: skip
        lines += [f"### {segment}", ""]
        lines += _table(
            ("snapshot", "índice observado", "predicho", "diferencia"), rows
        )
    return lines


def _state_section(data: ReportData) -> list[str]:
    lines = [
        "## 7. Contraste por estado",
        "",
        (
            "Los mismos tres coeficientes estimados con las diferencias entre estados. Solo se mira si el signo y el tamaño "
            "se parecen: **no decide nada**. «Estado y trimestre» quita todo lo común al país. Intervalos agrupados por estado."
        ),
        "",
    ]
    national = _cells(data.coefficients, SEGMENTS[0]), _cells(data.coefficients, SEGMENTS[1])  # fmt: skip
    for segment, cells in zip(SEGMENTS, national, strict=True):
        found = {(r["term"], r["version"]): _interval(r["coefficient"], r["low"], r["high"]) for r in data.state if r["segment"] == segment}  # fmt: skip
        terms = [t for t in TERM_LABELS if (t, "state") in found]
        lines += [f"### {segment}", ""]
        lines += _table(
            ("término", "nacional", "por estado", "estado y trimestre"),
            [(TERM_LABELS[t], cells["main", t], found[t, "state"], found[t, "state_quarter"]) for t in terms],
        )  # fmt: skip
    return lines


def render(data: ReportData) -> str:
    """El informe en Markdown."""
    lines = [
        "# Informe del modelo satélite (Fase 3)",
        "",
        (
            "Generado por `uv run python -m mortgage_stress_test.satellite.fit` (docs/SPEC_fase3.md). No editar a mano. El "
            "porqué de cada decisión y la lectura de los resultados están en `docs/decisions/0003-modelo-satelite.md`."
        ),
        "",
        (
            "**La scorecard que hay debajo está RECHAZADA (A2 y A3) y congelada** (decisión 73). El satélite corrige el nivel "
            "de la PD según el ciclo, no el orden entre préstamos."
        ),
        "",
        (
            "`z` es el índice del ciclo: en logit, cuánto se desvían los impagos de lo que dice la scorecard una vez "
            "descontadas la antigüedad y la cosecha."
        ),
        "",
    ]
    for section in (
        _verdict_section, _criteria_section, _cohort_section, _sensitivity_section, _recent_section, _excluded_section,
        _state_section,
    ):  # fmt: skip
        lines += section(data)
    lines += [
        "## 8. Precios: FHFA frente a la Fed",
        "",
        (
            "Correlación del crecimiento del precio (`hpi_growth`) calculado con el índice de FHFA, con el que se estima, y con "
            "el Z.1 de la historia de la Fed, en el que vienen los escenarios, en los trimestres de la estimación: "
            f"**{data.price_correlation:.2f}**."
        ),
        "",
        "## 9. Figuras",
        "",
        "![Índice observado y ajustado, con la COVID sombreada](index_fit.png)",
        "",
        "![Efecto de la antigüedad](age_effects.png)",
        "",
        "![Índice por escenario](scenario_index.png)",
        "",
        "La última la genera `satellite.scenarios`, que se ejecuta después.",
        "",
        "## 10. Limitaciones",
        "",
        *(f"- {text}" for text in LIMITATIONS),
        "",
        "## 11. Qué hereda la Fase 4, y el examen pendiente",
        "",
        (
            "- El índice por escenario (`scenario_index.csv`, filas con `used = true`), los efectos de edad y cosecha "
            "(`age_cohort_effects_main.csv`), el overlay (`overlay.csv`), la traducción de precios (§7.1), la regla de los "
            "préstamos sin HPI (§7.5) y el veredicto de la sección 1."
        ),
        (
            "- **Examen prerregistrado** (decisión 84): con los snapshots desde 2026-06, cuando tengan 12 meses de "
            "rendimiento, el error del satélite tiene que ser menor que el de predecir la media del índice."
        ),
        "",
    ]
    return "\n".join(lines)


def index_fit_figure(
    config: Phase3Config,
    residuals: Sequence[dict],
    verdict: Sequence[dict],
    path: Path,
) -> None:
    """Índice observado y ajustado por segmento, con los trimestres excluidos sombreados."""
    plt = _pyplot()
    used = {v["segment"]: v["specification"] for v in verdict}
    period = config.index.excluded
    fig, axes = plt.subplots(len(SEGMENTS), 1, figsize=(8, 6.5), sharex=True)
    for ax, segment in zip(axes, SEGMENTS, strict=True):
        names = ["main"] + (["no_price"] if used[segment] == "no_price" else [])
        for number, name in enumerate(names):
            own = [
                r
                for r in residuals
                if r["segment"] == segment and r["specification"] == name
            ]
            days: list[date] = [r["snapshot_date"] for r in own]
            if number == 0:
                ax.plot(
                    days,
                    [r["z"] for r in own],
                    color="#444444",
                    linewidth=1.2,
                    label="Observado",
                )
            ax.plot(days, [r["fitted"] for r in own], color=SERIES[number], label=f"Ajustado, {SPECIFICATION_LABELS[name]}")  # fmt: skip
        ax.axvspan(
            period.start,
            period.end,
            color="#999999",
            alpha=0.2,
            label="Excluido (COVID)",
        )
        ax.axhline(0, linewidth=0.8, color="#888888")
        ax.set_title(segment)
        ax.set_ylabel("Índice (logit)")
    axes[0].legend(ncols=2)
    fig.suptitle("Índice del ciclo observado y ajustado con la macro")
    fig.tight_layout()
    _save(fig, path)
    plt.close(fig)
