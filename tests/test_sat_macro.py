"""Series macro y variables de la Fase 3 (docs/SPEC_fase3.md §2.2 y §11.2, Z01-Z05).

Todo con series inventadas: `urlopen` se sustituye por un servidor falso y ningún test sale a internet.
"""

import json
import logging
import math
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from fixtures import satellite as fx

from mortgage_stress_test.pd import external as pd_external
from mortgage_stress_test.pd.external import ExternalError
from mortgage_stress_test.satellite import external
from mortgage_stress_test.satellite.config import load_phase3_config
from mortgage_stress_test.satellite.external import download_all
from mortgage_stress_test.satellite.macro import (
    MacroDataError,
    MissingSeriesError,
    load_macro,
    load_state_series,
    macro_variables,
    months_per_quarter,
    quarter_of,
    read_fed,
    read_fred,
)

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
STATES = CONFIG.phase2.features.classified_states
KEY = "SECRETO123"
Q0 = quarter_of(date(2006, 3, 1))


def series(start: int = Q0, **columns: list) -> pl.DataFrame:
    length = len(next(iter(columns.values())))
    return pl.DataFrame(
        {"qidx": [start + i for i in range(length)], **columns},
        schema_overrides={"qidx": pl.Int32, **dict.fromkeys(columns, pl.Float64)},
    )


def row(frame: pl.DataFrame, qidx: int) -> dict:
    return frame.row(by_predicate=pl.col("qidx") == qidx, named=True)


def test_quarter_of_is_the_fhfa_index():
    assert quarter_of(date(2025, 12, 1)) == 2025 * 4 + 3
    assert quarter_of(date(2026, 3, 1)) == 2026 * 4


# --- Lectores ------------------------------------------------------------------------------------------------------


def test_z01_quarter_with_a_missing_month(tmp_path):
    path = fx.write_fred_csv(
        tmp_path / "UNRATE.csv",
        [("2025-10-01", "."), ("2025-11-01", "4.6"), ("2025-12-01", "4.4")],
    )
    frame = read_fred(path, "unemp")
    assert frame.columns == ["qidx", "unemp"]
    assert frame.row(0) == (quarter_of(date(2025, 12, 1)), pytest.approx(4.5))


def test_fred_reader_rejects_a_changed_layout(tmp_path):
    path = tmp_path / "UNRATE.csv"
    path.write_text("DATE,UNRATE\n2025-11-01,4.6\n", encoding="utf-8")
    with pytest.raises(MacroDataError, match="date,value"):
        read_fred(path, "unemp")
    path.write_text("date,value\n2025-11-01,x\n", encoding="utf-8")
    with pytest.raises(MacroDataError, match="UNRATE"):
        read_fred(path, "unemp")


def test_fed_reader_reads_quarters_and_blanks(tmp_path):
    values = fx.history_row
    path = fx.write_fed_csv(
        tmp_path / "hist.csv",
        fx.fed_text(
            "Actual",
            [(1988, 3), (1988, 4)],
            lambda y, q: (
                {**values(y, q), "BBB corporate yield": None}
                if q == 3
                else values(y, q)
            ),
        ),
    )
    frame = read_fed(path)
    assert frame["qidx"].to_list() == [1988 * 4 + 2, 1988 * 4 + 3]
    assert frame["spread"][0] is None
    last = fx.history_row(1988, 4)
    assert frame["spread"][1] == pytest.approx(
        last["BBB corporate yield"] - last["10-year Treasury yield"]
    )
    assert frame["unemp"][1] == last["Unemployment rate"]
    assert frame["hpi"][1] == last["House Price Index (Level)"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (fx.fed_text("Actual", [(2000, 1)], fx.history_row,
                     fx.FED_HEADER.replace("Mortgage rate", "Mortgage yield")), "Mortgage rate"),
        (fx.fed_text("Actual", [(2000, 1), (2000, 3)], fx.history_row), "seguidos"),
        (fx.fed_text("Actual", [], fx.history_row), "ninguna fila"),
    ],
)  # fmt: skip
def test_fed_reader_rejects_a_changed_layout(tmp_path, text, message):
    path = fx.write_fed_csv(tmp_path / "hist.csv", text)
    with pytest.raises(MacroDataError, match=message):
        read_fed(path)


# --- Variables -----------------------------------------------------------------------------------------------------


