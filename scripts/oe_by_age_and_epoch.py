"""O/E de `current` por antigüedad y época (consulta puntual; solo agregados, no escribe nada).

    uv run python scripts/oe_by_age_and_epoch.py [--variant main]

Contrasta las dos hipótesis de la decisión 73 (docs/decisions/0002-modelo-pd.md, "Lectura de la serie O/E") con las celdas de
`data/processed/oe_cells/`, que ya están agregadas.

**Tabla 1: O/E por época.** Incluye el cociente del año 0: su O/E entre el del resto de `current`. Es la medida E0 del
prerregistro de la v2. Los cortes: antes de la crisis, hasta 2006; crisis, de 2007 a 2011 (los años con O/E de `current` de 1 o
más en `oe_by_quarter_main.csv`); después, hasta 2018; y los periodos de configs/ desde 2019.

**Tabla 2: curva de edad del desarrollo, sin ajustar y ajustada por trimestre.** El ajuste separa dos efectos:

    defaults = esperados x efecto de la edad x efecto del trimestre

Se alternan los dos hasta que no cambian, que es la solución de máxima verosimilitud de un modelo de Poisson. Así se comparan
préstamos de distinta edad DENTRO de un mismo trimestre, y una crisis que coincide con una edad no parece antigüedad.

**Reglas de lectura, escritas antes de ejecutarla con datos reales:**

1. "El año 0 es seasoning y aparece en todas las épocas".
   - Apoyada: cociente del año 0 menor que 0,80 en todas las épocas.
   - En parte: lo es en las tres del desarrollo, pero no en alguna posterior.
   - No apoyada: falla en alguna del desarrollo.
2. "Los años 2 a 6 están confundidos con la crisis". Se mira la subida del O/E del año 1 a los años 2-6.
   - Apoyada: el ajuste quita al menos la mitad de la subida.
   - En parte: quita entre un cuarto y la mitad.
   - No apoyada: quita menos de un cuarto.
3. Una época con menos de 30 defaults en el año 0 no decide.

**Límites.** En un mismo trimestre, la edad y la cosecha son lo mismo: lo que quede tras ajustar puede ser de cualquiera de las
dos. Los umbrales son convenciones, y los snapshots se solapan (un default puede contar en cuatro).

**Supresión.** En cada época, los grupos con menos de 10 defaults salen como `<10` y se oculta (`*`) alguno más si hace falta
para que no se despejen restando (`mask_row`, SPEC §5.3).
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from mortgage_stress_test.data.disclosure import Cell, mask_row
from mortgage_stress_test.data.target import PARQUET_NAME, VARIANTS
from mortgage_stress_test.pd.config import Phase2Config, load_phase2_config
from mortgage_stress_test.pd.score import CELLS

DEVELOPMENT = ("antes", "crisis", "despues")
AGE_GROUPS = {"0": (0, 0), "1": (1, 1), "2-6": (2, 6), "7+": (7, 10)}
CRISIS = (date(2007, 3, 1), date(2011, 12, 1))
MAX_RATIO = 0.80
MIN_DEFAULTS = 30
HALF, QUARTER = 0.50, 0.25
TOLERANCE = 1e-12
DIGITS = 9  # para comparar con los umbrales sin el ruido de la coma flotante


@dataclass(frozen=True, slots=True)
class Curve:
    raw: float
    adjusted: float


@dataclass(frozen=True, slots=True)
class Reading:
    title: str
    detail: str


def epochs(config: Phase2Config) -> dict[str, tuple[date, date]]:
    """Primer y último snapshot de cada época, sin huecos ni solapes desde el inicio del desarrollo."""
    p = config.periods
    return {
        "antes": (p.development.start, date(2006, 12, 1)),
        "crisis": CRISIS,
        "despues": (date(2012, 3, 1), p.development.end),
        "separacion": (date(2019, 3, 1), date(2019, 9, 1)),
        "OOT moratoria": (p.oot_moratorium.start, p.oot_moratorium.end),
        "OOT normal": (p.oot_normal.start, p.oot_normal.end),
    }


def _between(cells: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    return cells.filter(pl.col("snapshot_date").is_between(start, end))


def _ages(low: int, high: int) -> pl.Expr:
    return pl.col("age_year").is_between(low, high)


def period_effects(cells: pl.DataFrame) -> pl.DataFrame:
    """Las celdas por trimestre y edad, con `adjusted`: los esperados multiplicados por el efecto de su trimestre."""
    table = cells.group_by("snapshot_date", "age_year").agg(
        pl.col("defaults", "expected").sum()
    )
    shape = (table["snapshot_date"].n_unique(), int(table["age_year"].max()) + 1)
    row = (table["snapshot_date"].rank("dense") - 1).to_numpy().astype(int)
    column = table["age_year"].to_numpy()
    defaults, expected = np.zeros(shape), np.zeros(shape)
    defaults[row, column] = table["defaults"].to_numpy()
    expected[row, column] = table["expected"].to_numpy()

    def ratio(top, bottom):
        return np.divide(top, bottom, out=np.zeros_like(top), where=bottom > 0)

    period = np.ones(shape[0])
    for _ in range(10_000):
        age = ratio(defaults.sum(axis=0), period @ expected)
        new = ratio(defaults.sum(axis=1), expected @ age)
        # Los dos efectos solo se conocen salvo una constante: se fija para que los esperados sumen lo mismo.
        new *= expected.sum() / (new @ expected).sum()
        change = np.abs(new - period).max()
        period = new
        if change < TOLERANCE:
            break
    return table.with_columns(adjusted=pl.Series(expected[row, column] * period[row]))


def age_curves(cells: pl.DataFrame) -> dict[str, Curve]:
    """O/E de cada grupo de edad en el desarrollo, sin ajustar y ajustado por trimestre."""
    table = period_effects(cells)
    curves = {}
    for name, (low, high) in AGE_GROUPS.items():
        own = table.filter(_ages(low, high))
        defaults = own["defaults"].sum()
        curves[name] = Curve(
            defaults / own["expected"].sum(), defaults / own["adjusted"].sum()
        )
    return curves


# --- Reglas de lectura ----------------------------------------------------------------------------------------------


def read_first_year(ratios: Mapping[str, tuple[float, int]]) -> Reading:
    """`ratios` tiene el cociente del año 0 y sus defaults por época."""
    failed = [
        name
        for name, (ratio, defaults) in ratios.items()
        if defaults >= MIN_DEFAULTS and round(ratio, DIGITS) >= MAX_RATIO
    ]
    silent = [name for name, (_, n) in ratios.items() if n < MIN_DEFAULTS]
    detail = f"cociente >= {MAX_RATIO:.2f} en: {', '.join(failed) or 'ninguna época'}"
    if silent:
        detail += f"; no deciden por tener menos de {MIN_DEFAULTS} defaults: {', '.join(silent)}"  # fmt: skip
    if not failed:
        return Reading("apoyada", detail)
    in_development = any(name in DEVELOPMENT for name in failed)
    return Reading("no apoyada" if in_development else "en parte", detail)


def read_middle_years(curves: Mapping[str, Curve]) -> Reading:
    raw = curves["2-6"].raw / curves["1"].raw - 1
    adjusted = curves["2-6"].adjusted / curves["1"].adjusted - 1
    if raw <= 0:
        return Reading("sin lectura", "el O/E no sube del año 1 a los años 2-6")
    removed = round(1 - adjusted / raw, DIGITS)
    # A entero antes de escribirlo: con `:.0f`, un -0,3 saldría como "-0".
    before, after, share = (round(100 * v) for v in (raw, adjusted, removed))
    detail = f"subida del {before} % sin ajustar y del {after} % ajustada: el ajuste quita el {share} %"
    title = "apoyada" if removed >= HALF else "en parte" if removed >= QUARTER else "no apoyada"  # fmt: skip
    return Reading(title, detail)


# --- Tablas ---------------------------------------------------------------------------------------------------------


def epoch_lines(
    cells: pl.DataFrame, config: Phase2Config
) -> tuple[list[str], dict[str, tuple[float, int]]]:
    header = f"{'epoca':<15}" + "".join(f"{'def. ' + g:>10}" for g in AGE_GROUPS)
    header += "".join(f"{'O/E ' + g:>9}" for g in AGE_GROUPS) + f"{'año 0/resto':>13}"
    lines, ratios = [header], {}
    for name, (start, end) in epochs(config).items():
        own = _between(cells, start, end)
        if own.is_empty():
            continue
        sums = {
            g: own.filter(_ages(*limits)).select(pl.col("defaults", "expected").sum()).row(0)
            for g, limits in AGE_GROUPS.items()
        }  # fmt: skip
        counts = {g: Cell(d, d) for g, (d, _) in sums.items()}
        shown = mask_row(counts, sum(counts.values(), Cell()))
        line = f"{name:<15}" + "".join(f"{shown[g]!s:>10}" for g in AGE_GROUPS)
        for g, (defaults, expected) in sums.items():
            visible = not isinstance(shown[g], str) and expected > 0
            line += f"{defaults / expected if visible else '-':>9{'.2f' if visible else ''}}"
        rest = [v for g, v in sums.items() if g != "0"]
        rest_oe = sum(d for d, _ in rest) / sum(e for _, e in rest)
        defaults, expected = sums["0"]
        if expected > 0 and rest_oe > 0:
            ratios[name] = (defaults / expected / rest_oe, defaults)
        hidden = any(isinstance(v, str) for v in shown.values()) or name not in ratios
        line += f"{'-' if hidden else format(ratios[name][0], '.2f'):>13}"
        lines.append(line)
    return lines, ratios


def curve_lines(curves: Mapping[str, Curve]) -> list[str]:
    lines = [f"{'edad':<8}{'sin ajustar':>13}{'ajustada':>11}{'/ año 1':>10}{'aj. / año 1':>13}"]  # fmt: skip
    one = curves["1"]
    lines += [
        f"{g:<8}{c.raw:>13.2f}{c.adjusted:>11.2f}{c.raw / one.raw:>10.2f}{c.adjusted / one.adjusted:>13.2f}"
        for g, c in curves.items()
    ]
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variant", choices=VARIANTS, default="main")
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    args = parser.parse_args(argv)

    config = load_phase2_config(args.config)
    path = args.processed_dir / CELLS / f"variant={args.variant}" / PARQUET_NAME
    if not path.exists():
        print(f"Error: no existe {path}. Ejecuta antes `uv run python -m mortgage_stress_test.pd.score --variant {args.variant}`", file=sys.stderr)  # fmt: skip
        return 2
    cells = pl.read_parquet(path, hive_partitioning=False).filter(
        pl.col("segment") == "current"
    )
    lines, ratios = epoch_lines(cells, config)
    development = config.periods.development
    curves = age_curves(_between(cells, development.start, development.end))
    first, middle = read_first_year(ratios), read_middle_years(curves)
    print(f"Segmento current, variante {args.variant}, todos los préstamos")
    print("\n1. Defaults y O/E por época y año de antigüedad")
    print("\n".join(lines))
    print("\n2. Curva de edad del desarrollo, sin ajustar y ajustada por trimestre")
    print("\n".join(curve_lines(curves)))
    print("\nLectura con las reglas fijadas antes de ejecutar")
    print(f"- Año 0: {first.title} ({first.detail}).")
    print(f"- Años 2 a 6: {middle.title} ({middle.detail}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
