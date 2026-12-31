"""Cartera, curados y stock en default: casos LP01-LP14 de docs/SPEC_fase4.md §15.2, escritos antes que el código.

Fijan la interfaz de `mortgage_stress_test.loss.portfolio` (entrega 2 de docs/plan_fase4.md):

- `classify_portfolio(connection, config, variant, interim_dir, vintages, snapshot)`: una fila por préstamo vivo en
  `snapshot`, con `loan_id`, `group`, `state`, `since_cure`, `in_aid` y `current_upb`.
- `cured_outcomes(connection, config, variant, interim_dir, vintages, last_snapshot=...)`: una fila por curado y
  snapshot trimestral, con `state`, `since_cure`, `excluded`, `relapse`, `prepaid` y `next_state`.
- `relapse_rates(rows, min_cell_rows=...)`: una fila por `state` x `since_cure`, con `rows`, `relapses`, `rate` (la de
  la celda) y `used_rate` (la que aplica el motor).
- `cured_rates(loans, rates, aid_state=None)`: añade `relapse_rate` a los curados; con `aid_state`, los que están en ayuda
  toman la celda de ese estado, con su mismo tiempo desde la cura.
- `stock_loss(loans)`: saldo por LGD, sumado solo sobre el grupo `defaulted`.

Las etiquetas: `group` es `before_first_payment`, `unknown_status`, `defaulted`, `cured` o `performing`; `state`,
`current` o `delinquent`; `since_cure`, `recent` (12 meses o menos) u `older`. «En ayuda» es `in_forbearance` (plan
`F`), como en la Fase 3.
"""

import importlib.util
from datetime import date

import duckdb
import polars as pl
import pytest
from fixtures.interim import CONFIG
from fixtures.loss_portfolio import (
    AID_SNAPSHOT,
    BALANCE,
    CURE_SNAPSHOT,
    LAST_SNAPSHOT,
    LOANS,
    NOT_LIVE,
    PORTFOLIO,
    VINTAGE,
    build_book,
    loan_id,
)

from mortgage_stress_test.data.target import classify_candidates

PENDING = importlib.util.find_spec("mortgage_stress_test.loss") is None
pending = pytest.mark.skipif(
    PENDING, reason="entrega 2: loss.portfolio todavía no existe"
)


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    return build_book(tmp_path_factory.mktemp("loss_book"))


@pytest.fixture(scope="module")
def connection():
    with duckdb.connect() as opened:
        yield opened


def _rows(relation) -> list[dict]:
    return [
        dict(zip(relation.columns, values, strict=True))
        for values in relation.fetchall()
    ]


@pytest.fixture(scope="module")
def portfolio_of(book, connection):
    """La cartera de 2025-12 de una variante, por `loan_id`."""
    from mortgage_stress_test.loss import portfolio

    def run(variant: str = "main") -> dict[str, dict]:
        relation = portfolio.classify_portfolio(
            connection, CONFIG, variant, book.interim, (VINTAGE,), PORTFOLIO
        )
        return {row["loan_id"]: row for row in _rows(relation)}

    return run


@pytest.fixture(scope="module")
def outcomes_of(book, connection):
    """Los desenlaces de los curados de una variante, por (`loan_id`, `snapshot_date`)."""
    from mortgage_stress_test.loss import portfolio

    def run(variant: str = "main") -> dict[tuple[str, date], dict]:
        relation = portfolio.cured_outcomes(
            connection,
            CONFIG,
            variant,
            book.interim,
            (VINTAGE,),
            last_snapshot=LAST_SNAPSHOT,
        )
        return {(row["loan_id"], row["snapshot_date"]): row for row in _rows(relation)}

    return run


@pytest.fixture(scope="module")
def outcomes(outcomes_of):
    return outcomes_of("main")


# --- El libro de casos es lo que dice (se ejecuta ya, con el target de la Fase 1) -------------------------------------


def test_book_has_the_states_each_case_claims(book):
    rows = book.rows("performance", "period = DATE '2025-12-01'")
    now = {row["loan_id"]: row for row in rows}

    assert now[loan_id("LP02")]["delinquency_months"] == 3
    assert now[loan_id("LP02-reo")]["delinquency_code"] == "RA"
    assert now[loan_id("LP03")]["delinquency_months"] == 4
    assert now[loan_id("LP03")]["assistance_plan"] == "F"
    assert now[loan_id("LP05")]["delinquency_months"] == 2
    assert now[loan_id("unknown")]["delinquency_months"] is None
    assert loan_id("gone-vanished") not in now


def test_book_defaults_are_the_ones_the_target_sees(book, connection):
    """En CURE_SNAPSHOT el target excluye por `prior_default` a los que ya habían impagado, y a nadie más."""
    candidates = _rows(
        classify_candidates(connection, CONFIG, "main", book.interim, (VINTAGE,))
    )
    reasons = {
        row["loan_id"]: row["exclusion_reason"]
        for row in candidates
        if row["snapshot_date"] == CURE_SNAPSHOT
    }

    excluded = {lid for lid, reason in reasons.items() if reason == "prior_default"}
    with_2012_default = {
        loan_id(case)
        for case, args in LOANS.items()
        if "2012-04" in args.get("path", {})
    }
    assert excluded == with_2012_default


