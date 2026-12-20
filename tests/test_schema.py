"""Tests del esquema: contra la spec, contra el File Layout oficial y leyendo ficheros sintéticos."""

import re
from pathlib import Path

import duckdb
import pytest
from fixtures.sflld import make_loan, write_sample
from openpyxl import load_workbook

from mortgage_stress_test.data.schema import (
    DELIMITER,
    ORIGINATION,
    PERFORMANCE,
    PERFORMANCE_DERIVED,
    raw_columns,
)

ROOT = Path(__file__).parents[1]
SPEC = ROOT / "docs" / "SPEC.md"
FILE_LAYOUT = ROOT / "data" / "reference" / "file_layout_july_2026.xlsx"

BOTH_FILES = pytest.mark.parametrize(
    ("columns", "section", "sheet"),
    [
        pytest.param(ORIGINATION, "### 2.4", "Origination Data File", id="origination"),
        pytest.param(
            PERFORMANCE, "### 2.5", "Monthly Performance Data File", id="performance"
        ),
    ],
)


def spec_rows(section: str) -> list[tuple]:
    """Lee la tabla de columnas de una sección de SPEC.md."""
    text = SPEC.read_text(encoding="utf-8").split(section, 1)[1].split("\n### ", 1)[0]
    rows = []
    for line in text.splitlines():
        if not re.match(r"\| \d+ \|", line):
            continue
        position, official_name, name, dtype, nulls = [
            cell.strip() for cell in line.split("|")[1:6]
        ]
        # El código es lo primero de la celda; lo que sigue son aclaraciones. "vacío" no es un código propio.
        code = re.match(r"(?:\*\*solo )?(XX|\d+)", nulls)
        rows.append(
            (
                int(position),
                official_name,
                re.findall(r"`(\w+)`", name),
                dtype,
                code and code[1],
            )
        )
    return rows


@BOTH_FILES
def test_schema_matches_spec(columns, section, sheet):
    expected = []
    for position, official_name, names, dtype, code in spec_rows(section):
        # La mora es la única columna raw que se guarda en dos: `delinquency_code` y `delinquency_months`.
        if len(names) == 2:
            dtype, derived_dtype = dtype.split(" y ")
            assert {names[1]: derived_dtype} == PERFORMANCE_DERIVED
        expected.append(
            (position, official_name, names[0], dtype, (code,) if code else ())
        )
    actual = [
        (c.position, c.official_name, c.name, c.dtype, c.null_codes) for c in columns
    ]
    assert actual == expected


@pytest.mark.skipif(
    not FILE_LAYOUT.exists(),
    reason="data/ no se versiona: falta el File Layout oficial",
)
@BOTH_FILES
def test_schema_matches_official_file_layout(columns, section, sheet):
    rows = load_workbook(FILE_LAYOUT, read_only=True)[sheet].iter_rows(
        min_row=3, max_col=2, values_only=True
    )
    official = [
        (int(pos), " ".join(name.replace("®", "").split()))
        for pos, name in rows
        if pos is not None
    ]
    assert [(c.position, c.official_name) for c in columns] == official


