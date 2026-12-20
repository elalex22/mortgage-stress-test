"""Tests de los controles de calidad de la ingesta: casos I07-I10 de docs/SPEC.md §7.8 y controles Q4-Q8."""

import pytest
from fixtures.interim import Workspace, controls
from fixtures.sflld import make_loan


@pytest.fixture
def workspace(tmp_path) -> Workspace:
    return Workspace(tmp_path)


def many_loans(count: int, changed: int, orig: dict[str, str]):
    """Crea `count` préstamos cortos; los `changed` primeros llevan los valores de `orig`."""
    return [
        make_loan(
            loan_id=f"F10Q1{number:07d}",
            first_period="2026-05",
            orig=orig if number < changed else None,
        )
        for number in range(count)
    ]


def assert_only_error(workspace: Workspace, control: str, text: str, *vintages: int):
    report = workspace.ingest(*vintages)
    assert controls(report.errors) == [control]
    assert text in str(report.errors[0])
    assert workspace.files() == []


def test_i07_duplicated_performance_key(workspace):
    loan = make_loan()
    loan.performance.append(dict(loan.performance[5]))
    workspace.write(loan)
    assert_only_error(workspace, "Q5", "1 filas")


def test_q5_null_period(workspace):
    workspace.write(make_loan(perf={"2015-04": {"period": ""}}))
    assert_only_error(workspace, "Q5", "1 filas")


def test_i08_performance_without_origination(workspace):
    workspace.write(make_loan(perf={"2015-04": {"loan_id": "F10Q19999999"}}))
    assert_only_error(workspace, "Q6", "1 filas")


def test_i09_unknown_zero_balance_code(workspace):
    workspace.write(make_loan({"2026-06": "0Z42"}))
    assert_only_error(workspace, "Q7", "zero_balance_code (42: 1)")


@pytest.mark.parametrize("code", ["100", "R", "ra"])
def test_q7_unknown_delinquency_code(workspace, code):
    workspace.write(make_loan(perf={"2015-04": {"delinquency_code": code}}))
    assert_only_error(workspace, "Q7", f"delinquency_code ({code}: 1)")


@pytest.mark.parametrize("code", ["01", "02", "03", "09", "15", "16", "96"])
def test_q7_accepts_every_documented_zero_balance_code(workspace, code):
    workspace.write(make_loan({"2026-06": f"0Z{code}"}))
    assert workspace.ingest().errors == []


def test_i10_many_nulls_only_warn(workspace):
    workspace.write(*many_loans(10, 2, {"classic_fico": "9999"}))
    report = workspace.ingest()
    assert report.errors == []
    assert [str(w) for w in report.warnings] == [
        "W1 [2010] classic_fico: 20.0 % de nulos (umbral 10 %)"
    ]
    assert len(workspace.rows("origination")) == 10


def test_w1_threshold_is_exclusive(workspace):
    workspace.write(*many_loans(10, 1, {"classic_fico": "9999"}))
    assert workspace.ingest().warnings == []


@pytest.mark.parametrize("ltv", ["95", "80"])
def test_w1_ignores_missing_dti_in_every_relief_refinance(workspace, ltv):
    """Con LTV 95 es HARP y con 80 no, pero en ambos casos el DTI falta por diseño."""
    relief = {"orig_dti": "999", "relief_refinance_indicator": "Y", "orig_ltv": ltv}
    workspace.write(*many_loans(10, 5, relief))
    assert workspace.ingest().warnings == []


@pytest.mark.parametrize("indicator", ["N", ""])
def test_w1_counts_missing_dti_outside_relief_refinance(workspace, indicator):
    """Un LTV alto no basta para excluir el préstamo, y un indicador vacío tampoco."""
    other = {
        "orig_dti": "999",
        "relief_refinance_indicator": indicator,
        "orig_ltv": "95",
    }
    workspace.write(*many_loans(10, 5, other))
    assert [str(w) for w in workspace.ingest().warnings] == [
        "W1 [2010] orig_dti: 50.0 % de nulos (umbral 10 %)"
    ]


def test_q4_duplicated_or_null_loan_id(workspace):
    workspace.write(make_loan(), make_loan(orig={"classic_fico": "700"}))
    assert "Q4" in controls(workspace.ingest().errors)
    workspace.write(make_loan(), make_loan(loan_id="", last_period="2010-01"))
    assert "Q4" in controls(workspace.ingest().errors)


def test_q4_loan_id_in_two_vintages(workspace):
    workspace.write(make_loan())
    workspace.write(make_loan(), vintage=2011)
    assert_only_error(workspace, "Q4", "varios vintages", 2010, 2011)


def test_q8_end_of_data(workspace):
    workspace.write(make_loan(last_period="2026-03"))
    assert_only_error(workspace, "Q8", "2026-03 y se esperaba 2026-06")


def test_q8_applies_to_the_whole_set(workspace):
    workspace.write(make_loan(last_period="2026-03"))
    workspace.write(make_loan(loan_id="F11Q10000001"), vintage=2011)
    assert workspace.ingest(2010, 2011).errors == []