def test_z02_hand_case():
    frame = series(
        unemp=[4.0, 4.5, 5.0, 6.0, 8.0, 9.0],
        hpi=[100.0, 101.0, 99.0, 95.0, 90.0, 88.0],
    )
    out = row(macro_variables(frame, (-1, 3)), Q0 + 1)
    assert out["unemp_level"] == pytest.approx((4.0 + 4.5 + 5.0 + 6.0 + 8.0) / 5)
    assert out["unemp_change"] == pytest.approx(8.0 - 4.0)
    assert out["hpi_growth"] == pytest.approx(math.log(90 / 100))


def test_z03_incomplete_window_is_null():
    frame = series(
        unemp=[4.0, 4.5, 5.0, 6.0, 8.0, 9.0],
        hpi=[100.0, 101.0, 99.0, 95.0, 90.0, 88.0],
    )
    out = macro_variables(frame, (-1, 3))
    for qidx in (Q0, Q0 + 3, Q0 + 5):  # sin t−1, o sin t+3
        assert row(out, qidx)["unemp_level"] is None
        assert row(out, qidx)["unemp_change"] is None
        assert row(out, qidx)["hpi_growth"] is None


def test_z03_gap_inside_the_window_nulls_that_source_only():
    """El hueco está en medio: el cambio tendría los dos extremos, pero la spec no recorta la ventana (§2.2)."""
    frame = series(
        unemp=[4.0, 4.5, None, 6.0, 8.0], hpi=[100.0, 101.0, 99.0, 95.0, 90.0]
    )
    out = row(macro_variables(frame, (-1, 3)), Q0 + 1)
    assert out["unemp_level"] is None and out["unemp_change"] is None
    assert out["hpi_growth"] == pytest.approx(math.log(90 / 100))
    # Un trimestre que ni siquiera tiene fila cuenta igual que uno vacío.
    holed = frame.filter(pl.col("qidx") != Q0 + 2)
    assert row(macro_variables(holed, (-1, 3)), Q0 + 1)["unemp_change"] is None


@pytest.mark.parametrize("window", [(0, 4), (-2, 2), (-1, 3)])
def test_z04_level_uses_the_same_window_as_the_change(window):
    values = [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0, 256.0]
    out = row(macro_variables(series(unemp=values), window), Q0 + 3)
    inside = values[3 + window[0] : 3 + window[1] + 1]
    assert out["unemp_level"] == pytest.approx(sum(inside) / len(inside))
    assert out["unemp_change"] == pytest.approx(inside[-1] - inside[0])


def test_alternative_variables_by_hand():
    frame = series(
        gdp_growth=[1.0, 2.0, 3.0, -4.0, 5.0],
        mortgage_rate=[6.0, 6.5, 7.0, 6.0, 7.5],
        spread=[1.0, 1.5, 2.0, 2.5, 3.0],
    )
    out = row(macro_variables(frame, (-1, 3)), Q0 + 1)
    assert out["gdp_growth"] == pytest.approx(1.4)
    assert out["mortgage_rate_change"] == pytest.approx(1.5)
    assert out["bbb_spread"] == pytest.approx(2.0)


def test_states_do_not_borrow_each_other_quarters():
    frame = pl.concat(
        [
            series(unemp=[1.0, 2.0, 3.0]).with_columns(geo=pl.lit("OH")),
            series(unemp=[10.0, 20.0, 30.0]).with_columns(geo=pl.lit("TX")),
        ]
    )
    out = macro_variables(frame, (-1, 1))
    assert out.columns[:2] == ["geo", "qidx"]
    middle = out.filter(pl.col("qidx") == Q0 + 1).sort("geo")
    assert middle["unemp_level"].to_list() == [2.0, 20.0]
    assert out.filter(pl.col("qidx") != Q0 + 1)["unemp_level"].null_count() == 4


# --- Cobertura -----------------------------------------------------------------------------------------------------


def test_load_macro_reads_a_complete_directory(tmp_path):
    macro = load_macro(CONFIG, fx.write_external(tmp_path, STATES))
    assert macro.observed.columns == ["qidx", "unemp", "hpi"]
    q4 = row(macro.observed, quarter_of(date(2025, 12, 1)))
    # Octubre de 2025 no existe: media de noviembre y diciembre (Z01 sobre los ficheros).
    assert q4["unemp"] == pytest.approx(
        (fx.unemployment(2025, 11) + fx.unemployment(2025, 12)) / 2
    )
    assert set(macro.scenarios) == {"baseline", "severely_adverse"}


