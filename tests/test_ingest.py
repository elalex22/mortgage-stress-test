"""Tests de la ingesta: casos I01-I06 de docs/SPEC.md §7.8, publicación e interfaz de terminal."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from fixtures.interim import Workspace, controls
from fixtures.sflld import make_loan

from mortgage_stress_test.data.ingest import main
from mortgage_stress_test.data.schema import ORIGINATION, PERFORMANCE

# Configuración propia: los tests no dependen de las listas de configs/ (SPEC §2.1).
CONFIG = """
data:
  performance_cutoff: "2026-06"
  vintage_set: dev
  vintages_dev: [2005, 2007]
  vintages_full: {from: 2005, to: 2010}
snapshots:
  snapshot_frequency: quarterly
  horizon_months: 12
  representative_from: null
  sensitivity_from: null
default:
  dpd_threshold: 3
  default_zbc: ["02", "03", "09", "15"]
  ambiguous_exit_zbc: ["16", "96"]
  max_unknown_months: 2
  prior_default_policy: absorbing
  exempt_assistance_plans: ["F"]
  exempt_disaster: true
population:
  exclude_harp: false
variants:
  main: {exempt_forbearance: true}
  strict: {exempt_forbearance: false}
quality_thresholds:
  max_null_pct_key_fields: 10.0
  max_orig_without_perf_pct: 0.5
  max_loans_with_gaps_pct: 1.0
  max_unknown_status_pct: 1.0
  max_disappeared_pct: 0.5
  max_wrong_loss_sign_pct: 5.0
  max_loan_id_mismatch_pct: 0.05
