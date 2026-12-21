"""Salidas del target que §7 no cubre caso a caso: calendario, enmascarado del embudo, Q9 y publicación todo o nada.

Los casos de la definición de default están en test_target.py. Aquí se comprueba lo que rodea a la tabla: que el
informe publicable no deje deducir recuentos pequeños y que un error Q9 no deje processed ni reports a medias.
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fixtures.interim import CONFIG, Workspace
from fixtures.sflld import make_loan
from fixtures.target import Book, case

from mortgage_stress_test.data import target
from mortgage_stress_test.data.disclosure import COMPLEMENTARY, SMALL
from mortgage_stress_test.data.quality import Issue
from mortgage_stress_test.data.target import (
    EXCLUSION_REASONS,
    PARQUET_NAME,
    CensoredDate,
    FunnelRow,
    check_modeling_table,
    funnel_tables,
    snapshot_dates,
    table_partition,
)

CONFIG_FILE = Path(__file__).parents[1] / "configs" / "phase1.yaml"


def with_frequency(frequency: str):
    return replace(CONFIG, target=replace(CONFIG.target, snapshot_frequency=frequency))


# --- Calendario -------------------------------------------------------------------------------------------------


def test_quarterly_calendar_starts_at_first_quarter_end():
    """Con datos desde mediados de trimestre, la primera fecha es el siguiente fin de trimestre."""
    calendar = snapshot_dates(CONFIG, date(2024, 4, 15))
    assert calendar.valid == (
        date(2024, 6, 1),
        date(2024, 9, 1),
        date(2024, 12, 1),
        date(2025, 3, 1),
        date(2025, 6, 1),
    )
    assert calendar.censored[0] == date(2025, 9, 1) and calendar.censored[-1] == date(
        2026, 6, 1
    )


def test_monthly_calendar_splits_at_horizon():
    calendar = snapshot_dates(with_frequency("monthly"), date(2025, 2, 1))
    assert calendar.valid == tuple(date(2025, m, 1) for m in range(2, 7))
    assert (
        len(calendar.censored) == 12
    )  # 2025-07 a 2026-06: les falta algún mes de ventana


# --- Enmascarado del embudo -------------------------------------------------------------------------------------


def funnel_row(**excluded: int) -> FunnelRow:
    counts = dict.fromkeys(EXCLUSION_REASONS, 0) | excluded
    return FunnelRow(date(2015, 3, 1), 100, counts, 100 - sum(counts.values()))


def test_funnel_masks_small_cells_and_their_complement():
    """3 HARP excluidos: `<10`. Con las candidatas publicadas, hace falta ocultar otra celda para que no se deduzca."""
    tables = funnel_tables([funnel_row(harp_excluded=3, prior_default=20)], [])
    [row] = tables["funnel"].rows
    shown = dict(
        zip(
            ("snapshot_date", "candidates", *EXCLUSION_REASONS, "final_rows"),
            row,
            strict=True,
        )
    )
    assert shown["snapshot_date"] == "2015-03-01"
    assert shown["candidates"] == 100
    assert shown["harp_excluded"] == SMALL
    assert (
        shown["prior_default"] == COMPLEMENTARY
    )  # la menor celda que, junto a la pequeña, suma 10 o más
    assert shown["final_rows"] == 77
    assert shown["before_first_payment"] == 0  # los ceros se muestran


def test_funnel_without_small_cells_is_published_as_is():
    tables = funnel_tables([funnel_row(prior_default=20)], [])
    assert tables["funnel"].column("prior_default") == [20]
    assert tables["funnel"].column("final_rows") == [80]


def test_censored_table_masks_small_counts():
    censored = [CensoredDate(date(2025, 9, 1), 5), CensoredDate(date(2025, 12, 1), 50)]
    table = funnel_tables([], censored)["censored"]
    assert table.header == ("snapshot_date", "reason", "candidates")
    assert table.rows == [
        ("2025-09-01", "incomplete_window", SMALL),
        ("2025-12-01", "incomplete_window", 50),
    ]


# --- Q9 ---------------------------------------------------------------------------------------------------------


def q9(rows: list[tuple], funnel: list[FunnelRow]) -> list[str]:
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE t (loan_id VARCHAR, snapshot_date DATE, default_12m TINYINT, prepaid_12m TINYINT)"
        )
        if rows:
            connection.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", rows)
        return [
            issue.message
            for issue in check_modeling_table(connection, connection.table("t"), funnel)
        ]


T = date(2015, 3, 1)


def test_q9_accepts_a_consistent_table():
    assert q9([("A", T, 0, 0), ("B", T, 1, 0)], [funnel_row(prior_default=98)]) == []


def test_q9_detects_duplicate_key():
    [message] = q9([("A", T, 0, 0), ("A", T, 0, 0)], [funnel_row(prior_default=98)])
    assert (
        message == "1 filas con clave repetida y 0 con clave nula"
    )  # recuentos, nunca el loan_id


def test_q9_detects_null_target():
    [message] = q9([("A", T, None, 0), ("B", T, 0, 0)], [funnel_row(prior_default=98)])
    assert "target nulo" in message


def test_q9_detects_unbalanced_funnel_and_row_mismatch():
    unbalanced = FunnelRow(T, 100, dict.fromkeys(EXCLUSION_REASONS, 0), 2)
    messages = q9([("A", T, 0, 0)], [unbalanced])
    assert any("no cuadra en 1 fechas (la primera, 2015-03)" in m for m in messages)
    assert any("la tabla tiene 1 filas y el embudo suma 2" in m for m in messages)


# --- Ventana pasada con huecos ----------------------------------------------------------------------------------


def test_past_window_is_measured_in_months_not_records(tmp_path):
    """t-11...t son meses de calendario, no los 12 registros anteriores (`RANGE`, no `ROWS`).

    Mora 2 en 2014-02 (t-13) y sin registro de 2014-06 a 2014-08. Si la ventana contara registros, los 12
    anteriores llegarían hasta 2014-01 y verían esa mora. Ningún caso de §7 tiene un hueco en el pasado, y sin este
    test cambiar `RANGE` por `ROWS` en la ventana de las variables pasaría desapercibido.
    """
    item = case("X01", {"2014-02": "2", "2014-06": "_*3"})
    book = Book(tmp_path, [item])
    try:
        row = book.row(item)
    finally:
        book.close()
    assert row["max_delinquency_12m"] == 0
    assert row["months_observed_12m"] == 9  # 12 meses menos los 3 sin registro


# --- Publicación todo o nada ------------------------------------------------------------------------------------


def args(root: Path, interim: Path) -> list[str]:
    return [
        "--variant", "main",
        "--config", str(CONFIG_FILE),
        "--interim-dir", str(interim),
        "--processed-dir", str(root / "processed"),
        "--report-dir", str(root / "reports"),
    ]  # fmt: skip


@pytest.mark.slow
def test_q9_error_leaves_processed_and_reports_untouched(tmp_path, monkeypatch, capsys):
    workspace = Workspace(tmp_path / "ws")
    workspace.write(
        make_loan(loan_id="F10Q1T000001"),
        make_loan({"2015-04": "1 2 3"}, loan_id="F10Q1T000002"),
    )
    assert workspace.ingest().errors == []
    assert target.main(args(tmp_path, workspace.interim)) == 0

    published = [
        table_partition(tmp_path / "processed", "main") / PARQUET_NAME,
        tmp_path / "reports" / "funnel_main.csv",
        tmp_path / "reports" / "censored_main.csv",
    ]
    before = {path: path.read_bytes() for path in published}

    monkeypatch.setattr(
        target, "check_modeling_table", lambda *_: [Issue("Q9", "error forzado")]
    )
    assert target.main(args(tmp_path, workspace.interim)) == 1
    assert {path: path.read_bytes() for path in published} == before
    assert "No se ha publicado nada" in capsys.readouterr().out
    # Ni staging ni temporales olvidados.
    assert sorted(p.name for p in (tmp_path / "processed").iterdir()) == [
        "modeling_table"
    ]
    assert sorted(p.name for p in (tmp_path / "reports").iterdir()) == [
        "censored_main.csv",
        "funnel_main.csv",
    ]


def test_main_without_interim_returns_2(tmp_path, capsys):
    assert target.main(args(tmp_path, tmp_path / "missing")) == 2
    assert "Error" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()
