"""PD de toda la tabla y serie O/E (`pd.score`; docs/SPEC_fase2.md §8.1, §8.2, §11.9 y §12). Datos sintéticos.

El cuadre con `pd.validate` está en `test_pd_validation.py`, y la ejecución con las 24 candidatas y los tipos de la tabla real,
en `test_pd_challenger.py`: allí ya están ajustados los modelos que necesitan.
"""

import csv
import re
import shutil
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
import pytest
import yaml
from fixtures.pd_challenger import CHALLENGER_BLOCK, challenger_config
from fixtures.pd_validate import validation_table, write_variant

from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.sampling import DERIVED_COLUMNS, hash_bucket
from mortgage_stress_test.pd.score import (
    CELL_KEYS,
    SERIES_KEYS,
    STATE_CELL_KEYS,
    cells_of,
    main,
    oe_table,
    pd_band,
    score,
)
from mortgage_stress_test.pd.scorecard import grade, score_points
from mortgage_stress_test.pd.train import train
from mortgage_stress_test.pd.train_challenger import train_challenger
from mortgage_stress_test.pd.validate import load_challengers, load_models
from mortgage_stress_test.pd.validation import age_year

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
TEST_CONFIG = challenger_config(CONFIG)
BAND = 0.25  # cells.pd_band_width_logit de configs/phase3.yaml
SLOW_FIXTURES = {"root", "scored"}
IDS = re.compile(r"F\d{2}Q\d\d{7}")
START = date(2002, 3, 1)


# --- Celdas y serie, sin modelos (R07) ------------------------------------------------------------------------------


def rows(day, segment, pds, defaults, age=30, aid=False, no_hpi=False):
    n = len(pds)
    return pl.DataFrame(
        {
            "snapshot_date": [day] * n,
            "segment": [segment] * n,
            "loan_age_months": pl.Series([age] * n, dtype=pl.Int16),
            "in_forbearance": pl.Series([aid] * n, dtype=pl.Boolean),
            "no_hpi": [no_hpi] * n,
            "vintage": pl.Series([2005] * n, dtype=pl.Int16),
            "property_state": ["CA"] * n,
            "pd_band": pd_band(np.log(np.array(pds) / (1 - np.array(pds))), BAND),
            "default_12m": pl.Series([1] * defaults + [0] * (n - defaults), dtype=pl.Int8),
            "pd_scorecard": pl.Series(pds, dtype=pl.Float64),
        }
    )  # fmt: skip


def quarters(year, segment, sizes, defaults=20):
    """Un trimestre por tamaño, todos con PD 0,1. `defaults` es un número para todos o uno por trimestre."""
    each = [defaults] * len(sizes) if isinstance(defaults, int) else defaults
    return [
        rows(date(year, 3 * i + 3, 1), segment, [0.1] * n, d)
        for i, (n, d) in enumerate(zip(sizes, each, strict=True))
    ]


def by_key(table):
    return {(r[0], r[1]): dict(zip(table.header, r, strict=True)) for r in table.rows}


def test_r07_known_pds_in_two_quarters():
    first, second = date(2010, 3, 1), date(2010, 6, 1)
    frames = [
        rows(first, "current", [0.1] * 100 + [0.2] * 50, 40),
        rows(first, "delinquent", [0.5] * 60, 15),
        rows(second, "current", [0.25] * 80, 20),
        rows(second, "delinquent", [0.4] * 50, 30),
    ]
    table = oe_table(pl.concat([cells_of(f) for f in frames]), START)
    assert table.header == (
        "snapshot_date", "segment", "rows", "defaults", "expected", "mean_pd", "default_rate", "oe",
    )  # fmt: skip
    assert table.rows == [
        ("2010-03-01", "current", 150, 40, 20.0, 0.133333, 0.266667, 2.0),
        ("2010-03-01", "delinquent", 60, 15, 30.0, 0.5, 0.25, 0.5),
        ("2010-06-01", "current", 80, 20, 20.0, 0.25, 0.25, 1.0),
        ("2010-06-01", "delinquent", 50, 30, 20.0, 0.4, 0.6, 1.5),
    ]


