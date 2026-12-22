"""Variables derivadas de la Fase 2 (docs/SPEC_fase2.md §2 y §11.3).

Préstamo base (H01): `orig_upb` 200.000, `orig_ltv` 80 (valor 250.000), primer pago 2005-03 (originación 2005-01,
trimestre 1T-2005), zip3 `100` publicado, `t` = 2008-03.

Regla del desfase (decisión 36, revisada el 2026-12-21): el retraso de publicación del HPI se aplica SOLO a la fecha
de referencia. Base = trimestre de originación (1T-2005); referencia = trimestre anterior a `t` (4T-2007). Si la
referencia no es posterior a la base, el cociente vale 1.
"""

import statistics
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path

import duckdb
import polars as pl
import pytest
from fixtures.pd_external import (
    hpi_frame,
    quarters,
    write_pmms_csv,
    write_state_csv,
    write_zip3_xlsx,
)
from fixtures.pd_schema import FEATURES_TYPES, NEW_TYPES, parquet_types

from mortgage_stress_test.data.disclosure import SMALL
from mortgage_stress_test.data.target import PARQUET_NAME, table_partition
from mortgage_stress_test.pd import features
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.features import (
    ExternalSeries,
    compute_features,
    eltv_check,
    eltv_table,
    features_partition,
    load_frame,
)
from mortgage_stress_test.pd.hpi import pmms_table, read_pmms

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
SLOW_FIXTURES = {"pipeline"}

SCHEMA = {
    "loan_id": pl.String,
    "snapshot_date": pl.Date,
    "first_payment_date": pl.Date,
    "zip3": pl.String,
    "property_state": pl.String,
    "orig_upb": pl.Decimal(14, 2),
    "orig_ltv": pl.Int16,
    "current_upb": pl.Decimal(14, 2),
    "orig_interest_rate": pl.Decimal(6, 3),
    "orig_loan_term": pl.Int16,
    "delinquency_months": pl.Int16,
    "num_borrowers": pl.Int16,
    "in_forbearance": pl.Boolean,
    "eltv": pl.Int16,
}

BASE = {
    "loan_id": "L001",
    "snapshot_date": date(2008, 3, 1),
    "first_payment_date": date(2005, 3, 1),
    "zip3": "100",
    "property_state": "NY",
    "orig_upb": 200_000,
    "orig_ltv": 80,
    "current_upb": 190_000,
    "orig_interest_rate": 6.6,
    "orig_loan_term": 360,
    "delinquency_months": 0,
    "num_borrowers": 1,
    "in_forbearance": None,
    "eltv": None,
}


def loan(**changes) -> dict:
    return {**BASE, **changes}


# zip3 100: 100 en 1T-2005, 80 en 4T-2007. Los trimestres de 2008 cambian en H02 para probar la ausencia de fuga.
ZIP3 = {
    (2004, 4): 95.0,
    (2005, 1): 100.0,
    (2007, 4): 80.0,
    (2008, 1): 70.0,
    (2008, 2): 63.0,
    (2008, 3): 60.0,
}
STATE = {q: 50.0 + i for i, q in enumerate(quarters((2004, 1), (2009, 4)))}


def _pmms_from_weeks() -> pl.DataFrame:
    """PMMS semanal de enero de 2005: 6,0 y 6,2 a 30 años (media 6,1); 0,5 menos a 15 años (media 5,6).

    Se lee con `pmms_table`, el mismo camino que los ficheros reales: así H09 prueba también la media mensual.
    """
    weeks = {
        date(2005, 1, 7): 6.0,
        date(2005, 1, 14): 6.2,
        date(2005, 2, 4): 9.9,  # otro mes: no debe entrar en la media de enero
    }
    with tempfile.TemporaryDirectory() as tmp:
        return pmms_table(
            {
                30: write_pmms_csv(Path(tmp) / "30.csv", weeks),
                15: write_pmms_csv(
                    Path(tmp) / "15.csv", {d: v - 0.5 for d, v in weeks.items()}
                ),
            }
        )


PMMS = _pmms_from_weeks()


def series(zip3: dict | None = None, state: dict | None = None) -> ExternalSeries:
    return ExternalSeries(
        hpi_zip3=hpi_frame({"100": ZIP3 if zip3 is None else zip3}),
        hpi_state=hpi_frame({"NY": STATE if state is None else state, "OH": STATE}),
        pmms=PMMS,
    )