"""
LOAN_ID = "F10Q10000001"


@pytest.fixture
def workspace(tmp_path) -> Workspace:
    return Workspace(tmp_path)


def edit_line(path: Path, number: int, change) -> None:
    """Modifica una línea (desde 0) de un fichero raw, para simular un defecto."""
    lines = path.read_text(encoding="utf-8").split("\n")
    lines[number] = change(lines[number])
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


# --- Tipado -----------------------------------------------------------------------------------------------------


def test_i01_unavailable_codes_are_null_and_raw_is_untouched(workspace):
    paths = workspace.write(
        make_loan(
            {"2020-04": "XX"},
            orig={"classic_fico": "9999", "orig_dti": "999"},
            perf={"2020-04": {"eltv": "999"}},
        )
    )
    before = [path.read_bytes() for path in paths]
    assert workspace.ingest().errors == []

    [orig] = workspace.rows("origination")
    [perf] = workspace.rows("performance", "period = DATE '2020-04-01'")
    assert (orig["classic_fico"], orig["orig_dti"]) == (None, None)
    assert (perf["eltv"], perf["delinquency_code"], perf["delinquency_months"]) == (
        None,
        None,
        None,
    )
    assert [path.read_bytes() for path in paths] == before


def test_i02_real_values_that_look_like_null_codes_are_kept(workspace):
    workspace.write(make_loan({"2015-08": "9 99"}, orig={"mi_pct": "0"}))
    assert workspace.ingest().errors == []
    rows = workspace.rows("performance", "delinquency_months > 0")
    assert [(r["delinquency_code"], r["delinquency_months"]) for r in rows] == [
        ("09", 9),
        ("99", 99),
    ]
    assert workspace.rows("origination")[0]["mi_pct"] == 0


def test_i03_zip3_keeps_leading_zeros(workspace):
    workspace.write(make_loan(orig={"zip3": "006"}))
    workspace.ingest()
    assert workspace.rows("origination")[0]["zip3"] == "006"


def test_i04_months_become_the_first_day(workspace):
    workspace.write(make_loan(orig={"first_payment_date": "202506"}))
    workspace.ingest()
    assert workspace.rows("origination")[0]["first_payment_date"] == date(2025, 6, 1)


def test_i05_losses_and_upb_keep_their_sign(workspace):
    workspace.write(make_loan({"2015-09": "3Z03"}), make_loan(loan_id="F10Q10000002"))
    assert workspace.ingest().errors == []
    [row] = workspace.rows("performance", "zero_balance_code = '03'")
    expected = {
        "net_sales_proceeds": Decimal("-150000.00"),
        "total_expenses": Decimal("5000.00"),
        "actual_loss": Decimal("55000.00"),
        "zero_balance_removal_upb": Decimal("200000.00"),
        "current_upb": Decimal("0.00"),
    }
    assert {name: row[name] for name in expected} == expected


def test_null_codes_belong_to_each_column(workspace):
    """El 999 es nulo en el DTI, pero un plazo de 999 meses o una mora 99 son valores; no hay lista global."""
    workspace.write(
        make_loan(orig={"orig_loan_term": "999", "num_units": "99", "msa": "999"})
    )
    workspace.ingest()
    [row] = workspace.rows("origination")
    assert (row["orig_loan_term"], row["num_units"], row["msa"]) == (999, None, "999")


def test_codes_are_trimmed_and_normalized(workspace):
    workspace.write(
        make_loan(
            {"2015-08": "RA"},
            perf={
                "2015-04": {"delinquency_code": "3"},
                "2015-05": {"delinquency_code": "4  "},
                "2015-06": {"delinquency_code": "   "},
                "2015-07": {"delinquency_code": " XX"},
                "2026-06": {"zero_balance_code": "1"},
            },
            orig={"orig_dti": " 999", "property_type": "  "},
        )
    )
    assert workspace.ingest().errors == []
    rows = workspace.rows(
        "performance", "period BETWEEN DATE '2015-04-01' AND DATE '2015-08-01'"
    )
    assert [(r["delinquency_code"], r["delinquency_months"]) for r in rows] == [
        ("03", 3),
        ("04", 4),
        (None, None),
        (None, None),
        ("RA", None),
    ]
    [last] = workspace.rows("performance", "zero_balance_code IS NOT NULL")
    assert last["zero_balance_code"] == "01"
    [orig] = workspace.rows("origination")
    assert (orig["orig_dti"], orig["property_type"]) == (None, None)


def test_parquet_schema(workspace):
    workspace.write(make_loan())
    workspace.ingest()
    perf = [(c.name, c.dtype) for c in PERFORMANCE]
    perf.insert(4, ("delinquency_months", "SMALLINT"))
    expected = {"origination": [(c.name, c.dtype) for c in ORIGINATION]}
    expected["performance"] = perf
    for dataset, columns in expected.items():
        path = workspace.interim / dataset / "vintage=2010" / "data.parquet"
        table = duckdb.connect().read_parquet(str(path), hive_partitioning=False)
        types = [str(dtype) for dtype in table.types]
        assert list(zip(table.columns, types, strict=True)) == columns


# --- Estructura y conversión ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda line: line.rsplit("|", 1)[0], id="i06_34_columns"),
        pytest.param(lambda line: line + "|EXTRA", id="extra_column"),
        pytest.param(lambda line: line + "|", id="extra_empty_column"),
        pytest.param(lambda line: "", id="blank_line"),
    ],
)
def test_i06_wrong_number_of_separators(workspace, change):
    """El separador final sin nada detrás es el caso que DuckDB aceptaría sin avisar."""
    _, perf = workspace.write(make_loan())
    edit_line(perf, 1, change)
    report = workspace.ingest()
    assert controls(report.errors) == ["Q1"]
    assert [(f.dataset, f.read, f.rejected, f.written) for f in report.files] == [
        ("origination", 1, 0, 0),
        ("performance", 198, 1, 0),
    ]
    assert workspace.files() == []


@pytest.mark.parametrize(
    "orig",
    [
        {"first_payment_date": "201013"},
        {"first_payment_date": "20101"},
        {"orig_ltv": "75.4"},
        {"orig_ltv": "40000"},
        {"orig_upb": "abc"},
    ],
)
def test_q2_values_that_cannot_be_converted(workspace, orig):
    workspace.write(make_loan(orig=orig))
    report = workspace.ingest()
    assert controls(report.errors) == ["Q2"]
    assert next(iter(orig)) in str(report.errors[0])
    assert workspace.files() == []


# --- Publicación ------------------------------------------------------------------------------------------------


@pytest.mark.slow
def test_rerun_replaces_without_duplicating(workspace):
    workspace.write(make_loan(), make_loan(loan_id="F10Q10000002"))
    first = workspace.ingest()
    before = [workspace.rows(d) for d in ("origination", "performance")]
    files = workspace.files()
    second = workspace.ingest()
    assert second == first
    assert [workspace.rows(d) for d in ("origination", "performance")] == before
    assert workspace.files() == files  # tampoco quedan restos de staging

    workspace.write(make_loan(loan_id="F10Q10000003"))
    workspace.ingest()
    assert [r["loan_id"] for r in workspace.rows("origination")] == ["F10Q10000003"]
    assert len(workspace.rows("performance")) == 198


@pytest.mark.slow
def test_other_vintages_are_kept(workspace):
    workspace.write(make_loan())
    workspace.write(make_loan(loan_id="F11Q10000001"), vintage=2011)
    workspace.ingest(2010, 2011)
    workspace.ingest(2011)
    rows = workspace.rows("origination")
    assert {(r["vintage"], r["loan_id"]) for r in rows} == {
        (2010, LOAN_ID),
        (2011, "F11Q10000001"),
    }
    assert len(rows) == 2


@pytest.mark.slow
def test_one_bad_vintage_publishes_nothing(workspace):
    workspace.write(make_loan())
    workspace.ingest()
    before = workspace.files()

    workspace.write(make_loan(loan_id="F10Q10000009"))
    _, perf = workspace.write(make_loan(loan_id="F11Q10000001"), vintage=2011)
    edit_line(perf, 0, lambda line: line + "|")
    report = workspace.ingest(2010, 2011)

    assert controls(report.errors) == ["Q1"]
    assert [f.written for f in report.files] == [0, 0, 0, 0]
    assert workspace.files() == before
    assert [r["loan_id"] for r in workspace.rows("origination")] == [LOAN_ID]


# --- Terminal ---------------------------------------------------------------------------------------------------


@pytest.fixture
def cli(workspace, tmp_path, capsys):
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")

    def run(*args: str):
        paths = ["--raw-dir", workspace.raw, "--interim-dir", workspace.interim]
        code = main(["--config", str(config), *map(str, paths), *args])
        return code, capsys.readouterr()

    return run


def write_vintages(workspace, *years: int) -> None:
    for year in years:
        loan_id = f"F{year % 100:02d}Q10000001"
        workspace.write(make_loan(loan_id=loan_id), vintage=year)


@pytest.mark.slow
@pytest.mark.parametrize(
    ("args", "years"),
    [
        ((), (2005, 2007)),
        (("--vintage-set", "dev"), (2005, 2007)),
        (("--vintage-set", "full"), tuple(range(2005, 2011))),
        (("--vintages", "2007"), (2007,)),
        (("--vintages", "2009", "2007", "2007"), (2007, 2009)),
    ],
)
def test_cli_chooses_vintages(workspace, cli, args, years):
    write_vintages(workspace, *range(2005, 2011))
    code, _ = cli(*args)
    assert code == 0
    for dataset in ("origination", "performance"):
        assert sorted(p.name for p in (workspace.interim / dataset).iterdir()) == [
            f"vintage={year}" for year in years
        ]


def test_cli_prints_progress_and_summary(workspace, cli):
    write_vintages(workspace, 2007, 2008)
    _, output = cli("--vintages", "2007", "2008")
    progress, summary = output.out.split("\n\n", 1)
    steps = [line.split() for line in progress.splitlines()]
    assert [step[:3] for step in steps] == [
        ["[1/4]", "2007", "origination"],
        ["[2/4]", "2007", "performance"],
        ["[3/4]", "2008", "origination"],
        ["[4/4]", "2008", "performance"],
    ]
    assert all(step[4] == "s" and step[5] == "(total" for step in steps)
    assert [line.split() for line in summary.splitlines()[1:]] == [
        ["2007", "origination", "1", "0", "1"],
        ["2007", "performance", "198", "0", "198"],
        ["2008", "origination", "1", "0", "1"],
        ["2008", "performance", "198", "0", "198"],
    ]


@pytest.mark.parametrize("args", [("--vintages", "2026"), ("--vintages", "2007")])
def test_cli_unknown_or_missing_vintage(workspace, cli, args):
    code, output = cli(*args)
    assert code == 2
    assert args[1] in output.err
    assert not workspace.interim.exists()


def test_cli_rejects_both_selectors(cli):
    with pytest.raises(SystemExit):
        cli("--vintages", "2007", "--vintage-set", "dev")


def test_missing_files_are_listed_together(workspace, cli):
    write_vintages(workspace, 2007)
    _, output = cli("--vintages", "2006", "2007", "2008")
    assert "sample_orig_2006.txt" in output.err and "sample_perf_2008.txt" in output.err
    assert "2007" not in output.err


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda p: edit_line(p, 1, lambda x: x + "|"), id="separators"),
        pytest.param(
            lambda p: p.write_bytes(
                p.read_bytes().replace(b"SERVICER", b"SERV\xff", 1)
            ),
            id="encoding",
        ),
        pytest.param(
            lambda p: edit_line(p, 1, lambda x: x.replace("|201002|", "|2010XX|")),
            id="conversion",
        ),
        pytest.param(
            lambda p: edit_line(p, 1, lambda x: x.replace("|00|", f"|{LOAN_ID}|")),
            id="shifted_column",
        ),
    ],
)
def test_output_never_contains_loan_data(workspace, cli, damage):
    """Los mensajes de DuckDB copian la línea defectuosa: comprueba que no llegan a la terminal."""
    _, perf = workspace.write(make_loan(), vintage=2010)
    damage(perf)
    code, output = cli("--vintages", "2010")
    assert code == 1
    text = output.out + output.err
    assert LOAN_ID not in text and "SERV" not in text
