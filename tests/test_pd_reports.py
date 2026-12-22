"""Informes de `pd.train` (docs/SPEC_fase2.md §11.9 y §8.5): binning, filtros, forward y scorecards.

Usan una tabla de variables sintética (tests/fixtures/pd_train.py) escrita en un directorio temporal. El
entrenamiento tarda unos segundos, así que se hace una vez por módulo y los tests que lo usan van marcados como
`slow` (conftest.py).
"""

import csv
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fixtures.pd_challenger import CHALLENGER_BLOCK
from fixtures.pd_train import (
    features_table,
    train_config,
    write_features,
)

from mortgage_stress_test.data.disclosure import SMALL
from mortgage_stress_test.pd import train as train_module
from mortgage_stress_test.pd.binning import MERGED_SUFFIX
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.scorecard import ScorecardError
from mortgage_stress_test.pd.selection import OUT_SIGN, SelectionError
from mortgage_stress_test.pd.train import (
    SCORECARD_SUMMARY_NAME,
    SEGMENTS,
    SUMMARY_NAME,
    binning_table,
    main,
    scorecard_markdown,
    train,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
SLOW_FIXTURES = {"published", "table"}
LOAN_ID = re.compile(r"F\d{2}Q1\d{7}")
EXPECTED = {
    *(
        f"{kind}_{s}.csv"
        for kind in (
            "binning",
            "filters",
            "psi_by_year",
            "correlation",
            "variable_selection",
        )
        for s in SEGMENTS
    ),
    *(f"scorecard_{s}.json" for s in SEGMENTS),
    SUMMARY_NAME,
    SCORECARD_SUMMARY_NAME,
}
EXPECTED_MODELS = {f"scorecard_{s}.json" for s in SEGMENTS}


@pytest.fixture(scope="module")
def table():
    return features_table()


@pytest.fixture(scope="module")
def published(tmp_path_factory, table):
    root = tmp_path_factory.mktemp("train")
    write_features(root / "processed", table)
    report = train(
        train_config(CONFIG), root / "processed", root / "reports", root / "models"
    )
    return root, report


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_r01_all_outputs_are_written(published):
    root, report = published
    out = root / "reports"
    assert report.output_dir == out
    assert {p.name for p in out.iterdir()} == EXPECTED  # sin temporales ni carpeta dev/
    assert {p.name for p in (root / "models").iterdir()} == EXPECTED_MODELS


def test_small_missing_is_published_merged_without_hidden_cells(published):
    """Decisión 63: los 5 préstamos sin FICO salen dentro de un tramo regular. No queda ninguna celda pequeña, así que no
    se oculta nada de la variable."""
    root, _ = published
    rows = [
        r
        for r in read_csv(root / "reports" / "binning_current.csv")
        if r["variable"] == "classic_fico"
    ]
    assert not any(r["bin_kind"] == "missing" for r in rows)
    merged = [r for r in rows if r["bin"].endswith(MERGED_SUFFIX)]
    assert len(merged) == 1 and "decisión 63" in merged[0]["note"]
    assert all(
        r[c] not in ("", SMALL, "*") for r in rows for c in ("rows", "defaults", "woe")
    )


def test_r02_a_bin_still_small_after_merging_is_masked(published):
    """La supresión sigue detrás de la fusión: un tramo con 5 préstamos sale como `<10`, sin tasa, WoE ni IV, y otro
    tramo de la variable se oculta para que no se pueda despejar restando."""
    _, report = published
    binning = report.segments["current"].binning
    fico = binning.variables["classic_fico"]
    small = replace(fico.bins[0], rows=20, loans=5, events=8, event_loans=2)
    rest = replace(
        fico.bins[1],
        rows=fico.bins[1].rows + fico.bins[0].rows - 20,
        events=fico.bins[1].events + fico.bins[0].events - 8,
    )
    altered = replace(fico, bins=(small, rest, *fico.bins[2:]))
    table = binning_table(replace(binning, variables={"classic_fico": altered}))
    rows = [dict(zip(table.header, r, strict=True)) for r in table.rows]
    assert (rows[0]["rows"], rows[0]["loans"], rows[0]["defaults"]) == (SMALL,) * 3
    assert rows[0]["default_rate"] is rows[0]["woe"] is rows[0]["iv"] is None
    assert any(r["rows"] == "*" and r["woe"] is None for r in rows[1:])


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
    files = [*(root / "reports").iterdir(), *(root / "models").iterdir()]
    texts = [p.read_text(encoding="utf-8") for p in files] + [report.summary()]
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
    other, models = tmp_path / "reports", tmp_path / "models"
    train(train_config(CONFIG), root / "processed", other, models)
    for name in EXPECTED:
        assert (other / name).read_bytes() == (root / "reports" / name).read_bytes(), (
            name
        )
    for name in EXPECTED_MODELS:
        assert (models / name).read_bytes() == (root / "models" / name).read_bytes()


def test_dev_mode_writes_to_the_dev_folder(published, tmp_path):
    root, _ = published
    out, models = tmp_path / "reports", tmp_path / "models"
    report = train(train_config(CONFIG, mode="dev"), root / "processed", out, models)
    assert report.output_dir == out / "dev"
    assert {p.name for p in (out / "dev").iterdir()} == EXPECTED
    assert {p.name for p in (models / "dev").iterdir()} == EXPECTED_MODELS
    assert [p.name for p in out.iterdir()] == ["dev"]
    assert [p.name for p in models.iterdir()] == ["dev"]
    for name in (SUMMARY_NAME, SCORECARD_SUMMARY_NAME):
        text = (out / "dev" / name).read_text(encoding="utf-8")
        assert "Modo de muestreo: `dev`" in text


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
            "--models-dir",
            str(tmp_path / "models"),
        ]
    )
    assert code == 2
    assert not reports.exists() and not (tmp_path / "models").exists()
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
            "--models-dir",
            str(tmp_path / "models"),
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