def test_the_series_starts_at_representative_from():
    frames = quarters(2001, "current", [100, 100]) + quarters(2002, "current", [100])
    cells = pl.concat([cells_of(f) for f in frames])
    assert [r[0] for r in oe_table(cells, START).rows] == ["2002-03-01"]
    assert cells["snapshot_date"].min() == date(2001, 3, 1)  # las celdas sí las tienen


def test_cells_split_by_age_aid_and_hpi():
    day = date(2010, 3, 1)
    frame = pl.concat(
        [
            rows(day, "current", [0.1] * 3, 1, age=12, aid=None),
            rows(day, "current", [0.1] * 4, 2, age=13, aid=None),
            rows(day, "current", [0.1] * 5, 0, age=400, aid=True),
            rows(day, "current", [0.1] * 6, 0, age=400, aid=False, no_hpi=True),
        ]
    )
    cells = cells_of(frame, SERIES_KEYS)
    assert cells.columns == [
        "snapshot_date", "segment", "age_year", "in_forbearance", "no_hpi", "rows", "defaults", "expected",
    ]  # fmt: skip
    found = {(r[2], r[3], r[4]): (r[5], r[6]) for r in cells.iter_rows()}
    # La cuota 12 cierra el año 0 y la 13 abre el 1. Un estado de ayuda desconocido no es "sin ayuda".
    assert found == {
        (0, None, False): (3, 1),
        (1, None, False): (4, 2),
        (10, True, False): (5, 0),
        (10, False, True): (6, 0),
    }
    assert cells["expected"].sum() == pytest.approx(1.8)


def test_a_small_cell_hides_both_segments_and_another_quarter():
    """El total del trimestre es público: con un solo segmento oculto, bastaría restar. Y también lo son los anuales."""
    frames = quarters(2010, "current", [900, 800, 700, 600])
    frames += quarters(2010, "delinquent", [100, 5, 60, 80], [30, 5, 20, 40])
    frames += quarters(2011, "current", [900]) + quarters(2011, "delinquent", [90])
    found = by_key(oe_table(pl.concat([cells_of(f) for f in frames]), START))
    small = found["2010-06-01", "delinquent"]
    assert (small["rows"], small["defaults"]) == ("<10", "<10")
    for key in (("2010-06-01", "current"), ("2010-09-01", "delinquent"), ("2010-09-01", "current")):  # fmt: skip
        assert (found[key]["rows"], found[key]["defaults"]) == ("*", "*"), key
    for (day, _), row in found.items():
        hidden = day in ("2010-06-01", "2010-09-01")
        measures = [row[c] for c in ("expected", "mean_pd", "default_rate", "oe")]
        assert (measures == [None] * 4) == hidden, day


def test_zeros_and_almost_all_defaults_are_also_protected():
    """Con 0 defaults en mora, el total público sería el de `current`; con 57 de 60, los que no impagan son 3."""
    frames = quarters(2010, "current", [900, 800], defaults=5)
    frames += quarters(2010, "delinquent", [100, 90], defaults=0)
    found = by_key(oe_table(pl.concat([cells_of(f) for f in frames]), START))
    assert found["2010-03-01", "current"]["defaults"] == "<10"
    assert found["2010-03-01", "delinquent"]["defaults"] == "*"
    frames = quarters(2010, "current", [900, 800, 700])
    frames += [rows(date(2010, 3 * i, 1), "delinquent", [0.5] * 60, d) for i, d in ((1, 57), (2, 30), (3, 31))]  # fmt: skip
    found = by_key(oe_table(pl.concat([cells_of(f) for f in frames]), START))
    assert found["2010-03-01", "delinquent"]["oe"] is None
    assert found["2010-03-01", "current"]["rows"] == "*"
    assert sum(r["oe"] is None for r in found.values()) == 4  # dos trimestres enteros


