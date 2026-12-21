"""Tests del EDA (docs/SPEC.md §7.10): agregados correctos, supresión de celdas pequeñas y regla de representative_from.

Los Parquet de entrada se escriben directamente con las pocas columnas que lee el EDA: pasar por la ingesta y el
target sería mucho más lento y no comprobaría nada nuevo.
"""

import math
import re
from datetime import date
from pathlib import Path

import duckdb
import polars as pl
import pytest
from fixtures.interim import CONFIG

from mortgage_stress_test.data import eda
from mortgage_stress_test.data.disclosure import COMPLEMENTARY, SMALL
from mortgage_stress_test.data.eda import (
    HIDDEN,
    NULL_LABEL,
    STRUCTURAL_DTI_LABEL,
    CompositionRow,
    Rate,
    bucket_sql,
    compute_eda,
    eda_tables,
    funnel_by_year,
    state_difference,
    suggest_representative_from,
)
from mortgage_stress_test.data.ingest import PARQUET_NAME as INTERIM_PARQUET
from mortgage_stress_test.data.ingest import partition
from mortgage_stress_test.data.target import (
    EXCLUSION_REASONS,
    PARQUET_NAME,
    table_partition,
)

REPO_CONFIG = Path(__file__).parents[1] / "configs" / "phase1.yaml"
DATES = (date(2015, 3, 1), date(2017, 3, 1), date(2020, 3, 1))


def loan_id(vintage: int, number: int) -> str:
    return f"F{vintage % 100:02d}Q1E{number:06d}"


def modeling_rows(variant: str) -> list[dict]:
    """60 préstamos por fecha. En 2020, TX tiene 20 defaults en strict y 10 en main (eximidos por forbearance).

    Los demás estados se mantienen en 10 defaults de 20 filas, iguales en las dos variantes.
    """
    rows = []
    for snapshot in DATES:
        for number in range(60):
            state = ("TX", "FL", "CA")[number // 20]
            default = number % 2 == 0  # 10 de cada 20
            if snapshot.year == 2020 and state == "TX":
                default = number < 20 if variant == "strict" else number < 10
            rows.append(
                {
                    "loan_id": loan_id(2010 + number % 2, number),
                    "snapshot_date": snapshot,
                    "vintage": 2010 + number % 2,
                    "default_12m": int(default),
                    "prepaid_12m": 0,
                    "loan_age_months": 12 + (number % 2),  # años de antigüedad 0 y 1
                    "classic_fico": 700,
                    "orig_ltv": 80,
                    "orig_dti": None if number < 30 else 35,
                    "is_relief_refinance": number < 15,
                    "property_state": state,
                    "in_forbearance": snapshot.year == 2020
                    and state == "TX"
                    and variant == "main",
                }
            )
    return rows


def write_inputs(root: Path) -> dict[str, Path]:
    processed, interim, reports = root / "processed", root / "interim", root / "reports"
    for variant in ("main", "strict"):
        directory = table_partition(processed, variant)
        directory.mkdir(parents=True)
        pl.DataFrame(modeling_rows(variant)).write_parquet(directory / PARQUET_NAME)

    # Interim: 30 préstamos por vintage, vivos en todas las fechas de 2015-03 a 2016-06.
    periods = pl.date_range(
        date(2015, 3, 1), date(2016, 6, 1), "1mo", eager=True
    ).to_list()
    for vintage in (2010, 2011):
        ids = [loan_id(vintage, n) for n in range(30)]
        for dataset, frame in (
            (
                "origination",
                pl.DataFrame(
                    {"loan_id": ids, "first_payment_date": [date(vintage, 3, 1)] * 30}
                ),
            ),
            (
                "performance",
                pl.DataFrame(
                    {
                        "loan_id": [i for i in ids for _ in periods],
                        "period": periods * 30,
                        "zero_balance_code": pl.Series(
                            [None] * (30 * len(periods)), dtype=pl.String
                        ),
                    }
                ),
            ),
        ):
            directory = partition(interim, dataset, vintage)
            directory.mkdir(parents=True)
            frame.write_parquet(directory / INTERIM_PARQUET)

    reports.mkdir()
    header = "snapshot_date,candidates," + ",".join(EXCLUSION_REASONS) + ",final_rows\n"
    for variant in ("main", "strict"):
        (reports / f"funnel_{variant}.csv").write_text(
            header
            + "2015-03-01,100,10,*,<10,0,0,0,0,80\n"
            + "2015-06-01,200,20,0,0,0,0,0,0,180\n"
            + "2016-03-01,<10,<10,0,0,0,0,0,0,*\n",
            encoding="utf-8",
        )
    return {"processed": processed, "interim": interim, "reports": reports}


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> dict[str, Path]:
    return write_inputs(tmp_path_factory.mktemp("eda"))


@pytest.fixture(scope="module")
def results(inputs):
    return compute_eda(
        CONFIG, inputs["interim"], inputs["processed"], inputs["reports"]
    )


# --- E01-E02: tasas y supresión ---------------------------------------------------------------------------------


def test_e01_rates_by_date_and_variant(results):
    main = results.by_date["default_12m"]["main"][date(2020, 3, 1)]
    strict = results.by_date["default_12m"]["strict"][date(2020, 3, 1)]
    assert (main.rows, main.events, main.pct) == (60, 30, 50.0)
    assert (strict.rows, strict.events) == (60, 40)
    assert results.by_date["default_12m"]["main"][date(2015, 3, 1)].published() == (
        60,
        30,
        50.0,
    )


@pytest.mark.parametrize(
    ("rate", "published"),
    [
        (Rate(100, 100, 5, 5, 95), (100, SMALL, SMALL)),
        (
            Rate(100, 100, 95, 95, 5),
            (100, COMPLEMENTARY, SMALL),
        ),  # el complementario delataría los 5
        (Rate(5, 5, 0, 0, 5), (SMALL, SMALL, SMALL)),
        (Rate(100, 100, 0, 0, 100), (100, 0, 0.0)),
        # 40 filas de 4 préstamos: se cuentan préstamos, no filas.
        (Rate(400, 40, 40, 4, 40), (400, SMALL, SMALL)),
    ],
)
def test_e02_small_cells_hide_the_rate(rate, published):
    assert rate.published() == published
    assert math.isnan(rate.plotted()) == isinstance(published[2], str)


# --- E03-E04: tramos ---------------------------------------------------------------------------------------------


def bucket(column: str, value, relief=None) -> str:
    query = f"SELECT {bucket_sql(column)} FROM (SELECT ?::INTEGER AS {column}, ?::BOOLEAN AS is_relief_refinance)"
    return duckdb.execute(query, [value, relief]).fetchone()[0]


def test_e03_structural_dti_has_its_own_category():
    assert bucket("orig_dti", None, True) == STRUCTURAL_DTI_LABEL
    assert bucket("orig_dti", None, False) == NULL_LABEL
    assert (
        bucket("orig_dti", None, None) == NULL_LABEL
    )  # indicador vacío: nulo real, como en W1
    assert (
        bucket("classic_fico", None, True) == NULL_LABEL
    )  # solo el DTI tiene nulo estructural


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("classic_fico", 619, "<620"),
        ("classic_fico", 620, "620-659"),
        ("classic_fico", 780, "≥780"),
        ("orig_ltv", 80, "71-80"),
        ("orig_ltv", 81, "81-90"),
        ("orig_ltv", 96, ">95"),
        ("orig_dti", 43, "37-43"),
        ("orig_dti", 44, "44-50"),
    ],
)
def test_e04_bucket_edges(column, value, expected):
    assert bucket(column, value) == expected


