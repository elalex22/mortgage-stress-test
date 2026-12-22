"""Peso de las ayudas en las filas en mora del OOT normal, por año (consulta puntual; solo agregados, no escribe nada).

    uv run python scripts/forbearance_in_delinquent_oot.py

Sirve para contrastar una hipótesis (docs/decisions/0002-modelo-pd.md, "Lectura de la validación"): el PSI rojo del segmento
en mora viene de la cola de las moratorias de la COVID. Cada fila va a un solo grupo:

- **en ayuda**: `in_forbearance` en el snapshot;
- **eximido**: fuera de forbearance en el snapshot, pero está en `main` y no en `strict`. Es un préstamo que llegó a 90 días de
  mora en un mes eximido (forbearance o desastre) y que en `strict` ya habría salido por default;
- **resto**: los demás.

Dentro de cada grupo se da el porcentaje con 2 o más meses de mora, el corte de `delinquency_months` en la scorecard: es la
vía por la que las ayudas moverían la distribución por grados. Se compara con el del train.

El OOT normal empieza en 2021-06, así que 2021 solo tiene tres snapshots. El PSI publicado de 2021 incluye además 2021-03,
que es de la moratoria.

**Supresión.** Cada año es una fila de seis celdas (grupo x mora) cuyo total ya está publicado: las de menos de 10 préstamos
salen como `<10` y se oculta (`*`) alguna más si hace falta para que no se despejen restando (`mask_row`, SPEC §5.3). Un
porcentaje solo se da si se ven todas sus celdas. No se imprimen totales por grupo, que permitirían restar entre años.
"""

import argparse
import csv
from pathlib import Path

import duckdb

from mortgage_stress_test.data.disclosure import Cell, mask_row
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.sampling import sampled_sql

GROUPS = ("en ayuda", "eximido", "resto")
BUCKETS = ("mora 1", "mora 2+")
KEY = "loan_id, snapshot_date"


def published_metrics(path: Path) -> dict[str, dict[str, str]]:
    """Filas de `metrics.csv` de la scorecard en el segmento en mora, por muestra. El fichero tiene también las del
    retador, con su propio PSI."""
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {
            r["sample"]: r
            for r in csv.DictReader(f)
            if (r["model"], r["segment"]) == ("scorecard", "delinquent")
        }


def expected_rows(published: dict[str, dict[str, str]]) -> dict[int, int]:
    """Filas publicadas por año del OOT normal. Las de 2021 salen restando: `oot_2021` incluye 2021-03."""
    try:
        years = {y: int(published[f"oot_{y}"]["rows"]) for y in range(2022, 2026)}
        normal = int(published["oot_normal"]["rows"])
    except (KeyError, ValueError):
        return {}
    return {2021: normal - sum(years.values()), **years}


def share(shown: dict[str, int | str], part: list[str], whole: list[str]) -> str:
    """Porcentaje de `part` sobre `whole`, solo si se ven todas sus celdas."""
    if any(isinstance(shown[name], str) for name in {*part, *whole}):
        return "-"
    total = sum(shown[name] for name in whole)
    return f"{100 * sum(shown[name] for name in part) / total:.1f}" if total else "-"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    args = parser.parse_args()

    config = load_phase2_config(args.config)
    source, strict = (
        f"read_parquet({literal(args.processed_dir / 'features' / f'variant={v}' / 'data.parquet')})"
        for v in ("main", "strict")
    )
    rows_sql = f"""
        SELECT loan_id, snapshot_date, delinquency_months, split,
               coalesce(in_forbearance, false) AS helped
        FROM ({sampled_sql(config, source)})
        WHERE segment = 'delinquent' AND default_12m IS NOT NULL
          AND split IN ('train', 'oot_normal')
    """
    with duckdb.connect() as connection:
        found = connection.execute(f"""
            WITH chosen AS ({rows_sql}), oot AS (SELECT * FROM chosen WHERE split = 'oot_normal'),
            only_main AS (SELECT {KEY} FROM oot ANTI JOIN {strict} AS s USING ({KEY}))
            SELECT year(snapshot_date) AS year,
                   CASE WHEN helped THEN 'en ayuda' WHEN o.loan_id IS NOT NULL THEN 'eximido' ELSE 'resto' END AS grp,
                   CASE WHEN delinquency_months >= 2 THEN 'mora 2+' ELSE 'mora 1' END AS bucket,
                   count(*) AS n_rows, count(DISTINCT oot.loan_id) AS loans
            FROM oot LEFT JOIN only_main AS o USING ({KEY})
            GROUP BY ALL
        """).fetchall()
        reference = connection.execute(
            f"SELECT 100 * avg((delinquency_months >= 2)::INT) FROM ({rows_sql}) WHERE split = 'train'"
        ).fetchone()[0]
    if not found:
        print("No hay filas en mora en el OOT normal.")
        return

    published = published_metrics(args.report_dir / "metrics.csv")
    expected = expected_rows(published)
    names = [f"{g}, {b}" for g in GROUPS for b in BUCKETS]
    print("Segmento en mora, OOT normal (2021-06 a 2025-06), variante main")
    print("\nFilas por grupo y meses de mora")
    print(f"{'ano':<6}{'filas':>8}" + "".join(f"{n:>19}" for n in names))
    lines, notes = [], []
    for year in sorted({r[0] for r in found}):
        cells = dict.fromkeys(names, Cell())
        for y, group, bucket, n, loans in found:
            if y == year:
                cells[f"{group}, {bucket}"] = Cell(n, loans)
        total = sum(cells.values(), Cell())
        shown = mask_row(cells, total)
        size = "<10" if total.is_small else total.value
        print(f"{year:<6}{size!s:>8}" + "".join(f"{shown[n]!s:>19}" for n in names))
        if expected and expected.get(year) != total.value:
            notes.append(
                f"AVISO: {year} no coincide con las filas publicadas ({expected.get(year)})"
            )
        of = {g: [f"{g}, {b}" for b in BUCKETS] for g in GROUPS}
        psi = published.get(f"oot_{year}", {}).get("psi")
        psi = f"{float(psi):.3f}" if psi else "-"
        values = [
            *(share(shown, of[g], names) for g in GROUPS),
            *(share(shown, of[g][1:], of[g]) for g in GROUPS),
            share(shown, [of[g][1] for g in GROUPS], names),
        ]
        psi_text = psi + (" (a)" if year == 2021 and psi != "-" else "")
        lines.append(
            f"{year:<6}" + "".join(f"{v:>12}" for v in values) + f"{psi_text:>12}"
        )

    print("\n% de las filas del ano (3 columnas) y % con mora 2+ dentro de cada grupo")
    header = (*GROUPS, *(f"2+ {g}" for g in GROUPS), "2+ todas", "PSI")
    print(f"{'ano':<6}" + "".join(f"{h:>12}" for h in header))
    print("\n".join(lines))
    print(f"\nReferencia: en el train, el {reference:.1f} % tiene mora 2+.")
    print("(a) El PSI publicado de 2021 incluye 2021-03, que es de la moratoria.")
    if expected and not notes:
        notes.append("Las filas de cada ano coinciden con las publicadas.")
    print("\n".join(notes or ["Sin metricas publicadas con las que comparar."]))


if __name__ == "__main__":
    main()
