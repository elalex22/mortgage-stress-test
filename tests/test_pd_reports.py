"""Informes de `pd.train` (docs/SPEC_fase2.md §11.9 y §8.5): binning y filtros, por ahora.

Usan una tabla de variables sintética (tests/fixtures/pd_train.py) escrita en un directorio temporal. El
entrenamiento tarda unos segundos, así que se hace una vez por módulo y los tests que lo usan van marcados como
`slow` (conftest.py).
"""

import csv
import re
from pathlib import Path

import pytest
from fixtures.pd_train import (
    SMALL_MISSING_LOANS,
    features_table,
    train_config,
    write_features,
)

from mortgage_stress_test.data.disclosure import SMALL
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.train import SEGMENTS, SUMMARY_NAME, main, train

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
SLOW_FIXTURES = {"published", "table"}
LOAN_ID = re.compile(r"F\d{2}Q1\d{7}")
EXPECTED = {
    *(
        f"{kind}_{s}.csv"
        for kind in ("binning", "filters", "psi_by_year", "correlation")
        for s in SEGMENTS
    ),
    SUMMARY_NAME,
}


@pytest.fixture(scope="module")
def table():
    return features_table()


@pytest.fixture(scope="module")
def published(tmp_path_factory, table):
    root = tmp_path_factory.mktemp("train")
    write_features(root / "processed", table)
    report = train(train_config(CONFIG), root / "processed", root / "reports")
    return root, report


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_r01_all_outputs_are_written(published):
    root, report = published
    out = root / "reports"
    assert report.output_dir == out
    assert {p.name for p in out.iterdir()} == EXPECTED  # sin temporales ni carpeta dev/


def test_r02_small_missing_bin_is_masked_and_its_rate_hidden(published):
    root, _ = published
    rows = read_csv(root / "reports" / "binning_current.csv")
    missing = [
        r
        for r in rows
        if r["variable"] == "classic_fico" and r["bin_kind"] == "missing"
    ]
    assert len(missing) == 1 and SMALL_MISSING_LOANS < 10
    m = missing[0]
    assert m["rows"] == SMALL and m["loans"] == SMALL
    assert m["default_rate"] == "" and m["woe"] == "" and m["iv"] == ""
    assert "usa el WoE del tramo" in m["note"]
    # Supresión complementaria: al menos otro tramo de la variable oculta sus filas.
    others = [r for r in rows if r["variable"] == "classic_fico" and r is not m]
    assert any(r["rows"] == "*" for r in others)


def test_relief_refinance_bin_has_woe_zero(published):
    root, _ = published
    rows = read_csv(root / "reports" / "binning_current.csv")
    rr = [
        r
        for r in rows
        if r["variable"] == "orig_dti" and r["bin_kind"] == "relief_refinance"
    ]
    assert len(rr) == 1 and float(rr[0]["woe"]) == 0.0


def test_r03_no_loan_id_in_outputs_or_terminal(published, table):
    root, report = published
    ids = set(table["loan_id"].to_list())
    texts = [p.read_text(encoding="utf-8") for p in (root / "reports").iterdir()] + [
        report.summary()
    ]
    for text in texts:
        assert not LOAN_ID.search(text)
        assert not ids & set(re.findall(r"\w+", text))


def test_filters_report_forced_variable(published):
    root, _ = published
    for segment in SEGMENTS:
        rows = {
            r["variable"]: r
            for r in read_csv(root / "reports" / f"filters_{segment}.csv")
        }
        assert rows["ltv_indexed"]["status"] == "forced"
        assert rows["ltv_indexed"]["vif"] != ""
        assert set(rows) == set(train_config(CONFIG).binning.candidates)
    summary = (root / "reports" / SUMMARY_NAME).read_text(encoding="utf-8")
    assert "optbinning" in summary and "Segmento `delinquent`" in summary


def test_r04_two_runs_give_identical_files(published, tmp_path):
    root, _ = published
    other = tmp_path / "reports"
    train(train_config(CONFIG), root / "processed", other)
    for name in EXPECTED:
        assert (other / name).read_bytes() == (root / "reports" / name).read_bytes(), (
            name
        )


def test_dev_mode_writes_to_the_dev_folder(published, tmp_path):
    root, _ = published
    report = train(train_config(CONFIG, mode="dev"), root / "processed", tmp_path)
    assert report.output_dir == tmp_path / "dev"
    assert {p.name for p in (tmp_path / "dev").iterdir()} == EXPECTED
    assert [p.name for p in tmp_path.iterdir()] == ["dev"]
    assert "Modo de muestreo: `dev`" in (tmp_path / "dev" / SUMMARY_NAME).read_text(
        encoding="utf-8"
    )


def test_r05_missing_features_table_returns_2_and_writes_nothing(tmp_path, capsys):
    reports = tmp_path / "reports"
    code = main(
        [
            "--config",
            str(REPO / "configs" / "phase2.yaml"),
            "--processed-dir",
            str(tmp_path / "processed"),
            "--report-dir",
            str(reports),
        ]
    )
    assert code == 2
    assert not reports.exists()
    assert "pd.features" in capsys.readouterr().err


def test_missing_column_returns_2_and_writes_nothing(tmp_path, capsys):
    write_features(tmp_path / "processed", features_table(n_loans=40).drop("orig_dti"))
    code = main(
        [
            "--config",
            str(REPO / "configs" / "phase2.yaml"),
            "--processed-dir",
            str(tmp_path / "processed"),
            "--report-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert code == 2
    assert not (tmp_path / "reports").exists()
    assert "orig_dti" in capsys.readouterr().err


def test_terminal_summary_fits_the_windows_console(published):
    """La consola de Windows usa cp1252: un carácter fuera de ella (→, ρ, ≥) haría fallar el print tras publicar."""
    _, report = published
    report.summary().encode("cp1252")


def test_filters_csv_publishes_the_f2_exemption(published):
    """La exención de F2 (decisión 59) se publica junto al resultado de F2, que no se oculta."""
    root, _ = published
    rows = read_csv(root / "reports" / "filters_current.csv")
    assert {"f2_psi", "f2_exempt"} <= set(rows[0])
    assert {r["f2_exempt"] for r in rows} == {
        "False"
    }  # el fixture no tiene variables exentas