def test_book_lp14_is_a_default_only_without_the_exemption(book, connection):
    """El gemelo sin default anterior, visto por el target: la misma mora con ayuda es default en `strict` y no en `main`."""
    rows = book.rows("performance", "period = DATE '2015-05-01'")
    month = {row["loan_id"]: row for row in rows}
    assert month[loan_id("LP14")]["delinquency_months"] == 3
    assert month[loan_id("LP14")]["assistance_plan"] == "F"

    for variant, expected in (("main", 0), ("strict", 1)):
        candidates = _rows(
            classify_candidates(connection, CONFIG, variant, book.interim, (VINTAGE,))
        )
        found = {(r["loan_id"], r["snapshot_date"]): r for r in candidates}
        assert found[loan_id("LP14-twin"), AID_SNAPSHOT]["default_12m"] == expected


def test_book_lp13_owes_two_months_under_forbearance(book):
    rows = book.rows("performance", "period = DATE '2025-12-01'")
    now = {row["loan_id"]: row for row in rows}

    assert now[loan_id("LP13")]["delinquency_months"] == 2
    assert now[loan_id("LP13")]["assistance_plan"] == "F"
    assert now[loan_id("LP05")]["assistance_plan"] is None


# --- LP01-LP06: los grupos de la cartera a 2025-12 --------------------------------------------------------------------

GROUPS = {
    "performing": ("performing", "current", None),  # LP01
    "early": (
        "before_first_payment",
        None,
        None,
    ),  # LP01: P2 va antes que el estado desconocido
    "unknown": ("unknown_status", None, None),  # LP01
    "future-default": (
        "performing",
        "current",
        None,
    ),  # LP01: nada posterior a 2025-12 cuenta
    "LP02": ("defaulted", None, None),
    "LP02-reo": ("defaulted", None, None),
    "LP03": ("performing", "delinquent", None),
    "LP03-prior": (
        "cured",
        "delinquent",
        "older",
    ),  # la ayuda exime: hoy no está en default
    "LP04": ("cured", "current", "older"),
    "LP05": ("cured", "delinquent", "older"),
    "LP06-12": ("cured", "current", "recent"),
    "LP06-13": ("cured", "current", "older"),
    "LP07": ("cured", "current", "older"),
    "LP07-next": ("cured", "current", "older"),
    "LP09-gap": ("cured", "current", "older"),
    "LP10": ("cured", "current", "older"),
    "LP13": ("cured", "delinquent", "older"),
    "LP14": ("cured", "current", "older"),
    "LP14-twin": ("performing", "current", None),
}


@pending
@pytest.mark.parametrize("case", GROUPS)
def test_lp01_to_lp06_group_of_each_loan(portfolio_of, case):
    row = portfolio_of()[loan_id(case)]
    assert (row["group"], row["state"], row["since_cure"]) == GROUPS[case]


@pending
def test_lp01_every_live_loan_is_in_exactly_one_group(portfolio_of):
    rows = portfolio_of()

    assert set(rows) == {loan_id(case) for case in LOANS if case not in NOT_LIVE}
    assert set(GROUPS) == set(LOANS) - set(NOT_LIVE)
    assert sum(float(row["current_upb"]) for row in rows.values()) == BALANCE * len(
        rows
    )


@pending
def test_lp03_strict_has_no_exemption(portfolio_of):
    assert portfolio_of("strict")[loan_id("LP03")]["group"] == "defaulted"
    assert portfolio_of("strict")[loan_id("LP03-prior")]["group"] == "defaulted"


# --- LP07-LP10: la recaída de los curados -----------------------------------------------------------------------------

# caso -> (excluded, relapse, prepaid, next_state) en CURE_SNAPSHOT. Todos: al corriente y `recent`.
OUTCOMES = {
    "LP04": (None, 0, 0, "current"),
    "LP07": (None, 1, 0, None),
    "LP07-next": (None, 0, 0, "delinquent"),
    "LP08": (None, 0, 1, None),
    "LP09": ("ambiguous_exit", None, None, None),
    "LP09-gap": ("too_many_unknown_months", None, None, None),
}


@pending
@pytest.mark.parametrize("case", OUTCOMES)
def test_lp07_to_lp09_outcome_of_a_cured_loan(outcomes, case):
    row = outcomes[loan_id(case), CURE_SNAPSHOT]

    assert (row["state"], row["since_cure"]) == ("current", "recent")
    assert (
        row["excluded"],
        row["relapse"],
        row["prepaid"],
        row["next_state"],
    ) == OUTCOMES[case]


@pending
def test_lp10_a_cured_loan_in_forbearance_stays_out(outcomes):
    row = outcomes[loan_id("LP10"), AID_SNAPSHOT]

    assert row["excluded"] == "aid_at_snapshot"
    assert row["relapse"] is None


