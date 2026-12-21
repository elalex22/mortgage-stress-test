"""Tests del informe de calidad: controles W2-W10, distribuciones, supresión y ausencia de identificadores.

La ingesta es lo más lento, así que los escenarios se comparten: cada vintage del conjunto `defects` tiene un solo
defecto y el resto de vintages sirve de contraste.
"""

import re
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from fixtures.interim import CONFIG, Workspace
from fixtures.sflld import SyntheticLoan, make_loan

from mortgage_stress_test.data.disclosure import COMPLEMENTARY, SMALL, Cell
from mortgage_stress_test.data.quality_report import (
    NOT_EVALUABLE,
    OK,
    WARNING,
    Counts,
    QualityReport,
    _controls_table,
    _coverage_start_rows,
    build_report,
    collect_counts,
    main,
    report_from_counts,
    write_report,
)

REPO_CONFIG = Path(__file__).parents[1] / "configs" / "phase1.yaml"

# Las dos preparaciones lentas (una ingesta sintética cada una). tests/conftest.py marca como slow todo test que las
# use, también a través de `counts` y `report`.
SLOW_FIXTURES = {"defects", "small"}


def loans(vintage: int, count: int, path=None, start: int = 0, **kwargs):
    """`count` préstamos iguales, con datos desde 2025-11 salvo que se indique otra cosa."""
    kwargs.setdefault("first_period", "2025-11")
    return [
        make_loan(path, loan_id=f"F{vintage % 100:02d}Q1{number:07d}", **kwargs)
        for number in range(start, start + count)
    ]


def without_performance(items: list[SyntheticLoan]) -> list[SyntheticLoan]:
    for loan in items:
        loan.performance.clear()
    return items


def build(workspace: Workspace, samples: dict[int, list[SyntheticLoan]]) -> None:
    for vintage, items in samples.items():
        workspace.write(*items, vintage=vintage)
    assert workspace.ingest(*samples).errors == []


def rows(report: QualityReport, table: str, **where) -> list[dict]:
    data = report.tables[table]
    found = [dict(zip(data.header, row, strict=True)) for row in data.rows]
    return [row for row in found if all(row[k] == v for k, v in where.items())]


def one(report: QualityReport, table: str, **where) -> dict:
    [row] = rows(report, table, **where)
    return row


def defect_samples() -> dict[int, list[SyntheticLoan]]:
    relief = {"orig_dti": "999", "relief_refinance_indicator": "Y"}
    unknown_dti = {"orig_dti": "999", "relief_refinance_indicator": ""}
    foreign = loans(2010, 10, start=100)
    for number, loan in enumerate(
        foreign
    ):  # W9: año de otro vintage o formato irreconocible
        odd = f"ZZ-{number:09d}" if number < 5 else loan.origination["loan_id"]
        for row in (loan.origination, *loan.performance):
            row["loan_id"] = odd
    return {
        # Sin defectos. Cubre 2014-01 y 2017-04, así que W10 se puede evaluar.
        2010: loans(2010, 12, {"2014-01": "1FD"}, first_period="2013-11"),
        2011: loans(2011, 10, orig={"classic_fico": "299"})
        + loans(2011, 3, start=10, orig={"orig_interest_rate": "0"})
        + loans(2011, 7, start=13, orig={"orig_dti": "999"}),
        2012: without_performance(loans(2012, 10)) + loans(2012, 10, start=10),
        2013: loans(2013, 10, {"2025-12": "_ _"}) + loans(2013, 10, start=10),
        # El año 2012 solo existe en estos préstamos.
        2014: loans(
            2014, 12, {"2012-01": "9 99 RA XX 3 2 1 0 0Z01"}, first_period="2012-01"
        ),
        2015: loans(2015, 10, last_period="2026-03") + loans(2015, 10, start=10),
        2016: loans(2016, 10, perf={"2026-05": {"zero_balance_code": "01"}}),
        2017: foreign,
        2018: loans(
            2018,
            12,
            {"2026-03": "3Z03"},
            perf={"2026-03": {"net_sales_proceeds": "150000", "actual_loss": ""}},
        )
        + loans(
            2018,
            12,
            {"2026-04": "3Z09"},
            start=12,
            perf={"2026-04": {"actual_loss": ""}},
        ),
        2019: loans(2019, 10, orig=relief)
        + loans(2019, 12, start=10, orig=unknown_dti)
        + loans(2019, 10, start=22),
    }