def test_e03_buckets_from_the_table(results):
    dti = results.buckets["orig_dti"]
    assert dti[STRUCTURAL_DTI_LABEL].rows == 15 * len(DATES)
    assert dti[NULL_LABEL].rows == 15 * len(DATES)
    assert dti["31-36"].rows == 30 * len(DATES)


# --- E05-E06: seasoning y composición ---------------------------------------------------------------------------


def test_e05_seasoning_by_year_of_age(results):
    """loan_age_months 12 es el año 0 de antigüedad; 13, el año 1."""
    assert set(results.seasoning) == {("2009-2015", 0), ("2009-2015", 1)}
    assert results.seasoning[("2009-2015", 0)].rows == 30 * len(DATES)


def composition(shares: dict[int, int]) -> CompositionRow:
    return CompositionRow(date(2003, 3, 1), dict(shares))


def test_e06_representative_from_rule():
    three = composition({1999: 300, 2000: 300, 2001: 400})
    four = composition({1999: 250, 2000: 250, 2001: 250, 2002: 250})
    almost = composition({1999: 300, 2000: 300, 2001: 351, 2002: 49})  # 4,9 % no cuenta
    four.snapshot_date = date(2003, 6, 1)
    assert (three.major_vintages, four.major_vintages, almost.major_vintages) == (
        3,
        4,
        3,
    )
    assert suggest_representative_from([three, almost]) is None
    assert suggest_representative_from([three, almost, four]) == date(2003, 6, 1)


def test_e06_composition_from_interim(results):
    """Dos vintages de 30 préstamos vivos: nunca hay 4 vintages, así que no se sugiere fecha."""
    first = results.composition[0]
    assert first.snapshot_date == date(2015, 3, 1)
    assert first.live == {2010: 30, 2011: 30}
    assert first.age_sum / first.age_loans == pytest.approx(
        (61 + 49) / 2
    )  # 2010-03 y 2011-03 a 2015-03
    assert results.suggested is None