@pytest.mark.parametrize(("columns", "size"), [(ORIGINATION, 31), (PERFORMANCE, 35)])
def test_positions_and_names(columns, size):
    names = [c.name for c in columns]
    assert [c.position for c in columns] == list(range(1, size + 1))
    assert len(set(names)) == size
    assert all(re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", name) for name in names)
    assert raw_columns(columns) == dict.fromkeys(names, "VARCHAR")
    assert list(raw_columns(columns)) == names


def test_typed_performance_has_one_extra_column():
    assert len(raw_columns(PERFORMANCE) | PERFORMANCE_DERIVED) == 36


def test_null_codes_never_hide_real_values():
    null_codes = {c.name: c.null_codes for c in (*ORIGINATION, *PERFORMANCE)}
    assert null_codes["delinquency_code"] == ("XX",)  # 09 y 99 son meses de impago
    assert "0" not in null_codes["mi_pct"]  # 0 es "sin seguro"


def read_raw(path: Path, columns) -> tuple[list[dict], set[str], list[tuple]]:
    """Lee un fichero raw y devuelve sus filas, los tipos leídos y las líneas rechazadas."""
    connection = duckdb.connect()
    connection.execute(
        """
        CREATE TABLE raw AS
        SELECT * FROM read_csv(
            $path, columns = $columns, delim = $delimiter, header = false, auto_detect = false,
            quote = '', escape = '', store_rejects = true
        )
        """,
        {"path": str(path), "columns": raw_columns(columns), "delimiter": DELIMITER},
    )
    table = connection.table("raw")
    # DuckDB lee el texto vacío como NULL; aquí vuelve a "" para comparar con lo escrito.
    rows = [
        {name: value or "" for name, value in zip(table.columns, row, strict=True)}
        for row in table.fetchall()
    ]
    rejected = connection.execute(
        "SELECT line, error_type FROM reject_errors"
    ).fetchall()
    return rows, {str(dtype) for dtype in table.types}, rejected


# Líneas escritas a mano, sin el generador ni el esquema: detectan que ambos se equivoquen a la vez.
ORIGINATION_LINE = (
    "701|201002|Y|204001|99992|25|2|S|96|41|123000|95|4.875|B|N|FRM|OH|PU|006|F10Q10000002|C|360|3|"
    'SELLER "A"|Y|F05Q10000003|H|N|2|N|702'
)
PERFORMANCE_LINE = (
    "F10Q10000002|201508|0.00|09|67|293|201510|P|09|201509|4.875|11.00|201411|-12.00|-13.00|-14.00|60.00|"
    "15.00|16.00|17.00|18.00|19.00|20.00|N|C|88|21.00|22.00|Y|F|23.00|24.00|Y|SERVICER B|25.00"
)


def test_handwritten_origination_line(tmp_path):
    path = tmp_path / "orig.txt"
    path.write_text(ORIGINATION_LINE + "\n", encoding="utf-8")
    [row], _, rejected = read_raw(path, ORIGINATION)
    assert rejected == []
    expected = {
        "classic_fico": "701",
        "first_payment_date": "201002",
        "maturity_date": "204001",
        "mi_pct": "25",
        "num_units": "2",
        "orig_cltv": "96",
        "orig_dti": "41",
        "orig_upb": "123000",
        "orig_ltv": "95",
        "zip3": "006",
        "loan_id": "F10Q10000002",
        "orig_loan_term": "360",
        "num_borrowers": "3",
        "seller_name": 'SELLER "A"',
        "pre_harp_loan_id": "F05Q10000003",
        "relief_refinance_indicator": "N",
        "property_valuation_method": "2",
        "vantage_score": "702",
    }
    assert {name: row[name] for name in expected} == expected


def test_handwritten_performance_line(tmp_path):
    path = tmp_path / "perf.txt"
    path.write_text(PERFORMANCE_LINE + "\n", encoding="utf-8")
    [row], _, rejected = read_raw(path, PERFORMANCE)
    assert rejected == []
    expected = {
        "loan_id": "F10Q10000002",
        "period": "201508",
        "current_upb": "0.00",
        "delinquency_code": "09",
        "loan_age_reported": "67",
        "remaining_months": "293",
        "defect_settlement_date": "201510",
        "modification_flag": "P",
        "zero_balance_code": "09",
        "zero_balance_date": "201509",
        "ddlpi": "201411",
        "mi_recoveries": "-12.00",
        "net_sales_proceeds": "-13.00",
        "total_expenses": "60.00",
        "actual_loss": "19.00",
        "payment_deferral_flag": "C",
        "eltv": "88",
        "zero_balance_removal_upb": "21.00",
        "disaster_flag": "Y",
        "assistance_plan": "F",
        "interest_bearing_upb": "24.00",
        "mi_cancellation": "Y",
        "servicer_name": "SERVICER B",
        "cramdown_costs": "25.00",
    }
    assert {name: row[name] for name in expected} == expected


def test_generated_files_are_read_without_rejects(tmp_path):
    loans = [
        make_loan({"2020-04": "1F 2F 3FD XX _ RA 0Z09"}),
        make_loan(
            {"2015-06": "0M 0P"},
            loan_id="F10Q10000002",
            orig={"seller_name": 'SELLER "A"'},
        ),
    ]
    paths = write_sample(tmp_path, 2010, loans)
    assert [path.name for path in paths] == [
        "sample_orig_2010.txt",
        "sample_perf_2010.txt",
    ]

    expected_rows = (
        [loan.origination for loan in loans],
        [row for loan in loans for row in loan.performance],
    )
    for path, columns, expected in zip(
        paths, (ORIGINATION, PERFORMANCE), expected_rows, strict=True
    ):
        rows, types, rejected = read_raw(path, columns)
        assert rejected == []
        assert types == {"VARCHAR"}
        assert rows == expected


@pytest.mark.parametrize("change", ["short", "long"])
def test_wrong_number_of_columns_is_rejected(tmp_path, change):
    """Control negativo: demuestra que el test anterior fallaría con un fichero mal formado.

    La columna sobrante lleva contenido a propósito: DuckDB no rechaza un separador final seguido de nada.
    """
    _, path = write_sample(tmp_path, 2010, [make_loan(last_period="2010-03")])
    lines = path.read_text(encoding="utf-8").splitlines()
    if change == "short":
        lines[1] = lines[1].rsplit(DELIMITER, 1)[0]
    else:
        lines[1] += DELIMITER + "EXTRA"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    rows, _, rejected = read_raw(path, PERFORMANCE)
    assert [row["period"] for row in rows] == ["201001", "201003"]
    assert [line for line, _ in rejected] == [2]