@pytest.mark.parametrize(
    ("name", "drop", "message"),
    [
        # El primer trimestre que necesita una ventana t−2 sobre 2002T1.
        ("fred/UNRATE.csv", ("2001-07-01", "2001-08-01", "2001-09-01"), "2001T3"),
        # El último que necesita una ventana t+4 sobre 2025T2.
        ("fred/USSTHPI.csv", ("2026-04-01",), "2026T2"),
    ],
)
def test_missing_quarter_is_a_data_error(tmp_path, name, drop, message):
    directory = fx.write_external(tmp_path, STATES)
    path = directory / name
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if line.split(",")[0] not in drop]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    with pytest.raises(MacroDataError, match=message):
        load_macro(CONFIG, directory)


def test_scenario_that_ends_early_is_a_data_error(tmp_path):
    directory = fx.write_external(tmp_path, STATES)
    fx.write_fed_csv(
        directory / "fed" / fx.FED_FILES["baseline"],
        fx.fed_text("Supervisory Baseline", [(2026, 1), (2026, 2)], fx.scenario_row("baseline")),
    )  # fmt: skip
    with pytest.raises(MacroDataError, match="2026T3"):
        load_macro(CONFIG, directory)


def test_missing_file_names_the_command(tmp_path):
    directory = fx.write_external(tmp_path, STATES)
    (directory / "fred" / "UNRATE.csv").unlink()
    with pytest.raises(MissingSeriesError, match=r"UNRATE\.csv.*satellite\.external"):
        load_macro(CONFIG, directory)


def test_state_series_join_unemployment_and_fhfa(tmp_path):
    directory = fx.write_external(tmp_path, STATES)
    frame = load_state_series(CONFIG, directory)
    assert frame.columns == ["geo", "qidx", "unemp", "hpi"]
    assert frame["geo"].unique().sort().to_list() == sorted(STATES)
    out = frame.row(
        by_predicate=(pl.col("geo") == STATES[1])
        & (pl.col("qidx") == quarter_of(date(2007, 3, 1))),
        named=True,
    )
    assert out["hpi"] == fx.fhfa_index(2007, 1) + 1


@pytest.mark.slow
@pytest.mark.parametrize("row_written", [True, False])
def test_october_2025_gap_nulls_no_window(tmp_path, row_written):
    """El BLS no publicó el paro de octubre de 2025, ni el nacional ni el estatal. FRED puede traerlo como fila vacía o
    no traerlo: en los dos casos 2025T4 es la media de noviembre y diciembre y ninguna ventana queda nula."""
    directory = fx.write_external(tmp_path, STATES)
    if not row_written:
        for path in (directory / "fred").glob("*UR*.csv"):
            text = path.read_text(encoding="utf-8")
            assert "2025-10-01,\n" in text
            path.write_text(text.replace("2025-10-01,\n", ""), encoding="utf-8")
    q4 = quarter_of(date(2025, 12, 1))
    expected = (fx.unemployment(2025, 11) + fx.unemployment(2025, 12)) / 2
    observed = load_macro(CONFIG, directory).observed
    states = load_state_series(CONFIG, directory)
    for frame, size in ((observed, 1), (states, len(STATES))):
        gap = frame.filter(pl.col("qidx") == q4)["unemp"]
        assert gap.len() == size
        assert gap.to_list() == pytest.approx([expected] * size)
        # Los snapshots 2025T1 y 2025T2 (los últimos de la estimación) y 2025T4 (el de partida) pasan por 2025T4.
        out = macro_variables(frame, (-1, 3)).filter(
            pl.col("qidx").is_in([q4 - 3, q4 - 2])
        )
        assert out.height == 2 * size
        assert out["unemp_level"].null_count() == out["unemp_change"].null_count() == 0