def run(rows: list[dict], external: ExternalSeries | None = None, config=CONFIG):
    """Calcula las variables de unas filas sintéticas y las devuelve como lista de dicts, en orden."""
    connection = duckdb.connect()
    load_frame(connection, "modeling", pl.DataFrame(rows, schema=SCHEMA))
    result = compute_features(connection, config, external or series(), "modeling")
    return [dict(zip(result.columns, row, strict=True)) for row in result.fetchall()]


def one(external: ExternalSeries | None = None, **changes) -> dict:
    [row] = run([loan(**changes)], external)
    return row


# --- LTV indexado -------------------------------------------------------------------------------------------------


def test_h01_indexed_ltv():
    row = one()
    assert row["ltv_indexed"] == pytest.approx(95.0)
    assert row["hpi_ratio"] == pytest.approx(0.8)
    assert row["hpi_level"] == "zip3"


def test_h02_later_quarters_do_not_leak():
    later = {**ZIP3, (2008, 1): 1.0, (2008, 2): 1.0, (2008, 3): 1.0}
    assert one(series(zip3=later))["ltv_indexed"] == pytest.approx(95.0)


def test_h03_base_is_the_origination_quarter():
    """Primer pago 2005-01 → originación 2004-11 → base 4T-2004, sin desfase."""
    row = one(first_payment_date=date(2005, 1, 1))
    assert row["hpi_ratio"] == pytest.approx(80.0 / 95.0)


def test_h03b_base_has_no_publication_lag():
    """Con el desfase también en la base (1T-2005 → 4T-2004) el cociente sería 80/95, no 80/100."""
    assert one()["hpi_ratio"] != pytest.approx(80.0 / 95.0)


def test_h08b_origination_2008q1_snapshot_2008_06_ratio_is_1():
    """Concedido en 1T-2008; en 2008-06 la referencia (1T-2008) aún no es posterior a la base."""
    row = one(first_payment_date=date(2008, 3, 1), snapshot_date=date(2008, 6, 1))
    assert row["hpi_ratio"] == 1.0
    assert row["hpi_level"] == "zip3"


def test_h08c_origination_2008q1_snapshot_2008_09_uses_2008q2_over_2008q1():
    row = one(first_payment_date=date(2008, 3, 1), snapshot_date=date(2008, 9, 1))
    assert row["hpi_ratio"] == pytest.approx(63.0 / 70.0)


def test_h04_zip3_without_reference_falls_back_to_state_in_both():
    no_ref = {q: v for q, v in ZIP3.items() if q != (2007, 4)}
    row = one(series(zip3=no_ref))
    assert row["hpi_level"] == "state"
    assert row["hpi_ratio"] == pytest.approx(STATE[(2007, 4)] / STATE[(2005, 1)])


def test_h05_null_zip3_uses_state():
    assert one(zip3=None)["hpi_level"] == "state"


def test_h06_no_index_at_any_level():
    row = one(zip3="999", property_state="TX")
    assert row["hpi_level"] == "none"
    assert row["hpi_ratio"] is None and row["ltv_indexed"] is None


def test_h06_puerto_rico_has_no_index():
    """FHFA no publica PR (ni zip3 006-009 ni estado): la variable queda nula y va a `Missing`."""
    row = one(zip3="006", property_state="PR")
    assert row["hpi_level"] == "none" and row["ltv_indexed"] is None


def test_h07_null_orig_ltv():
    row = one(orig_ltv=None)
    assert row["ltv_indexed"] is None
    assert row["hpi_level"] == "zip3"


def test_h08_snapshot_in_origination_quarter():
    row = one(first_payment_date=date(2008, 4, 1), snapshot_date=date(2008, 3, 1))
    assert row["hpi_ratio"] == 1.0
    assert row["ltv_indexed"] == pytest.approx(100 * 190_000 / 250_000)


def test_h08d_ratio_1_needs_only_the_base_index():
    """Con la referencia anterior a la base basta el índice de la base para fijar el nivel."""
    only_base = {(2008, 1): 70.0}
    row = one(
        series(zip3=only_base),
        first_payment_date=date(2008, 4, 1),
        snapshot_date=date(2008, 3, 1),
    )
    assert row["hpi_level"] == "zip3" and row["hpi_ratio"] == 1.0


# --- SATO, estado judicial y derivadas simples ----------------------------------------------------------------------


