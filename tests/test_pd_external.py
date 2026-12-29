"""Descargas de series externas (docs/SPEC_fase2.md §2.1 y §11.2).

`urlopen` se sustituye por un servidor falso: ningún test sale a internet. Lo que se comprueba es lo que el código
hace con las respuestas: dónde escribe, cuándo no descarga y, sobre todo, que la clave de FRED no aparece nunca.
"""

import io
import json
import logging
import traceback
import urllib.error
from pathlib import Path

import pytest
from fixtures.pd_external import ZIP3_HEADER, write_state_csv, write_zip3_xlsx

from mortgage_stress_test.pd import external
from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.external import ExternalError, download_all
from mortgage_stress_test.pd.hpi import HpiFormatError, read_hpi_zip3

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")
KEY = "SECRETO123"


def fred_json(values: list[tuple[str, str]]) -> bytes:
    return json.dumps(
        {"observations": [{"date": d, "value": v} for d, v in values]}
    ).encode()


class FakeServer:
    """Responde según la URL y anota las peticiones. `fail` hace que FRED devuelva un error HTTP."""

    def __init__(self, tmp_path: Path, fail: bool = False):
        self.requests: list[str] = []
        self.fail = fail
        self.zip3 = write_zip3_xlsx(
            tmp_path / "src" / "zip3.xlsx", [(10, 2000, 1, 100.0), (10, 2000, 2, 101.0)]
        ).read_bytes()
        self.state = write_state_csv(
            tmp_path / "src" / "state.csv", [("OH", 2000, 1, 100.0)]
        ).read_bytes()

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requests.append(url)
        if "stlouisfed" in url:
            if self.fail:
                raise urllib.error.HTTPError(url, 400, f"Bad Request {url}", {}, None)
            return io.BytesIO(fred_json([("2000-01-07", "8.15"), ("2000-01-14", ".")]))
        if url.endswith("hpi_at_3zip.xlsx"):
            return io.BytesIO(self.zip3)
        if url.endswith("hpi_at_state.csv"):
            return io.BytesIO(self.state)
        raise AssertionError(f"URL inesperada: {url}")


@pytest.fixture
def server(tmp_path, monkeypatch):
    fake = FakeServer(tmp_path)
    monkeypatch.setattr(external, "urlopen", fake)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    return fake


def no_dotenv(tmp_path: Path) -> Path:
    return tmp_path / "no-existe.env"


def test_downloads_every_series_to_its_place(server, tmp_path):
    out = tmp_path / "external"
    download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    assert (out / "hpi" / "hpi_at_zip3.xlsx").exists()
    assert (out / "hpi" / "hpi_at_state.csv").exists()
    for series in ("MORTGAGE30US", "MORTGAGE15US"):
        csv = (out / "fred" / f"{series}.csv").read_text(encoding="utf-8")
        # El `.` de FRED (sin dato) se guarda vacío, no como texto.
        assert csv == "date,value\n2000-01-07,8.15\n2000-01-14,\n"
    assert len(server.requests) == 4


def test_meta_has_date_and_url_without_query(server, tmp_path):
    out = tmp_path / "external"
    download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    meta = json.loads(
        (out / "fred" / "MORTGAGE30US.csv.meta.json").read_text(encoding="utf-8")
    )
    assert meta["source"] == CONFIG.external.fred_base_url
    assert meta["series"] == "MORTGAGE30US"
    assert "downloaded_at" in meta
    assert "?" not in meta["source"] and KEY not in json.dumps(meta)


def test_x01_missing_key_names_the_variable_and_downloads_nothing(
    server, tmp_path, monkeypatch
):
    monkeypatch.delenv("FRED_API_KEY")
    with pytest.raises(ExternalError, match="FRED_API_KEY"):
        download_all(
            CONFIG, tmp_path / "external", refresh=False, env_file=no_dotenv(tmp_path)
        )
    assert server.requests == []


def test_key_is_read_from_the_env_file(server, tmp_path, monkeypatch):
    monkeypatch.delenv("FRED_API_KEY")
    env_file = tmp_path / ".env"
    env_file.write_text('# comentario\nOTRA=1\nFRED_API_KEY="DESDE_ENV"\n')
    download_all(CONFIG, tmp_path / "external", refresh=False, env_file=env_file)
    assert any("DESDE_ENV" in url for url in server.requests)


