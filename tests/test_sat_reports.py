"""Informe y salidas del satélite (docs/SPEC_fase3.md §8 y §11.7). Solo datos sintéticos."""

import csv
import re
from pathlib import Path

import pytest
from fixtures import satellite as fx

from mortgage_stress_test.satellite import fit

# Nada que cuente préstamos ni identifique celdas.
FORBIDDEN_COLUMNS = {
    "loan_id",
    "rows",
    "loans",
    "defaults",
    "expected",
    "pd_band",
    "vintage",
}
CSVS = ("coefficients.csv", "criteria.csv", "block_validation.csv", "residuals.csv", "anchor.csv", "verdict.csv",
        "state_contrast.csv")  # fmt: skip
OUTPUTS = (*CSVS, "satellite_report.md", "index_fit.png")


def build(directory: Path, beta) -> Path:
    external, reports = fx.write_world(directory, beta)
    assert run(external, reports) == 0
    return reports


def run(external: Path, reports: Path) -> int:
    processed = str(reports.parent / "processed")
    return fit.main(
        [
            "--external-dir",
            str(external),
            "--report-dir",
            str(reports),
            "--processed-dir",
            processed,
        ]
    )


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    return build(tmp_path_factory.mktemp("report"), (-1.2, 0.2, 0.1, -0.5))


@pytest.mark.slow
def test_j01_outputs_have_no_loans_and_no_cells(reports):
    for name in CSVS:
        with (reports / name).open(encoding="utf-8", newline="") as f:
            header = set(next(csv.reader(f)))
        assert not header & FORBIDDEN_COLUMNS, name
    text = (reports / "satellite_report.md").read_text(encoding="utf-8")
    assert "loan_id" not in text and "pd_band" not in text


@pytest.mark.slow
def test_j02_two_runs_give_identical_files(reports):
    before = {name: (reports / name).read_bytes() for name in OUTPUTS}
    assert run(reports.parent / "external", reports) == 0
    assert {name: (reports / name).read_bytes() for name in OUTPUTS} == before


@pytest.mark.slow
def test_report_says_what_phase_four_uses_and_that_the_scorecard_is_rejected(reports):
    text = (reports / "satellite_report.md").read_text(encoding="utf-8")
    assert "RECHAZADA (A2 y A3)" in text
    assert "P21" not in text  # sin repliegue no hay nada que corregir
    assert re.search(r"\| current \| `main` \| 1 \| aceptado \|", text)
    # Las tres especificaciones de cosecha, lado a lado, y los años recientes de cada especificación.
    assert "| término | principal | sin cosecha | cosechas de dos en dos |" in text
    assert "| especificación | 2022 | 2023 | 2024 | 2025 (ene-jun) | r0 |" in text
    for section in (
        "Contraste por estado",
        "Trimestres excluidos",
        "FHFA frente a la Fed",
        "Limitaciones",
    ):
        assert section in text
    for figure in ("index_fit.png", "age_effects.png", "scenario_index.png"):
        assert f"]({figure})" in text


@pytest.mark.slow
def test_state_contrast_sits_next_to_the_national_coefficients(reports):
    with (reports / "state_contrast.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    with (reports / "coefficients.csv").open(encoding="utf-8", newline="") as f:
        national = {
            (r["segment"], r["term"]): r
            for r in csv.DictReader(f)
            if r["specification"] == "main"
        }
    assert {r["version"] for r in rows} == {"state", "state_quarter"}
    for r in rows:
        assert r["national"] == national[r["segment"], r["term"]]["coefficient"]
        assert r["national_low"] == national[r["segment"], r["term"]]["low"]


@pytest.mark.slow
def test_a_rejection_is_explained_in_the_report(tmp_path):
    text = (build(tmp_path, (1.5, -0.2, -0.1, -0.5)) / "satellite_report.md").read_text(
        encoding="utf-8"
    )
    assert re.search(r"\| current \| `fallback` \| 1 \| rechazado \|", text)
    assert "2007-2011" in text and "sin modelo macro" in text
    assert "posterior a los resultados" in text and "P21" in text