@pytest.fixture(scope="module")
def defects(tmp_path_factory) -> Workspace:
    workspace = Workspace(tmp_path_factory.mktemp("defects"))
    build(workspace, defect_samples())
    return workspace


@pytest.fixture(scope="module")
def counts(defects) -> Counts:
    return collect_counts(CONFIG, range(2010, 2020), defects.interim)


@pytest.fixture(scope="module")
def report(counts) -> QualityReport:
    return report_from_counts(CONFIG, range(2010, 2020), counts)


@pytest.fixture(scope="module")
def small(tmp_path_factory) -> QualityReport:
    """Recuentos en el borde: 3 y 10 nulos de 30, y 1 y 2 huecos de 100. En 2014, XX antes y después del primer pago."""
    workspace = Workspace(tmp_path_factory.mktemp("small"))
    missing = {"classic_fico": "9999"}
    build(
        workspace,
        {
            2010: loans(2010, 3, orig=missing) + loans(2010, 27, start=3),
            2011: loans(2011, 10, orig=missing) + loans(2011, 20, start=10),
            2012: loans(2012, 1, {"2026-01": "_"}) + loans(2012, 99, start=1),
            2013: loans(2013, 2, {"2026-01": "_"}) + loans(2013, 98, start=2),
            2014: loans(2014, 12, {"2025-11": "XX"}, first_payment="2025-12")
            + loans(2014, 12, {"2026-02": "XX"}, start=12),
        },
    )
    return build_report(CONFIG, range(2010, 2015), workspace.interim)


# --- Supresión e identificadores --------------------------------------------------------------------------------


def test_small_cells_are_suppressed_everywhere(small, tmp_path):
    row = one(small, "coverage_origination", vintage=2010, field="classic_fico")
    assert row == {
        "vintage": 2010,
        "field": "classic_fico",
        "total": 30,
        "informed": COMPLEMENTARY,  # 30 - 27 delataría los 3 nulos
        "structural_nulls": 0,
        "real_nulls": SMALL,
        "pct_informed": COMPLEMENTARY,
        "pct_informed_applicable": SMALL,
    }
    write_report(small, tmp_path)
    text = (tmp_path / "coverage_origination.csv").read_text(encoding="utf-8")
    assert "2010,classic_fico,30,*,0,<10,*,<10\n" in text
    assert r"\<10" in (tmp_path / "quality_report.md").read_text(encoding="utf-8")


def test_ten_loans_are_published(small):
    row = one(small, "coverage_origination", vintage=2011, field="classic_fico")
    assert (row["informed"], row["real_nulls"]) == (20, 10)
    assert row["pct_informed"] == 66.67


def test_status_uses_real_values_and_threshold_is_exclusive(small):
    """Un hueco de 100 préstamos es justo el 1 % y no avisa; dos, sí. Ambos recuentos quedan ocultos."""
    for vintage, status in ((2012, OK), (2013, WARNING)):
        row = one(small, "controls", control="W4", scope=vintage)
        assert (row["affected"], row["pct"], row["status"]) == (SMALL, SMALL, status)


def test_no_loan_id_in_files_or_terminal(defects, tmp_path, capsys):
    args = ["--config", str(REPO_CONFIG), "--interim-dir", str(defects.interim)]
    assert main([*args, "--output-dir", str(tmp_path / "a")]) == 0
    captured = capsys.readouterr()
    files = sorted((tmp_path / "a").iterdir())
    assert len(files) == 9
    texts = [captured.out, captured.err]
    texts += [path.read_text(encoding="utf-8") for path in files]

    samples = defect_samples().values()
    ids = {loan.origination["loan_id"] for items in samples for loan in items}
    assert len(ids) > 150
    for text in texts:
        assert not [loan_id for loan_id in ids if loan_id in text]
        assert not re.search(r"[A-Z]\d{2}Q\d|ZZ-|\d{7}", text)

    # Repetir la ejecución da exactamente los mismos ficheros.
    assert main([*args, "--output-dir", str(tmp_path / "b")]) == 0
    for path in files:
        assert (tmp_path / "b" / path.name).read_bytes() == path.read_bytes()


