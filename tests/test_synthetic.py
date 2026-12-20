"""Tests del generador sintético: si se equivoca, los tests del target no probarían nada."""

import pytest
from fixtures.sflld import SyntheticLoan, make_loan


def codes(loan: SyntheticLoan) -> dict[str, str]:
    return {row["period"]: row["delinquency_code"] for row in loan.performance}


def test_base_loan():
    loan = make_loan()
    periods = [row["period"] for row in loan.performance]
    assert (periods[0], periods[-1], len(periods)) == ("201001", "202606", 198)
    assert set(codes(loan).values()) == {"00"}
    assert loan.performance[0]["loan_age_reported"] == "1"
    assert loan.performance[-1]["remaining_months"] == "162"  # 12/2039 - 06/2026


def test_path_places_each_token_in_its_month():
    result = codes(make_loan({"2015-11": "1 2 3", "2016-06": "RA XX*2"}))
    late = {period: code for period, code in result.items() if code != "00"}
    assert late == {
        "201511": "01",
        "201512": "02",
        "201601": "03",
        "201606": "RA",
        "201607": "XX",
        "201608": "XX",
    }


def test_gap_removes_the_record():
    periods = codes(make_loan({"2015-06": "_*2"}))
    assert "201505" in periods and "201508" in periods
    assert "201506" not in periods and "201507" not in periods


def test_suffixes():
    rows = {
        row["period"]: row
        for row in make_loan({"2020-04": "3F 3D 3FD RAF 0M 0P 0T"}).performance
    }
    fields = (
        "delinquency_code",
        "assistance_plan",
        "disaster_flag",
        "modification_flag",
    )
    assert [
        tuple(rows[f"2020{month:02d}"][f] for f in fields) for month in range(4, 11)
    ] == [
        ("03", "F", "", ""),
        ("03", "", "Y", ""),
        ("03", "F", "Y", ""),
        ("RA", "F", "", ""),
        ("00", "", "", "Y"),
        ("00", "", "", "P"),
        ("00", "T", "", ""),
    ]


def test_exit_is_the_last_record():
    last = make_loan({"2015-09": "3Z03"}).performance[-1]
    assert (last["period"], last["delinquency_code"], last["zero_balance_code"]) == (
        "201509",
        "03",
        "03",
    )
    assert (last["zero_balance_date"], last["current_upb"]) == ("201509", "0.00")
    assert float(last["net_sales_proceeds"]) < 0 < float(last["actual_loss"])


def test_prepayment_has_no_losses():
    last = make_loan({"2015-09": "0Z01"}).performance[-1]
    assert last["zero_balance_code"] == "01"
    assert last["actual_loss"] == ""


def test_first_period_is_independent_of_first_payment():
    early = make_loan(first_payment="2015-04", first_period="2015-03")
    assert early.origination["first_payment_date"] == "201504"
    assert early.performance[0]["period"] == "201503"
    late = make_loan(first_period="2014-11", last_period="2015-09")
    assert (late.performance[0]["period"], late.performance[-1]["period"]) == (
        "201411",
        "201509",
    )


def test_overrides_are_raw():
    loan = make_loan(
        orig={"orig_ltv": "81"}, perf={"2015-08": {"delinquency_code": "3"}}
    )
    assert loan.origination["orig_ltv"] == "81"
    assert codes(loan)["201508"] == "3"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"path": {"2015-04": "3G"}},
        {"path": {"2015-04": "100"}},
        {"path": {"2015-04": "_F"}},
        {"path": {"2015-13": "1"}},
        {"path": {"2015-04": "1 2", "2015-05": "3"}},
        {"path": {"2026-06": "1 2"}},
        {"path": {"2015-04": "0Z01 1"}},
        {"path": {"2013-12": "3F"}},
        {"path": {"2013-12": "3D"}},
        {"orig": {"fico": "700"}},
        {"perf": {"2015-04": {"mora": "3"}}},
        {"path": {"2015-04": "0Z01"}, "perf": {"2015-05": {"current_upb": "1"}}},
        {"first_period": "2016-01", "last_period": "2015-01"},
    ],
)
def test_invalid_input_fails(kwargs):
    with pytest.raises(ValueError):
        make_loan(**kwargs)