def test_h09_sato_uses_the_monthly_mean_of_weeks():
    assert one()["sato"] == pytest.approx(6.6 - 6.1)


def test_h10_short_term_uses_the_15_year_series():
    assert one(orig_loan_term=180)["sato"] == pytest.approx(6.6 - 5.6)
    assert one(orig_loan_term=181)["sato"] == pytest.approx(6.6 - 6.1)


def test_sato_null_without_pmms_for_the_month():
    assert one(first_payment_date=date(1990, 3, 1))["sato"] is None


def test_read_pmms_monthly_mean_ignores_blanks(tmp_path):
    path = write_pmms_csv(
        tmp_path / "p.csv",
        {date(2005, 1, 7): 6.0, date(2005, 1, 14): None, date(2005, 1, 21): 6.3},
    )
    frame = read_pmms(path)
    assert frame.to_dicts() == [
        {"month": date(2005, 1, 1), "rate": pytest.approx(6.15)}
    ]


def test_pmms_table_tags_each_series_with_its_term(tmp_path):
    weeks = {date(2005, 1, 7): 6.0}
    table = pmms_table(
        {
            30: write_pmms_csv(tmp_path / "30.csv", weeks),
            15: write_pmms_csv(tmp_path / "15.csv", {date(2005, 1, 7): 5.5}),
        }
    )
    assert sorted(table.select("term", "rate").rows()) == [(15, 5.5), (30, 6.0)]


@pytest.mark.parametrize(
    "state, expected",
    [
        ("OH", True),  # judicial según la fuente
        ("TX", False),  # clasificado por la fuente como no judicial (statutory)
        ("DC", False),  # la fuente también clasifica DC
        # La fuente no clasifica PR ni los territorios: decir `false` afirmaría que son extrajudiciales.
        ("PR", None),
        ("GU", None),
        ("VI", None),
        (None, None),  # estado desconocido: tampoco se sabe
    ],
)
def test_h11_judicial_state(state, expected):
    assert one(property_state=state)["judicial_state"] is expected


def test_h11b_jurisdiction_added_with_a_source_is_classified():
    """Si se añade PR a las dos listas (con su fuente), deja de ser desconocido."""
    features_config = replace(
        CONFIG.features,
        judicial_states=(*CONFIG.features.judicial_states, "PR"),
        classified_states=(*CONFIG.features.classified_states, "PR"),
    )
    [row] = run(
        [loan(property_state="PR")],
        config=replace(CONFIG, features=features_config),
    )
    assert row["judicial_state"] is True


@pytest.mark.parametrize(
    "value, expected", [(None, False), (False, False), (True, True)]
)
def test_h12_forbearance_null_is_no(value, expected):
    assert one(in_forbearance=value)["in_forbearance_model"] is expected


@pytest.mark.parametrize("n, expected", [(1, "1"), (2, "2+"), (3, "2+"), (None, None)])
def test_h13_num_borrowers_group(n, expected):
    assert one(num_borrowers=n)["num_borrowers_group"] == expected


@pytest.mark.parametrize(
    "months, expected", [(0, "current"), (1, "delinquent"), (5, "delinquent")]
)
def test_h14_segment(months, expected):
    assert one(delinquency_months=months)["segment"] == expected


def test_original_columns_are_kept_in_order():
    row = one()
    assert list(row)[: len(SCHEMA)] == list(SCHEMA)
    assert list(row)[len(SCHEMA) :] == list(features.NEW_COLUMNS)


# --- Contraste con el ELTV -----------------------------------------------------------------------------------------


def eltv_source(rows: list[tuple[str, date, float | None, int | None]]):
    connection = duckdb.connect()
    frame = pl.DataFrame(
        rows,
        schema={
            "loan_id": pl.String,
            "snapshot_date": pl.Date,
            "ltv_indexed": pl.Float64,
            "eltv": pl.Int16,
        },
        orient="row",
    )
    load_frame(connection, "feat", frame)
    return connection