# --- Controles --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("control", "vintage", "affected", "base"),
    [
        ("W3", 2012, 10, 20),
        ("W4", 2013, 10, 20),
        ("W6", 2015, 10, 20),
        ("W7", 2016, 10, 80),
        ("W9", 2017, 10, 10),
    ],
)
def test_control_warns_only_in_the_defective_vintage(
    report, control, vintage, affected, base
):
    row = one(report, "controls", control=control, scope=vintage)
    assert (row["affected"], row["base"]) == (affected, base)
    warned = rows(report, "controls", control=control, status=WARNING)
    assert [r["scope"] for r in warned] == [vintage]


def test_w2_ranges(report):
    warned = rows(report, "controls", control="W2", status=WARNING)
    assert [(r["scope"], r["measure"], r["affected"]) for r in warned] == [
        (2011, "classic_fico", 10),
        (2011, "orig_interest_rate", SMALL),
    ]


def test_w5_by_calendar_year(report):
    [row] = rows(report, "controls", control="W5", status=WARNING)
    assert (row["scope"], row["affected"], row["base"]) == (2012, 12, 108)


def test_w8_wrong_sign(report):
    found = {
        r["measure"]: (r["affected"], r["base"], r["status"])
        for r in rows(report, "controls", control="W8")
    }
    assert found == {
        "net_sales_proceeds": (12, 24, WARNING),
        "mi_recoveries": (0, 24, OK),
        "total_expenses": (0, 24, OK),
    }


def test_w10_coverage_starts_when_expected(report, small):
    assert [r["status"] for r in rows(report, "controls", control="W10")] == [OK] * 3
    assert small.statuses()["W10"] == NOT_EVALUABLE  # los datos empiezan en 2025-11


def months_with(**first: tuple[date, int]):
    """Meses de 2013 a 2018. Cada campo indicado tiene `loans` préstamos informados desde su fecha."""
    names = ("forbearance", "disaster_flag", "eltv")
    months = {}
    for year in range(2013, 2019):
        for month in range(1, 13):
            current = date(year, month, 1)
            months[current] = {
                name: Cell(first[name][1], first[name][1])
                if name in first and current >= first[name][0]
                else Cell()
                for name in names
            }
    return months


def w10(months) -> dict[str, tuple[str, str]]:
    return {
        row[2].split(" ")[0]: (row[-1], row[2]) for row in _coverage_start_rows(months)
    }


def test_w10_event_flags_only_must_not_start_early():
    """Un primer desastre en 2014-06 es normal; uno en 2013, cuando el campo no existía, no."""
    late = w10(
        months_with(
            forbearance=(date(2015, 3, 1), 4),
            disaster_flag=(date(2014, 6, 1), 10),
            eltv=(date(2017, 4, 1), 10),
        )
    )
    assert {name: status for name, (status, _) in late.items()} == {
        "forbearance": OK,
        "disaster_flag": OK,
        "eltv": OK,
    }
    early = w10(months_with(disaster_flag=(date(2013, 12, 1), 10)))
    assert early["disaster_flag"][0] == WARNING
    assert early["forbearance"] == (WARNING, "forbearance (sin datos)")


def test_w10_eltv_must_start_on_the_expected_month():
    assert w10(months_with(eltv=(date(2017, 5, 1), 10)))["eltv"][0] == WARNING
    assert w10(months_with(eltv=(date(2017, 3, 1), 10)))["eltv"][0] == WARNING


def test_w10_hides_small_first_months():
    _, text = w10(months_with(forbearance=(date(2015, 3, 1), 4)))["forbearance"]
    assert f"primer mes: {SMALL}; primero con 10 préstamos: nunca" in text
    assert "2015-03" not in text


def test_w9_threshold_is_relative(counts):
    """En 2017, los 10 préstamos tienen otro año: un 100 %, que solo avisa por encima del umbral."""
    for limit, status in ((100.0, OK), (99.9, WARNING)):
        table = _controls_table(counts, replace(CONFIG, max_loan_id_mismatch_pct=limit))
        [row] = [r for r in table.rows if r[0] == "W9" and r[1] == 2017]
        assert row[-2:] == (f"> {limit:g} %", status)


