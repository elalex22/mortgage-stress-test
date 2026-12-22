"""Composición por estado del tramo Missing de `ltv_indexed` (consulta puntual; solo agregados, no escribe nada).

    uv run python scripts/ltv_missing_by_state.py [--segment current]

Usa las mismas filas con las que se ajustó la scorecard: train del desarrollo, según `sampling.mode` del YAML. Por eso
los totales deben coincidir con la fila Missing de `reports/pd_model/binning_{segment}.csv`; el script lo comprueba.

**Supresión.** Un estado con menos de 10 préstamos sale como `<10`. Como el total ya está publicado, se oculta además
(`*`) algún otro estado cuando hace falta para que la celda no se pueda despejar restando (`mask_row`, SPEC §5.3). Los
defaults se enmascaran con los préstamos distintos con default. Los estados ocultos van al final y por orden
alfabético, para que su posición no revele su tamaño.
"""

import argparse
import csv
from pathlib import Path

import duckdb

from mortgage_stress_test.data.disclosure import Cell, mask_row
from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.sampling import sampled_sql
from mortgage_stress_test.pd.train import SEGMENTS


def published_total(path: Path) -> tuple[int, int] | None:
    """Filas y préstamos de la fila Missing publicada, si está visible."""
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            missing = row["variable"] == "ltv_indexed" and row["bin_kind"] == "missing"
            if missing and row["rows"].isdigit() and row["loans"].isdigit():
                return int(row["rows"]), int(row["loans"])
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--segment", choices=SEGMENTS, default="current")
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/pd_model"))
    args = parser.parse_args()

    config = load_phase2_config(args.config)
    table = args.processed_dir / "features" / "variant=main" / "data.parquet"
    source = f"read_parquet({literal(table)})"
    query = f"""
        SELECT coalesce(property_state, '(nulo)') AS state,
               count(*) AS n_rows,
               count(DISTINCT loan_id) AS loans,
               count(*) FILTER (WHERE default_12m) AS defaults,
               count(DISTINCT loan_id) FILTER (WHERE default_12m) AS default_loans
        FROM ({sampled_sql(config, source)})
        WHERE split = 'train' AND segment = {literal(args.segment)}
          AND default_12m IS NOT NULL AND ltv_indexed IS NULL
        GROUP BY 1
    """
    with duckdb.connect() as connection:
        found = connection.execute(query).fetchall()
    if not found:
        print("No hay filas con ltv_indexed nulo.")
        return

    rows = {state: Cell(n, loans) for state, n, loans, _, _ in found}
    events = {state: Cell(n, loans) for state, _, _, n, loans in found}
    total_rows = sum(rows.values(), Cell())
    total_events = sum(events.values(), Cell())
    shown_rows = mask_row(rows, total_rows)
    shown_events = mask_row(events, total_events)

    def is_hidden(state: str) -> bool:
        return isinstance(shown_rows[state], str)

    order = sorted(
        rows, key=lambda s: (is_hidden(s), 0 if is_hidden(s) else -rows[s].value, s)
    )
    with_index = set(config.features.classified_states)
    print(f"ltv_indexed nulo, segmento {args.segment}, modo {config.sampling.mode}")
    print(
        f"{'estado':<8}{'HPI':<12}{'filas':>9}{'% filas':>9}{'prestamos':>11}{'defaults':>10}{'tasa %':>8}"
    )
    for state in order:
        r, e = shown_rows[state], shown_events[state]
        hidden = isinstance(r, str)
        # Los préstamos llevan la misma marca que las filas: publicarlos desharía la supresión.
        loans = r if hidden else rows[state].loans
        share = "" if hidden else f"{100 * r / total_rows.value:.1f}"
        rate = "" if hidden or isinstance(e, str) else f"{100 * e / r:.2f}"
        index = "con indice" if state in with_index else "sin indice"
        print(f"{state:<8}{index:<12}{r!s:>9}{share:>9}{loans!s:>11}{e!s:>10}{rate:>8}")
    defaults = "<10" if total_events.is_small else total_events.value
    if total_rows.is_small:
        print("Total: <10 prestamos")
        return
    print(
        f"Total: {total_rows.value} filas, {total_rows.loans} prestamos, {defaults} defaults"
    )
    expected = published_total(args.report_dir / f"binning_{args.segment}.csv")
    if expected is None:
        print("Sin fila Missing publicada con la que comparar.")
    elif expected == (total_rows.value, total_rows.loans):
        print("Coincide con el tramo Missing publicado.")
    else:
        print(
            f"AVISO: no coincide con el tramo Missing publicado (filas, prestamos) = {expected}"
        )


if __name__ == "__main__":
    main()
