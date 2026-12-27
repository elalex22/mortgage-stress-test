"""Lo que aporta el historial de mora (B − C) por año, en `current` (consulta puntual; no escribe nada).

    uv run python scripts/history_value_by_year.py

Solo lee dos ficheros ya publicados, `model_comparison.csv` y `metrics.csv`: ni la tabla de variables ni los modelos.

Sirve para mirar una hipótesis (docs/decisions/0002-modelo-pd.md, "Lectura del retador"): que el historial vale más desde 2020
por los préstamos curados tras las moratorias. Con estos datos se puede debilitar, pero no confirmar: no dicen qué préstamos
pasaron por una ayuda.

**Cómo leer los años.** De 2005 a 2018, cada año lo puntúan un B y un C reajustados solo con su pasado. Desde 2019, los
definitivos, ajustados con 2002-2018. El salto entre 2018 y 2019 mezcla el año con ese cambio de modelo.
"""

import argparse
import csv
from pathlib import Path

NOTES = {2019: "solo diciembre", 2021: "incluye marzo, de la moratoria", 2025: "hasta junio"}  # fmt: skip


def read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return [r for r in csv.DictReader(f) if r["segment"] == "current"]


def number(text: str, scale: float = 1, sign: str = "") -> str:
    """Una celda oculta en el fichero publicado sigue oculta."""
    try:
        return f"{scale * float(text):{sign}.1f}"
    except ValueError:
        return text or "-"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    folder = parser.parse_args().report_dir
    ginis = {(r["model"], r["sample"]): r for r in read(folder / "metrics.csv")}

    print("| año | modelo | B - C (pp) | IC 95 % | Gini B | Gini C | defaults | nota |")
    print("|---|---|---|---|---|---|---|---|")
    for r in read(folder / "model_comparison.csv"):
        kind, _, year = r["sample"].rpartition("_")
        if r["contrast"] != "B-C" or not year.isdigit():
            continue
        b, c = (ginis[m, r["sample"]] for m in ("lgbm_b", "lgbm_c"))
        cells = (
            year,
            "reajustado" if kind == "cv" else "definitivo",
            number(r["gini_diff_pp"], sign="+"),
            f"[{number(r['ci_low'], sign='+')}, {number(r['ci_high'], sign='+')}]",
            number(b["gini"], 100),
            number(c["gini"], 100),
            b["defaults"],
            NOTES.get(int(year), ""),
        )
        print(f"| {' | '.join(cells)} |")


if __name__ == "__main__":
    main()