# --- Comando completo -----------------------------------------------------------------------------------------------


def whole_table(variant):
    """La tabla de `pd.validate` con filas anteriores al desarrollo (2001) y de la separación (2019), que nadie más lee."""
    table = validation_table(8_000, 4_000, variant)
    dates = pl.col("snapshot_date")
    loans = table["loan_id"].unique(maintain_order=True)
    extra = [
        table.filter(pl.col("loan_id").is_in(loans[low:high].implode())).with_columns(
            loan_id=pl.lit(prefix) + pl.col("loan_id"),
            snapshot_date=pl.date(year, dates.dt.month(), 1),
        )
        for prefix, year, low, high in (("P", 2001, 0, 600), ("G", 2019, 600, 1_200))
    ]
    gap = extra[1].filter(dates < date(2019, 12, 1))
    return pl.concat([table, extra[0], gap])


@pytest.fixture(scope="module")
def tables():
    return {v: whole_table(v) for v in ("main", "strict")}


@pytest.fixture(scope="module")
def root(tables, tmp_path_factory):
    root = tmp_path_factory.mktemp("score")
    for variant, table in tables.items():
        write_variant(root / "processed", table, variant)
    paths = (root / "processed", root / "reports", root / "models")
    train(TEST_CONFIG, *paths)
    train_challenger(TEST_CONFIG, *paths)
    return root


def copy(root, out, variants=("main", "strict")):
    """Una copia de las entradas, para no mezclar ejecuciones."""
    shutil.copytree(root / "reports", out / "reports")
    shutil.copytree(root / "models", out / "models")
    for v in variants:
        shutil.copytree(root / "processed" / "features" / f"variant={v}", out / "processed" / "features" / f"variant={v}")  # fmt: skip
    return out


def paths_of(out):
    return out / "processed", out / "reports", out / "models"


@pytest.fixture(scope="module")
def scored(root, tmp_path_factory):
    """Las dos variantes, con lo que `models/` tenía antes y lo que se vio por la terminal."""
    out = copy(root, tmp_path_factory.mktemp("scored"))
    before = contents(out / "models")
    lines = []
    summaries = {
        v: score(
            TEST_CONFIG, v, *paths_of(out), band_width=BAND, progress=lines.append
        ).summary()
        for v in ("main", "strict")
    }
    return out, before, lines, summaries


def contents(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}  # fmt: skip


def output(out, name, variant="main"):
    return pl.read_parquet(out / "processed" / name / f"variant={variant}" / "data.parquet", hive_partitioning=False)  # fmt: skip


def series(out, variant="main"):
    path = out / "reports" / f"oe_by_quarter_{variant}.csv"
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("variant", ["main", "strict"])
def test_every_row_is_scored_once(scored, tables, variant):
    found, table = output(scored[0], "pd_scores", variant), tables[variant]
    keys = ["loan_id", "snapshot_date"]
    assert found.columns == [
        *keys, "segment", "hash_bucket", "period", "split", "pd_scorecard", "score_points", "grade", "pd_challenger",
    ]  # fmt: skip
    assert found.select(*keys, "segment").sort(keys).equals(table.select(*keys, "segment").sort(keys))  # fmt: skip
    assert found.null_count().sum_horizontal().item() == 0
    order = found.select(
        pl.col("snapshot_date").dt.year().alias("year"), "segment", *keys
    )
    assert order.rows() == sorted(order.rows())


def test_periods_and_splits_cover_the_whole_table(scored):
    found = output(scored[0], "pd_scores")
    pairs = set(found.select("period", "split").unique().iter_rows())
    roles = {("development", s) for s in ("train", "calibration", "test", "unused")}
    outside = {("pre_development", "unused"), ("gap", "unused")}
    assert pairs == roles | outside | {(s, s) for s in ("oot_moratorium", "oot_normal")}
    sample = found.sample(200, seed=1)
    assert sample["hash_bucket"].to_list() == [
        hash_bucket(i) for i in sample["loan_id"]
    ]