# --- --mode ---------------------------------------------------------------------------------------------------------


def write_config(tmp_path: Path, mode: str) -> Path:
    """El YAML real con las candidatas de `train_config` y el `sampling.mode` indicado."""
    content = yaml.safe_load(
        (REPO / "configs" / "phase2.yaml").read_text(encoding="utf-8")
    )
    small = train_config(CONFIG).binning
    content["inputs"]["phase1_config"] = str(REPO / "configs" / "phase1.yaml")
    content["sampling"]["mode"] = mode
    content["binning"].update(
        trends=dict(small.trends),
        categorical=list(small.categorical),
        binary=list(small.binary),
    )
    content["selection"]["psi_exempt"] = {}
    content["challenger"] = (
        CHALLENGER_BLOCK  # su historial debe estar entre las candidatas
    )
    path = tmp_path / "phase2.yaml"
    path.write_text(yaml.safe_dump(content), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "yaml_mode, option, effective",
    [("full", "dev", "dev"), ("dev", "full", "full"), ("full", None, "full")],
)
def test_mode_option_overrides_the_yaml(
    published, tmp_path, capsys, yaml_mode, option, effective
):
    root, _ = published
    config = write_config(tmp_path, yaml_mode)
    before = config.read_bytes()
    argv = ["--config", str(config), "--processed-dir", str(root / "processed")]
    argv += ["--report-dir", str(tmp_path / "reports")]
    argv += ["--models-dir", str(tmp_path / "models")]
    assert main([*argv, *(["--mode", option] if option else [])]) == 0
    out, models = tmp_path / "reports", tmp_path / "models"
    if effective == "dev":
        assert [p.name for p in out.iterdir()] == ["dev"]
        assert [p.name for p in models.iterdir()] == ["dev"]
        out = out / "dev"
    assert f"Modo de muestreo: `{effective}`" in (out / SUMMARY_NAME).read_text(
        encoding="utf-8"
    )
    assert f"modo {effective}" in capsys.readouterr().out
    assert config.read_bytes() == before  # el YAML no se toca


def test_unknown_mode_returns_2(capsys):
    with pytest.raises(SystemExit) as error:
        main(["--mode", "fast"])
    assert error.value.code == 2
    assert "--mode" in capsys.readouterr().err


# --- Forward y scorecards -------------------------------------------------------------------------------------------


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_selection_csv_tells_the_whole_path(published):
    root, report = published
    for segment in SEGMENTS:
        rows = read_csv(root / "reports" / f"variable_selection_{segment}.csv")
        assert (rows[0]["step"], rows[0]["variable"]) == ("0", "ltv_indexed")
        assert rows[0]["decision"] == "forced"
        years = [c for c in rows[0] if re.fullmatch(r"gini_\d{4}", c)]
        assert years == [f"gini_{y}" for y in CONFIG.periods.cv_selection_years]
        path = [r["variable"] for r in rows if r["decision"] in ("forced", "added")]
        card = read_json(root / "reports" / f"scorecard_{segment}.json")
        assert path == [v["name"] for v in card["variables"]]
        assert tuple(path) == report.segments[segment].forward.selected
    assert "classic_fico" in report.segments["current"].forward.selected