def test_x02_http_error_never_shows_the_key(tmp_path, monkeypatch, capsys, caplog):
    monkeypatch.setattr(external, "urlopen", FakeServer(tmp_path, fail=True))
    monkeypatch.setenv("FRED_API_KEY", KEY)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ExternalError) as error:
        download_all(
            CONFIG, tmp_path / "external", refresh=False, env_file=no_dotenv(tmp_path)
        )
    assert KEY not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__
    assert "400" in str(error.value)
    out = capsys.readouterr()
    assert KEY not in out.out + out.err + caplog.text
    # Nada a medias en disco.
    assert not list((tmp_path / "external").rglob("*.tmp"))


def test_x02_broken_url_never_shows_the_key():
    """Un espacio en la URL de FRED hace que `http.client` falle antes de conectar y repita la URL, con la clave."""
    url = f"https://api.stlouisfed.org/fred/ series?api_key={KEY}"
    with pytest.raises(ExternalError, match="InvalidURL") as error:
        external._fetch(url, 5, "FRED X", secret=KEY)
    assert KEY not in "".join(traceback.format_exception(error.value))


def test_x02_main_returns_2_without_the_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(external, "urlopen", FakeServer(tmp_path, fail=True))
    monkeypatch.setenv("FRED_API_KEY", KEY)
    code = external.main(
        [
            "--external-dir",
            str(tmp_path / "external"),
            "--env-file",
            str(no_dotenv(tmp_path)),
        ]
    )
    out = capsys.readouterr()
    assert code == 2
    assert KEY not in out.out + out.err


def test_x03_existing_file_is_not_downloaded_again(server, tmp_path):
    out = tmp_path / "external"
    download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    server.requests.clear()
    statuses = download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    assert server.requests == []
    assert all(status.skipped for status in statuses)
    download_all(CONFIG, out, refresh=True, env_file=no_dotenv(tmp_path))
    assert len(server.requests) == 4


def test_x03_key_not_needed_when_nothing_is_downloaded(server, tmp_path, monkeypatch):
    out = tmp_path / "external"
    download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    monkeypatch.delenv("FRED_API_KEY")
    download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))


def test_x04_zip3_keeps_leading_zeros(tmp_path):
    """FHFA guarda el zip3 como número: 6 debe leerse como `006`, no como `6`."""
    path = write_zip3_xlsx(
        tmp_path / "zip3.xlsx", [(6, 2000, 1, 100.0), (10, 2000, 1, 100.0)]
    )
    assert read_hpi_zip3(path)["geo"].to_list() == ["006", "010"]


def test_zip3_empty_cells_are_dropped(tmp_path):
    path = write_zip3_xlsx(
        tmp_path / "zip3.xlsx", [(10, 2000, 1, None), (10, 2000, 2, 100.0)]
    )
    frame = read_hpi_zip3(path)
    assert frame["qidx"].to_list() == [2000 * 4 + 1]


def test_changed_fhfa_layout_is_a_clear_error(tmp_path):
    header = (*ZIP3_HEADER[:3], "Index (SA)", ZIP3_HEADER[4])
    path = write_zip3_xlsx(tmp_path / "zip3.xlsx", [(10, 2000, 1, 1.0)], header)
    with pytest.raises(HpiFormatError, match="cabecera"):
        read_hpi_zip3(path)


def test_invalid_download_is_not_published(tmp_path, monkeypatch):
    """Si FHFA cambia el formato, el fichero nuevo no sustituye al anterior."""
    fake = FakeServer(tmp_path)
    fake.zip3 = b"esto no es un xlsx"
    monkeypatch.setattr(external, "urlopen", fake)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    out = tmp_path / "external"
    with pytest.raises(ExternalError, match="hpi_at_zip3"):
        download_all(CONFIG, out, refresh=False, env_file=no_dotenv(tmp_path))
    assert not (out / "hpi" / "hpi_at_zip3.xlsx").exists()
    assert not list(out.rglob("*.tmp"))