def test_scores_are_the_ones_of_the_models(scored, tables):
    out = scored[0]
    cards, _ = load_models(TEST_CONFIG, out / "reports", out / "models")
    models = load_challengers(TEST_CONFIG, out / "reports", out / "models", cards)
    derived = [
        pl.sql_expr(sql).alias(name)
        for name, sql in DERIVED_COLUMNS.items()
        if name == "num_units_group"
    ]
    table = tables["main"].with_columns(derived)
    for segment, card in cards.items():
        keys = ["loan_id", "snapshot_date"]
        own = table.filter(pl.col("segment") == segment).sort(keys)
        found = output(out, "pd_scores").filter(pl.col("segment") == segment).sort(keys)
        pds = card.predict(own)
        np.testing.assert_allclose(found["pd_scorecard"], pds, rtol=1e-12)
        np.testing.assert_allclose(found["score_points"], score_points(card.log_odds(own), card.points))  # fmt: skip
        np.testing.assert_array_equal(found["grade"], grade(pds, card.master_scale))
        rival = models["b", segment]
        np.testing.assert_allclose(found["pd_challenger"], rival.pd(rival.score(own)))


@pytest.mark.parametrize("variant", ["main", "strict"])
def test_series_and_cells_add_up(scored, tables, variant):
    """El O/E, recalculado desde las PD guardadas, y las mismas sumas en las celdas."""
    out, table = scored[0], tables[variant]
    keys = ["snapshot_date", "segment"]
    joined = output(out, "pd_scores", variant).join(table.select("loan_id", "snapshot_date", "default_12m"), on=["loan_id", "snapshot_date"])  # fmt: skip
    wanted = joined.group_by(keys).agg(rows=pl.len(), defaults=pl.col("default_12m").cast(pl.Int64).sum(), expected=pl.col("pd_scorecard").sum())  # fmt: skip
    cells = output(out, "oe_cells", variant).group_by(keys).agg(pl.col("rows", "defaults", "expected").sum())  # fmt: skip
    both = wanted.join(cells, on=keys, suffix="_cells")
    assert both.height == wanted.height == cells.height
    assert (both["rows"] == both["rows_cells"]).all() and (both["defaults"] == both["defaults_cells"]).all()  # fmt: skip
    np.testing.assert_allclose(both["expected"], both["expected_cells"])
    truth = {
        (r[0].isoformat(), r[1]): r[2:] for r in wanted.iter_rows() if r[0] >= START
    }
    found = series(out, variant)
    assert {(r["snapshot_date"], r["segment"]) for r in found} == set(truth)
    visible = [r for r in found if r["oe"]]
    assert len(visible) > len(found) / 2
    for r in visible:
        n, defaults, expected = truth[r["snapshot_date"], r["segment"]]
        assert (int(r["rows"]), int(r["defaults"])) == (n, defaults)
        assert float(r["expected"]) == pytest.approx(expected, abs=1e-6)
        assert float(r["oe"]) == pytest.approx(defaults / expected, abs=1e-6)


@pytest.mark.parametrize("variant", ["main", "strict"])
def test_fase3_cells_match_the_rows(scored, tables, variant):
    """Las celdas ampliadas (SPEC_fase3 §2.1), recalculadas desde las PD guardadas y la tabla de variables."""
    out, table = scored[0], tables[variant]
    keys = ["loan_id", "snapshot_date"]
    columns = [
        "default_12m",
        "loan_age_months",
        "vintage",
        "property_state",
        "in_forbearance",
        "hpi_level",
    ]
    scores = output(out, "pd_scores", variant)
    rows = scores.join(table.select(*keys, *columns), on=keys).with_columns(
        no_hpi=pl.col("hpi_level") == "none"
    )
    pds = rows["pd_scorecard"].to_numpy()
    rows = rows.with_columns(pd_band=pl.Series(pd_band(np.log(pds / (1 - pds)), BAND)))
    for name, cell_keys in (
        ("oe_cells", CELL_KEYS),
        ("oe_cells_state", STATE_CELL_KEYS),
    ):
        found = output(out, name, variant)
        assert found.columns == [*cell_keys, "rows", "defaults", "expected"]
        wanted = rows.group_by(
            *[age_year().alias(k) if k == "age_year" else pl.col(k) for k in cell_keys]
        ).agg(
            rows=pl.len().cast(pl.Int64),
            defaults=pl.col("default_12m").cast(pl.Int64).sum(),
            expected=pl.col("pd_scorecard").sum(),
        )
        both = wanted.join(found, on=list(cell_keys), suffix="_cells", nulls_equal=True)
        assert both.height == wanted.height == found.height
        assert (both["rows"] == both["rows_cells"]).all() and (
            both["defaults"] == both["defaults_cells"]
        ).all()
        np.testing.assert_allclose(both["expected"], both["expected_cells"])