def test_only_the_variables_that_pass_the_filters_reach_the_forward(published):
    root, _ = published
    for segment in SEGMENTS:
        status = {
            r["variable"]: r["status"]
            for r in read_csv(root / "reports" / f"filters_{segment}.csv")
        }
        tried = {
            r["variable"]
            for r in read_csv(root / "reports" / f"variable_selection_{segment}.csv")
        }
        assert tried == {n for n, s in status.items() if s in ("forced", "candidate")}


def test_published_scorecard_and_binning_csv_have_the_same_bins(published):
    """Mismos tramos, fusiones y supresiones en el JSON y en el CSV. Donde el CSV oculta el WoE, el JSON también oculta
    los puntos, que lo delatarían; el resto coincide con la scorecard completa de `models/`."""
    root, _ = published
    for segment in SEGMENTS:
        table = read_csv(root / "reports" / f"binning_{segment}.csv")
        public = read_json(root / "reports" / f"scorecard_{segment}.json")
        complete = read_json(root / "models" / f"scorecard_{segment}.json")
        for variable, full in zip(
            public["variables"], complete["variables"], strict=True
        ):
            rows = [r for r in table if r["variable"] == variable["name"]]
            assert [r["bin"] for r in rows] == [b["label"] for b in variable["bins"]]
            for row, b, c in zip(rows, variable["bins"], full["bins"], strict=True):
                assert c["woe"] is not None and c["points"] is not None
                assert b["hidden"] == (row["woe"] == "")
                if b["hidden"]:
                    assert b["woe"] is None and b["points"] is None
                else:
                    assert b["woe"] == pytest.approx(float(row["woe"]), abs=1e-6)
                    assert (b["woe"], b["points"]) == (c["woe"], c["points"])


def test_scorecard_is_published_complete_after_merging(published):
    """El FICO tiene 5 préstamos sin dato; fusionados, la scorecard publicada no oculta ninguno de sus tramos."""
    root, _ = published
    card = read_json(root / "reports" / "scorecard_current.json")
    fico = next(v for v in card["variables"] if v["name"] == "classic_fico")
    assert fico["missing_in"] is not None
    assert fico["bins"][fico["missing_in"]]["label"].endswith(MERGED_SUFFIX)
    assert not any(b["hidden"] for b in fico["bins"])


def test_scorecard_summary_explains_the_model(published):
    root, report = published
    text = (root / "reports" / SCORECARD_SUMMARY_NAME).read_text(encoding="utf-8")
    for segment in SEGMENTS:
        assert f"Segmento `{segment}`" in text
        assert report.segments[segment].forward.stop_reason in text
    assert "agrupado" in text and "Puntos por tramo" in text


@pytest.mark.parametrize("error", [SelectionError, ScorecardError])
def test_a_scorecard_that_fails_the_spec_returns_1_and_writes_nothing(
    published, tmp_path, capsys, monkeypatch, error
):
    root, _ = published

    def fail(*args, **kwargs):
        raise error("current: coeficiente con signo incorrecto en x")

    target = "forward" if error is SelectionError else "fit_scorecard"
    monkeypatch.setattr(train_module, target, fail)
    argv = ["--config", str(write_config(tmp_path, "full"))]
    argv += ["--processed-dir", str(root / "processed")]
    argv += ["--report-dir", str(tmp_path / "reports")]
    argv += ["--models-dir", str(tmp_path / "models")]
    assert main(argv) == 1
    assert "signo incorrecto" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()
    assert not (tmp_path / "models").exists()


def test_summary_shows_what_the_discarded_variables_cost(published):
    """Un signo inestable, y lo que se pierde por descartar una candidata, se ven sin abrir el CSV."""
    _, report = published
    result = report.segments["current"]
    first, *_, last = result.forward.path
    unstable = replace(last, folds_wrong_sign=2)
    discarded = replace(
        last,
        step=last.step + 1,
        variable="twin",
        decision=OUT_SIGN,
        reason="coeficiente con signo incorrecto: twin",
        gain_pp=1.25,
    )
    changed = replace(result.forward, steps=(first, unstable, discarded))
    segments = {"current": replace(result, forward=changed)}
    text = scorecard_markdown(replace(report, segments=segments), train_config(CONFIG))
    assert "signo incorrecto en 2 de 5 folds" in text
    assert "twin: descartada" in text and "1.25 puntos" in text