def test_xx_before_the_first_payment_is_structural(small):
    """En 2025-11, el mes previo al primer pago, XX es estructural; en 2026-02 es un estado desconocido real."""
    before = one(small, "coverage_performance", year=2025, field="delinquency_code")
    after = one(small, "coverage_performance", year=2026, field="delinquency_code")
    assert (before["structural_nulls"], before["real_nulls"]) == (12, 0)
    assert (after["structural_nulls"], after["real_nulls"]) == (0, 12)
    w5 = {r["scope"]: r["affected"] for r in rows(small, "controls", control="W5")}
    assert (w5[2025], w5[2026]) == (0, 12)
    assert one(small, "unknown_months_by_vintage", vintage=2014)["xx_months"] == 12
    assert one(small, "delinquency_by_year", year=2025)["n_XX"] == 12


# --- Cobertura y distribuciones ---------------------------------------------------------------------------------


def test_structural_and_real_dti_nulls(report):
    """Solo el indicador Y es estructural; con el indicador vacío el nulo es real, como en W1."""
    row = one(report, "coverage_origination", vintage=2019, field="orig_dti")
    assert (row["informed"], row["structural_nulls"], row["real_nulls"]) == (10, 10, 12)
    assert (row["pct_informed"], row["pct_informed_applicable"]) == (31.25, 45.45)


def test_fields_not_reported_before_a_date(report):
    eltv = {
        year: one(report, "coverage_performance", year=year, field="eltv")
        for year in (2016, 2017)
    }
    assert eltv[2016]["structural_nulls"] == eltv[2016]["total"] == 144
    assert eltv[2016]["pct_informed_applicable"] is None
    assert (eltv[2017]["structural_nulls"], eltv[2017]["informed"]) == (36, 108)
    assert eltv[2017]["pct_informed_applicable"] == 100.0


def test_actual_loss_is_structural_in_the_last_three_months(report):
    """Falta en la baja de marzo (nulo real) y en la de abril (todavía no se publica: estructural)."""
    row = one(report, "coverage_performance", year=2026, field="actual_loss")
    assert (row["informed"], row["real_nulls"]) == (0, 12)
    assert row["structural_nulls"] == row["total"] - 12


def test_delinquency_distribution(report):
    row = one(report, "delinquency_by_year", year=2012)
    counts = {name[2:]: v for name, v in row.items() if name.startswith("n_")}
    assert counts == {"00": 24, "01": 12, "02": 12, "03+": 36, "RA": 12, "XX": 12}
    assert row["loan_months"] == 108
    assert row["pct_03+"] == 33.33


def test_zero_balance_codes_by_exit_year(report):
    assert one(report, "zero_balance_by_year", exit_year=2012)["n_01"] == 12
    row = one(report, "zero_balance_by_year", exit_year=2026)
    assert (row["loans"], row["n_01"], row["n_03"], row["n_09"]) == (34, 10, 12, 12)


def test_missing_months_by_vintage_and_by_year(report):
    """Un hueco de diciembre a enero reparte sus meses entre los dos años."""
    by_vintage = one(report, "unknown_months_by_vintage", vintage=2013)
    assert (by_vintage["records"], by_vintage["missing_months"]) == (140, 20)
    assert by_vintage["pct_missing"] == 12.5
    years = {
        r["year"]: r["missing_months"] for r in rows(report, "unknown_months_by_year")
    }
    assert (years[2025], years[2026], years[2012]) == (10, 10, 0)
    assert one(report, "unknown_months_by_vintage", vintage=2014)["xx_months"] == 12


def test_loss_signs(report):
    row = one(report, "loss_signs_by_year", exit_year=2026, field="net_sales_proceeds")
    signs = (row["negative"], row["zero"], row["positive"], row["null"])
    assert signs == (12, 0, 12, 0)


# --- Terminal ---------------------------------------------------------------------------------------------------


def test_cli_fails_without_a_complete_interim(defects, tmp_path, capsys):
    output = tmp_path / "report"
    base = ["--config", str(REPO_CONFIG), "--output-dir", str(output)]
    assert main([*base, "--interim-dir", str(tmp_path / "none")]) == 2
    assert "No hay ningún vintage" in capsys.readouterr().err
    assert (
        main([*base, "--interim-dir", str(defects.interim), "--vintages", "2001"]) == 2
    )
    assert "2001" in capsys.readouterr().err
    only_orig = tmp_path / "interim" / "origination" / "vintage=2010"
    only_orig.mkdir(parents=True)
    (only_orig / "data.parquet").write_bytes(b"not parquet")
    assert main([*base, "--interim-dir", str(tmp_path / "interim")]) == 2
    assert "performance" in capsys.readouterr().err
    assert not output.exists()