def test_r06_strict_uses_the_models_of_main(scored, tables):
    """Con las mismas variables, la PD es la misma aunque el default de `strict` sea otro. No se ajusta nada."""
    out, before, _, _ = scored
    assert contents(out / "models") == before
    keys = ["loan_id", "snapshot_date"]
    assert (tables["main"]["default_12m"] != tables["strict"]["default_12m"]).any()
    main_scores, strict_scores = (output(out, "pd_scores", v).sort(keys) for v in ("main", "strict"))  # fmt: skip
    assert main_scores.equals(strict_scores)
    assert series(out, "main") != series(out, "strict")


def test_the_challenger_does_not_touch_the_series(scored, root, tmp_path, monkeypatch):
    from mortgage_stress_test.pd import score as module

    monkeypatch.setattr(module, "RIVAL", "a")
    out = copy(root, tmp_path, ["main"])
    score(TEST_CONFIG, "main", *paths_of(out), band_width=BAND)
    assert series(out) == series(scored[0])
    assert not output(out, "pd_scores")["pd_challenger"].equals(output(scored[0], "pd_scores")["pd_challenger"])  # fmt: skip


def test_r03_no_ids_and_progress_by_year_and_segment(scored, tables):
    out, _, lines, summaries = scored
    years = tables["main"]["snapshot_date"].dt.year().n_unique()
    steps = [line for line in lines if line.startswith("[")]
    assert len(steps) == 2 * 2 * years  # dos variantes y dos segmentos
    assert steps[0].startswith(f"[1/{2 * years}] 2001 current")
    text = "\n".join([*lines, *summaries.values()])
    text.encode("cp1252")
    new = [out / "reports" / f"oe_by_quarter_{v}.csv" for v in ("main", "strict")]
    for content in (text, *(p.read_text(encoding="utf-8") for p in new)):
        assert not IDS.search(content)


def test_r04_identical_runs_and_no_leftovers(scored, root, tmp_path):
    out = copy(root, tmp_path, ["main"])
    leftover = out / "processed" / ".pd_scores_staging_main" / "old.parquet"
    leftover.parent.mkdir()
    leftover.write_bytes(b"de una ejecucion interrumpida")
    before = set(contents(root / "reports"))
    score(TEST_CONFIG, "main", *paths_of(out), band_width=BAND)
    assert set(contents(out / "reports")) - before == {"oe_by_quarter_main.csv"}
    assert {p.name for p in (out / "processed").iterdir()} == {"features", "pd_scores", "oe_cells", "oe_cells_state"}  # fmt: skip
    name = "oe_by_quarter_main.csv"
    assert (out / "reports" / name).read_bytes() == (scored[0] / "reports" / name).read_bytes()  # fmt: skip
    for folder in ("pd_scores", "oe_cells", "oe_cells_state"):
        assert output(out, folder).equals(output(scored[0], folder))


# --- Fallos (R05): código de salida y nada escrito ------------------------------------------------------------------