def test_h16_spearman_with_ties_matches_a_hand_calculation():
    """Rangos medios a mano: ltv_indexed (1, 2, 2, 3) → (1; 2,5; 2,5; 4); eltv (1, 3, 2, 4) → (1, 3, 2, 4)."""
    t = date(2018, 3, 1)
    rows = [
        (f"L{i}", t, x, y) for i, (x, y) in enumerate([(1, 1), (2, 3), (2, 2), (3, 4)])
    ]
    [year] = eltv_check(eltv_source(rows), CONFIG, "feat").years
    expected = statistics.correlation([1, 2.5, 2.5, 4], [1, 3, 2, 4])
    assert year.spearman == pytest.approx(expected)
    assert year.rows == 4 and year.loans == 4
    # diferencias ltv_indexed − eltv: 0, −1, 0, −1
    assert year.mean_diff == pytest.approx(-0.5)
    assert year.median_diff == pytest.approx(-0.5)


def test_eltv_check_starts_in_2017_06_and_skips_nulls():
    rows = [
        ("A", date(2017, 3, 1), 80.0, 80),  # antes del inicio
        ("A", date(2017, 6, 1), 80.0, 80),
        ("B", date(2017, 6, 1), None, 80),
        ("C", date(2017, 6, 1), 80.0, None),
    ]
    [year] = eltv_check(eltv_source(rows), CONFIG, "feat").years
    assert (year.year, year.rows) == (2017, 1)


def big_year(year: int, offset: float, n: int = 40):
    t = date(year, 6, 1)
    return [(f"L{year}{i}", t, 60.0 + i, int(60 + i + offset)) for i in range(n)]


def test_h15_large_difference_warns_and_continues():
    rows = big_year(2018, 15) + big_year(2019, 0)
    check = eltv_check(eltv_source(rows), CONFIG, "feat")
    assert len(check.years) == 2
    assert len(check.warnings) == 1
    assert "2018" in check.warnings[0] and "mediana" in check.warnings[0]


def test_low_spearman_warns():
    t = date(2018, 6, 1)
    rows = [(f"L{i}", t, float(i), (i * 7) % 40) for i in range(40)]
    check = eltv_check(eltv_source(rows), CONFIG, "feat")
    assert any("Spearman" in w for w in check.warnings)


def test_h17_eltv_table_hides_small_years():
    rows = big_year(2018, 0) + [("X", date(2019, 6, 1), 70.0, 71)]
    table = eltv_table(eltv_check(eltv_source(rows), CONFIG, "feat"))
    small = dict(zip(table.header, table.rows[1], strict=True))
    assert small["loans"] == SMALL
    assert small["spearman"] == SMALL and small["median_diff"] == SMALL
    big = dict(zip(table.header, table.rows[0], strict=True))
    assert big["loans"] == 40 and big["spearman"] == pytest.approx(1.0)


# --- Comando completo ------------------------------------------------------------------------------------------------


def pipeline_rows() -> list[dict]:
    """120 préstamos en 2018-06 con ELTV (12 por decil) y 5 sin índice (PR): agregados publicables y una celda pequeña."""
    rows = []
    for i in range(120):
        rows.append(
            loan(
                loan_id=f"F18Q1{i:07d}",
                snapshot_date=date(2018, 6, 1),
                first_payment_date=date(2016, 3, 1),
                property_state="OH",
                zip3="430",
                current_upb=150_000 + 1_000 * i,
                eltv=70 + i % 10,
            )
        )
    for i in range(5):
        rows.append(
            loan(
                loan_id=f"F18Q2{i:07d}",
                snapshot_date=date(2018, 6, 1),
                zip3="006",
                property_state="PR",
            )
        )
    return rows


def write_external(external_dir: Path) -> None:
    zip3 = [
        (430, y, q, 100.0 + i)
        for i, (y, q) in enumerate(quarters((2015, 1), (2019, 4)))
    ]
    write_zip3_xlsx(external_dir / "hpi" / "hpi_at_zip3.xlsx", zip3)
    write_state_csv(
        external_dir / "hpi" / "hpi_at_state.csv",
        [("OH", y, q, 200.0) for y, q in quarters((2015, 1), (2019, 4))],
    )
    weeks = {date(2016, 1, 8): 3.9, date(2016, 1, 15): 4.1}
    for series_id in ("MORTGAGE30US", "MORTGAGE15US"):
        write_pmms_csv(external_dir / "fred" / f"{series_id}.csv", weeks)


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    root = tmp_path_factory.mktemp("features")
    processed, external_dir = root / "processed", root / "external"
    for variant in ("main", "strict"):
        directory = table_partition(processed, variant)
        directory.mkdir(parents=True)
        pl.DataFrame(pipeline_rows(), schema=SCHEMA).write_parquet(
            directory / PARQUET_NAME
        )
    write_external(external_dir)
    return {"processed": processed, "external": external_dir, "root": root}