# En main la ayuda exime a E1: no es recaída y acaba el año al corriente. En strict, sí lo es.
AID_RELAPSE = {"main": (None, 0, 0, "current"), "strict": (None, 1, 0, None)}


@pending
@pytest.mark.parametrize("variant", AID_RELAPSE)
def test_lp14_reaching_90_days_under_forbearance(outcomes_of, variant):
    row = outcomes_of(variant)[loan_id("LP14"), AID_SNAPSHOT]

    assert (row["state"], row["since_cure"]) == ("current", "older")
    assert (
        row["excluded"],
        row["relapse"],
        row["prepaid"],
        row["next_state"],
    ) == AID_RELAPSE[variant]


@pending
def test_only_cured_loans_and_nothing_past_the_cutoff(outcomes):
    lids = {lid for lid, _ in outcomes}

    assert loan_id("performing") not in lids
    assert loan_id("LP03") not in lids  # nunca ha estado en default en `main`
    assert max(day for _, day in outcomes) <= LAST_SNAPSHOT
    assert min(day for lid, day in outcomes if lid == loan_id("LP04")) == date(
        2012, 9, 1
    )


# --- LP13: el curado en ayuda ----------------------------------------------------------------------------------------

RATES = pl.DataFrame(
    {
        "state": ["current", "current", "delinquent", "delinquent"],
        "since_cure": ["recent", "older", "recent", "older"],
        "used_rate": [0.10, 0.04, 0.40, 0.25],
    }
)

# aid_state -> tasa del curado en ayuda. El de sin ayuda no cambia nunca: 0.25, la de su celda.
AID_RATES = {None: 0.25, "current": 0.04, "delinquent": 0.25}


@pending
def test_lp13_the_portfolio_marks_who_is_in_aid(portfolio_of):
    rows = portfolio_of()

    assert rows[loan_id("LP13")]["in_aid"] is True
    assert rows[loan_id("LP05")]["in_aid"] is False


@pending
@pytest.mark.parametrize("aid_state", AID_RATES)
def test_lp13_a_cured_loan_in_aid_takes_the_rate_of_its_cell(aid_state):
    from mortgage_stress_test.loss import portfolio

    loans = pl.DataFrame(
        {
            "group": ["cured", "cured", "performing"],
            "state": ["delinquent", "delinquent", "delinquent"],
            "since_cure": pl.Series(["older", "older", None], dtype=pl.String),
            "in_aid": [True, False, True],
        }
    )
    found = portfolio.cured_rates(loans, RATES, aid_state=aid_state)

    assert found["relapse_rate"].to_list() == [AID_RATES[aid_state], 0.25, None]


@pending
def test_lp13_the_bounds_keep_the_time_since_the_cure():
    from mortgage_stress_test.loss import portfolio

    loans = pl.DataFrame(
        {
            "group": ["cured"],
            "state": ["current"],
            "since_cure": ["recent"],
            "in_aid": [True],
        }
    )
    found = portfolio.cured_rates(loans, RATES, aid_state="delinquent")

    assert found["relapse_rate"].to_list() == [0.40]


# --- LP11 y LP12 ------------------------------------------------------------------------------------------------------


def _cell(state: str, since_cure: str, rows: int, relapses: int) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "state": [state] * rows,
            "since_cure": [since_cure] * rows,
            "excluded": pl.Series([None] * rows, dtype=pl.String),
            "relapse": [1] * relapses + [0] * (rows - relapses),
        }
    )


@pending
def test_lp11_a_small_cell_takes_the_rate_of_its_state():
    from mortgage_stress_test.loss import portfolio

    frame = pl.concat(
        [
            _cell("current", "recent", 999, 100),
            _cell("current", "older", 2000, 60),
            _cell("delinquent", "recent", 1000, 400),  # justo en el mínimo: usa la suya
            _cell("delinquent", "older", 50, 5),
        ]
    )
    table = portfolio.relapse_rates(frame, min_cell_rows=1000)
    found = {(r["state"], r["since_cure"]): r for r in table.iter_rows(named=True)}

    assert found["current", "recent"]["rate"] == pytest.approx(100 / 999)
    assert found["current", "recent"]["used_rate"] == pytest.approx(160 / 2999)
    assert found["current", "older"]["used_rate"] == pytest.approx(60 / 2000)
    assert found["delinquent", "recent"]["used_rate"] == pytest.approx(400 / 1000)
    assert found["delinquent", "older"]["used_rate"] == pytest.approx(405 / 1050)


@pending
def test_lp12_stock_loss_is_balance_times_lgd_on_its_own_line():
    from mortgage_stress_test.loss import portfolio

    loans = pl.DataFrame(
        {
            "group": ["defaulted", "performing", "cured"],
            "current_upb": [100_000.0, 200_000.0, 50_000.0],
            "lgd": [0.3, 0.9, 0.9],
        }
    )

    assert portfolio.stock_loss(loans) == pytest.approx(30_000.0)