def yaml_config(tmp_path, mode="full"):
    content = yaml.safe_load((REPO / "configs" / "phase2.yaml").read_text(encoding="utf-8"))  # fmt: skip
    content["inputs"]["phase1_config"] = str(REPO / "configs" / "phase1.yaml")
    content["sampling"]["mode"] = mode
    binning = TEST_CONFIG.binning
    content["binning"].update(trends=dict(binning.trends), categorical=list(binning.categorical), binary=list(binning.binary))  # fmt: skip
    content["selection"]["psi_exempt"] = {}
    content["challenger"] = CHALLENGER_BLOCK
    phase2 = tmp_path / "phase2.yaml"
    phase2.write_text(yaml.safe_dump(content), encoding="utf-8")
    phase3 = yaml.safe_load(
        (REPO / "configs" / "phase3.yaml").read_text(encoding="utf-8")
    )
    phase3["inputs"]["phase2_config"] = str(phase2)
    path = tmp_path / "phase3.yaml"
    path.write_text(yaml.safe_dump(phase3), encoding="utf-8")
    return path


def argv(out, config, variant="main"):
    return [
        "--variant", variant, "--config", str(config), "--processed-dir", str(out / "processed"),
        "--report-dir", str(out / "reports"), "--models-dir", str(out / "models"),
    ]  # fmt: skip


def broken(case, out, table):
    """Estropea una entrada de `out`."""
    if case == "changed_model":
        path = out / "models" / "challenger_b_current.txt"
        path.write_bytes(path.read_bytes() + b" ")
    elif case == "no_model":
        (out / "models" / "scorecard_current.json").unlink()
    elif case == "no_table":
        shutil.rmtree(out / "processed" / "features")
    elif case == "no_column":
        write_variant(out / "processed", table.drop("hpi_level"), "main")
    elif case == "no_vintage":
        write_variant(out / "processed", table.drop("vintage"), "main")
    else:
        column = {
            "null_segment": "segment",
            "null_target": "default_12m",
            "null_vintage": "vintage",
        }.get(case)
        if case == "repeated_row":
            table = pl.concat([table, table.tail(1)])
        elif case == "other_segment":
            table = table.with_columns(segment=pl.lit("otro"))
        else:
            first = pl.int_range(pl.len()) == 0
            table = table.with_columns(pl.when(~first).then(pl.col(column)).alias(column))  # fmt: skip
        write_variant(out / "processed", table, "main")


@pytest.mark.parametrize(
    ("case", "code", "message"),
    [
        ("dev", 2, "sampling.mode"),
        ("changed_model", 2, "challenger_b_current.txt"),
        ("no_model", 2, "pd.train"),
        ("no_table", 2, "pd.features"),
        ("no_column", 2, "hpi_level"),
        ("no_vintage", 2, "vintage"),
        ("null_vintage", 1, "vintage"),
        ("null_segment", 1, "segment"),
        ("other_segment", 1, "segment"),
        ("null_target", 1, "default_12m"),
        ("repeated_row", 1, "repetid"),
    ],
)
def test_r05_failures_write_nothing(root, tables, tmp_path, capsys, case, code, message):  # fmt: skip
    out = copy(root, tmp_path / "out", ["main"])
    old = out / "processed" / "pd_scores" / "variant=main" / "data.parquet"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"la ejecucion anterior")
    config = yaml_config(tmp_path, mode="dev" if case == "dev" else "full")
    if case != "dev":
        broken(case, out, tables["main"])
    before = contents(out)
    assert main(argv(out, config)) == code
    captured = capsys.readouterr()
    assert message in captured.err and not IDS.search(captured.err)
    assert contents(out) == before
    assert not list((out / "processed").glob(".*"))


def test_main_returns_0_and_prints_the_summary(root, tmp_path, capsys):
    out = copy(root, tmp_path / "out", ["main"])
    assert main(argv(out, yaml_config(tmp_path))) == 0
    captured = capsys.readouterr()
    assert "oe_by_quarter_main.csv" in captured.out
    assert "2005 delinquent" in captured.err


def test_the_variant_is_required():
    with pytest.raises(SystemExit):
        main([])