# --- E07: embudo por año -----------------------------------------------------------------------------------------


def test_e07_funnel_hidden_cells_are_rebuilt(inputs):
    [y2015, y2016] = funnel_by_year(inputs["reports"] / "funnel_main.csv")
    assert (y2015.dates, y2015.candidates) == (2, 300)
    assert y2015.parts["before_first_payment"] == 30
    assert y2015.parts[HIDDEN] == 10  # 100 − (10 + 80) en 2015-03
    assert y2015.parts["final_rows"] == 260
    assert (y2016.dates, y2016.unreadable_dates) == (0, 1)


def test_e07_year_cells_use_a_lower_bound_of_loans(inputs):
    """10 ocultas en 2 fechas pueden ser solo 5 préstamos: se vuelven a ocultar."""
    [y2015, _] = funnel_by_year(inputs["reports"] / "funnel_main.csv")
    assert y2015.cell(10).loans == 5
    table = eda._funnel_table({"main": [y2015]})
    row = dict(zip(table.header, table.rows[0], strict=True))
    assert row[HIDDEN] == SMALL


# --- E08: main − strict por estado -------------------------------------------------------------------------------


def test_e08_state_difference(results):
    found = {
        (year, state): diff for year, state, _, _, diff in state_difference(results)
    }
    assert found[(2020, "TX")] == pytest.approx(-50.0)
    assert found[(2020, "FL")] == 0.0
    assert found[(2017, "TX")] == 0.0
    assert (2015, "TX") not in found  # solo los años pedidos


def test_e08_difference_is_hidden_with_a_hidden_rate():
    small = Rate(100, 100, 5, 5, 95)
    big = Rate(100, 100, 50, 50, 50)
    fake = eda.EdaResults(
        by_date={}, by_year={}, seasoning={}, buckets={}, forbearance={}, composition=[], funnel={},
        states={"main": {(2020, "TX"): small}, "strict": {(2020, "TX"): big}},
        state_years=(2020,), representative_from=None, suggested=None,
    )  # fmt: skip
    [(_, _, _, _, diff)] = state_difference(fake)
    assert diff == SMALL


def test_forbearance_effect(results):
    """En 2020, main y strict tienen las mismas filas; 10 defaults de TX están eximidos en main."""
    measures = results.forbearance[2020]
    assert measures["exempted"].value == 10
    assert measures["strict_only"].value == 0
    assert measures["forbearance"].rows == 20


# --- E09-E10: terminal ------------------------------------------------------------------------------------------


@pytest.mark.slow
def test_e09_main_writes_everything_without_loan_ids(inputs, tmp_path, capsys):
    args = [
        "--config", str(REPO_CONFIG),
        "--interim-dir", str(inputs["interim"]),
        "--processed-dir", str(inputs["processed"]),
        "--target-report-dir", str(inputs["reports"]),
    ]  # fmt: skip
    assert eda.main([*args, "--output-dir", str(tmp_path / "a")]) == 0
    captured = capsys.readouterr()
    names = {p.name for p in (tmp_path / "a").iterdir()}
    assert set(eda.FIGURES.values()) <= names
    assert "eda_report.md" in names
    assert {f"{name}.csv" for name in eda_tables_names()} <= names

    texts = [captured.out, captured.err]
    texts += [
        p.read_text(encoding="utf-8")
        for p in (tmp_path / "a").iterdir()
        if p.suffix != ".png"
    ]
    for text in texts:
        assert not re.search(r"F1\dQ1E\d{6}", text)

    # Misma entrada, mismos ficheros: también los PNG.
    assert eda.main([*args, "--output-dir", str(tmp_path / "b")]) == 0
    for name in names:
        assert (tmp_path / "b" / name).read_bytes() == (
            tmp_path / "a" / name
        ).read_bytes(), name


def eda_tables_names() -> set[str]:
    return {
        "default_rate_by_snapshot", "default_rate_by_year", "seasoning_curves", "default_rate_by_bucket",
        "main_minus_strict_by_state", "forbearance_effect", "portfolio_composition",
        "portfolio_by_vintage_group", "exclusion_funnel_by_year",
    }  # fmt: skip


def test_tables_match_their_names(results):
    assert set(eda_tables(results)) == eda_tables_names()


def test_e10_missing_processed_returns_2(inputs, tmp_path, capsys):
    args = [
        "--config", str(REPO_CONFIG),
        "--interim-dir", str(inputs["interim"]),
        "--processed-dir", str(tmp_path / "none"),
        "--target-report-dir", str(inputs["reports"]),
        "--output-dir", str(tmp_path / "out"),
    ]  # fmt: skip
    assert eda.main(args) == 2
    assert "variante main" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