@pytest.mark.slow
def test_summary_lists_the_incomplete_quarters(server, tmp_path, capsys):
    """El último trimestre puede estar a medias y 2025T4 no tiene octubre: se avisa, sin cambiar ninguna regla."""
    partial_quarter = [("2026-10-01", "4.0"), ("2026-11-01", "4.2")]
    server.fred["UNRATE"] = fx.monthly_observations() + partial_quarter
    server.fred[f"{STATES[0]}UR"] = fx.monthly_observations() + partial_quarter[:1]
    code = external.main(
        [
            "--config",
            str(REPO / "configs" / "phase3.yaml"),
            "--external-dir",
            str(tmp_path / "external"),
            "--env-file",
            str(tmp_path / "no-existe.env"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "UNRATE: 2025T4 (2 meses), 2026T4 (2 meses, fuera de las ventanas)" in out
    assert f"2025T4 (2 meses, {len(STATES)} series)" in out
    assert "2026T4 (1 mes, 1 serie, fuera de las ventanas)" in out


def test_months_per_quarter(tmp_path):
    path = fx.write_fred_csv(
        tmp_path / "UNRATE.csv",
        [("2025-07-01", "4"), ("2025-08-01", "4"), ("2025-09-01", "4"), ("2025-10-01", "."), ("2025-11-01", "4")],
    )  # fmt: skip
    q3 = quarter_of(date(2025, 9, 1))
    assert months_per_quarter(path) == {q3: 3, q3 + 1: 1}


# --- Descarga ------------------------------------------------------------------------------------------------------


@pytest.fixture
def server(monkeypatch):
    fake = fx.FakeServer()
    monkeypatch.setattr(pd_external, "urlopen", fake)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    return fake


def download(directory: Path, *, refresh: bool = False):
    return download_all(
        CONFIG, directory, refresh=refresh, env_file=directory / "no-existe.env"
    )


@pytest.mark.slow
def test_download_writes_every_series_and_is_idempotent(server, tmp_path):
    out = tmp_path / "external"
    statuses = download(out)
    assert len(statuses) == len(server.requests) == 2 + len(STATES) + 3
    for name in ("UNRATE", "USSTHPI", *(f"{s}UR" for s in STATES)):
        assert (out / "fred" / f"{name}.csv").exists()
    for filename in fx.FED_FILES.values():
        assert (out / "fed" / filename).exists()
        assert (out / "fed" / f"{filename}.meta.json").exists()
    meta = json.loads((out / "fred" / "UNRATE.csv.meta.json").read_text("utf-8"))
    assert meta["source"] == CONFIG.phase2.external.fred_base_url
    assert meta["series"] == "UNRATE" and "downloaded_at" in meta
    assert not any(
        KEY in p.read_text("utf-8") for p in out.rglob("*") if p.is_file()
    )  # fmt: skip

    server.requests.clear()
    assert all(status.skipped for status in download(out))
    assert server.requests == []
    download(out, refresh=True)
    assert len(server.requests) == len(statuses)


def test_missing_key_downloads_nothing_at_all(server, tmp_path, monkeypatch):
    monkeypatch.delenv("FRED_API_KEY")
    with pytest.raises(ExternalError, match="FRED_API_KEY"):
        download(tmp_path / "external")
    assert server.requests == []


def test_z05_fred_error_never_shows_the_key(server, tmp_path, capsys, caplog):
    server.fail = True
    caplog.set_level(logging.DEBUG)
    code = external.main(
        [
            "--config",
            str(REPO / "configs" / "phase3.yaml"),
            "--external-dir",
            str(tmp_path / "external"),
            "--env-file",
            str(tmp_path / "no-existe.env"),
        ]
    )
    out = capsys.readouterr()
    assert code == 2
    assert "400" in out.err
    assert KEY not in out.out + out.err + caplog.text
    assert not list((tmp_path / "external").rglob("*.tmp"))


@pytest.mark.slow
def test_bad_fed_file_keeps_the_previous_one(server, tmp_path):
    out = tmp_path / "external"
    download(out)
    target = out / "fed" / fx.FED_FILES["severely_adverse"]
    before = target.read_bytes()
    server.fed["severely_adverse"] = "<html>página de error</html>".encode(
        "ascii", "replace"
    ).decode()
    with pytest.raises(ExternalError, match="severely_adverse"):
        download(out, refresh=True)
    assert target.read_bytes() == before
    assert not list(out.rglob("*.tmp*"))


def test_truncated_fred_series_is_not_published(server, tmp_path):
    server.fred["UNRATE"] = [("2020-01-01", "3.5")]
    out = tmp_path / "external"
    with pytest.raises(ExternalError, match="UNRATE"):
        download(out)
    assert not (out / "fred" / "UNRATE.csv").exists()


@pytest.mark.slow
def test_main_prints_the_public_facts_to_check(server, tmp_path, capsys):
    code = external.main(
        [
            "--config",
            str(REPO / "configs" / "phase3.yaml"),
            "--external-dir",
            str(tmp_path / "external"),
            "--env-file",
            str(tmp_path / "no-existe.env"),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    jump = fx.history_row(2025, 4)["House Price Index (Level)"]
    assert "2025T4" in out and f"{jump:.1f}" in out
    # El adverso sintético sube 0,4 puntos por trimestre: máximo en h = 13 (2029T1).
    assert f"{4.5 + 13 * 0.4:.1f} (2029T1)" in out
    assert KEY not in out