def run_main(
    pipeline, report_dir: Path, variant: str = "main", config: Path | None = None
):
    return features.main(
        [
            "--variant",
            variant,
            "--processed-dir",
            str(pipeline["processed"]),
            "--external-dir",
            str(pipeline["external"]),
            "--report-dir",
            str(report_dir),
            *(["--config", str(config)] if config else []),
        ]
    )


def test_new_columns_have_the_real_types(pipeline, tmp_path):
    assert run_main(pipeline, tmp_path) == 0
    path = features_partition(pipeline["processed"], "main") / PARQUET_NAME
    found = parquet_types(path)
    assert found == {name: FEATURES_TYPES[name] for name in found}
    assert set(NEW_TYPES) <= set(found)


def test_main_writes_features_and_reports_without_loan_ids(pipeline, tmp_path, capsys):
    reports = tmp_path / "reports"
    assert run_main(pipeline, reports) == 0
    out = capsys.readouterr().out
    table = pl.read_parquet(
        features_partition(pipeline["processed"], "main") / PARQUET_NAME
    )
    assert table.height == 125
    assert set(features.NEW_COLUMNS) <= set(table.columns)
    assert (reports / "eltv_check.csv").exists() and (
        reports / "eltv_check.png"
    ).exists()
    assert (reports / "features_summary_main.md").exists()
    texts = [p.read_text(encoding="utf-8") for p in reports.glob("*.csv")]
    texts += [p.read_text(encoding="utf-8") for p in reports.glob("*.md")]
    for text in [*texts, out]:
        assert "F18Q" not in text
    # 5 filas de PR sin índice: la celda se oculta.
    summary = (reports / "features_summary_main.md").read_text(encoding="utf-8")
    assert SMALL in summary
    # PR: judicial_state desconocido (nulo), y el informe lo cuenta.
    assert "| judicial_state | \\<10 |" in summary
    assert (
        table.filter(pl.col("property_state") == "PR")["judicial_state"].null_count()
        == 5
    )
    assert table.filter(pl.col("property_state") == "OH")["judicial_state"].all()


def test_strict_has_no_eltv_check(pipeline, tmp_path):
    reports = tmp_path / "reports"
    assert run_main(pipeline, reports, "strict") == 0
    assert not (reports / "eltv_check.csv").exists()
    assert (reports / "features_summary_strict.md").exists()


def test_two_runs_give_identical_files(pipeline, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    run_main(pipeline, first)
    parquet_a = (
        features_partition(pipeline["processed"], "main") / PARQUET_NAME
    ).read_bytes()
    run_main(pipeline, second)
    parquet_b = (
        features_partition(pipeline["processed"], "main") / PARQUET_NAME
    ).read_bytes()
    assert parquet_a == parquet_b
    for path in first.iterdir():
        assert path.read_bytes() == (second / path.name).read_bytes(), path.name


def test_h18_unverified_judicial_list_warns_in_terminal_and_report(
    pipeline, tmp_path, capsys
):
    import yaml

    content = yaml.safe_load(
        (REPO / "configs" / "phase2.yaml").read_text(encoding="utf-8")
    )
    content["inputs"]["phase1_config"] = str(REPO / "configs" / "phase1.yaml")
    content["features"]["judicial_states_source"] = None
    config = tmp_path / "phase2.yaml"
    config.write_text(yaml.safe_dump(content), encoding="utf-8")
    reports = tmp_path / "reports"
    assert run_main(pipeline, reports, "strict", config) == 0
    out = capsys.readouterr().out
    report = (reports / "features_summary_strict.md").read_text(encoding="utf-8")
    for text in (out, report):
        assert "AVISO" in text and "judicial_states" in text


def test_missing_external_series_returns_2(pipeline, tmp_path, capsys):
    code = features.main(
        [
            "--variant",
            "main",
            "--processed-dir",
            str(pipeline["processed"]),
            "--external-dir",
            str(tmp_path / "vacio"),
            "--report-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert code == 2
    assert "pd.external" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_missing_modeling_table_returns_2(pipeline, tmp_path, capsys):
    code = features.main(
        [
            "--variant",
            "main",
            "--processed-dir",
            str(tmp_path / "vacio"),
            "--external-dir",
            str(pipeline["external"]),
            "--report-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert code == 2
    assert "data.target" in capsys.readouterr().err
