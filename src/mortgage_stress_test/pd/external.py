"""Descarga del HPI de FHFA y del PMMS de FRED a data/external/ (docs/SPEC_fase2.md §2.1).

    uv run python -m mortgage_stress_test.pd.external [--refresh]

Reglas:
- **Idempotente:** si un fichero ya existe, no se vuelve a descargar salvo con `--refresh`. Junto a cada uno se guarda
  `<fichero>.meta.json` con la fecha de descarga, porque FHFA y FRED revisan sus series (§2.3).
- **Todo o nada por fichero:** se descarga a `.tmp`, se comprueba que se puede leer con los lectores de `pd.hpi` y solo
  entonces sustituye al anterior. Si FHFA cambia el formato, el fichero viejo sigue intacto.
- **La clave de FRED no sale nunca** del proceso: se lee de la variable de entorno (o de `.env`), se mete en la URL
  solo dentro de la petición y ningún mensaje ni fichero la incluye. Los errores de `urllib` llevan la URL completa
  (con la clave) en sus atributos y en su traceback; por eso se capturan y se relanzan con un mensaje propio y
  `from None`, que corta la cadena de excepciones.
"""

import argparse
import json
import os
import sys
import urllib.error
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.pd.config import Phase2Config, load_phase2_config
from mortgage_stress_test.pd.hpi import (
    HpiFormatError,
    read_hpi_state,
    read_hpi_zip3,
    read_pmms,
)

# Nombre genérico: no identifica a quien descarga (ni nombre ni correo).
USER_AGENT = "mortgage-stress-test/0.1 (python-urllib)"
HPI_DIR, FRED_DIR = "hpi", "fred"
HPI_ZIP3_FILE, HPI_STATE_FILE = "hpi_at_zip3.xlsx", "hpi_at_state.csv"
REDACTED = "***"


class ExternalError(RuntimeError):
    """No se pudo obtener una serie externa. El mensaje nunca contiene la clave de FRED."""


@dataclass(frozen=True, slots=True)
class ExternalPaths:
    """Dónde quedan las series descargadas. `pd.features` las lee de aquí."""

    hpi_zip3: Path
    hpi_state: Path
    pmms: dict[int, Path]  # plazo en años (30, 15) -> CSV


def external_paths(config: Phase2Config, external_dir: Path) -> ExternalPaths:
    series = config.external.fred_series
    return ExternalPaths(
        hpi_zip3=external_dir / HPI_DIR / HPI_ZIP3_FILE,
        hpi_state=external_dir / HPI_DIR / HPI_STATE_FILE,
        pmms={
            30: external_dir / FRED_DIR / f"{series['term_30']}.csv",
            15: external_dir / FRED_DIR / f"{series['term_15']}.csv",
        },
    )


@dataclass(frozen=True, slots=True)
class DownloadStatus:
    name: str
    path: Path
    skipped: bool  # ya existía y no se pidió --refresh


# --- Clave de FRED -------------------------------------------------------------------------------------------------


def _read_env_file(path: Path) -> dict[str, str]:
    """Lector mínimo de `.env` (`NOMBRE=valor`, comillas opcionales, `#` comenta). Nada se imprime."""
    if not path.is_file():
        return {}
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[name] = value
    return values


def fred_api_key(env_name: str, env_file: Path) -> str:
    """La clave de la variable de entorno o, si no está, de `.env`. La variable de entorno manda."""
    key = os.environ.get(env_name) or _read_env_file(env_file).get(env_name)
    if not key:
        raise ExternalError(
            f"Falta la clave de FRED: define la variable de entorno {env_name} (por ejemplo, en el fichero "
            f".env: {env_name}=tu_clave). Se pide gratis en https://fred.stlouisfed.org/docs/api/api_key.html"
        )
    return key


def _redact(text: str, secret: str | None) -> str:
    """Última barrera: aunque un mensaje se construyera mal, la clave no saldría."""
    return text.replace(secret, REDACTED) if secret else text


# --- Descarga ------------------------------------------------------------------------------------------------------


def _fetch(url: str, timeout: int, label: str, secret: str | None = None) -> bytes:
    """GET de `url`. Los errores se describen por `label` y código, nunca por la URL."""
    try:
        with urlopen(
            Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout
        ) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        message = f"{label}: el servidor respondió HTTP {error.code}"
    except Exception as error:  # noqa: BLE001
        # Cualquiera, no solo los de red: una URL mal escrita lanza `http.client.InvalidURL` o `ValueError`, y su texto
        # lleva la URL entera, con la clave.
        message = f"{label}: no se pudo conectar ({type(error).__name__})"
    raise ExternalError(_redact(message, secret)) from None


def _fred_csv(payload: bytes, label: str) -> str:
    """JSON de FRED → CSV `date,value`. El `.` de FRED (sin dato) queda vacío."""
    try:
        observations = json.loads(payload)["observations"]
        lines = ["date,value"]
        for item in observations:
            value = item["value"]
            lines.append(
                f"{date.fromisoformat(item['date']).isoformat()},{'' if value == '.' else value}"
            )
    except (ValueError, KeyError, TypeError):
        raise ExternalError(
            f"{label}: FRED no devolvió observaciones con el formato esperado"
        ) from None
    return "\n".join(lines) + "\n"


def _publish(content: bytes, final: Path, validate, meta: dict[str, str]) -> None:
    """Escribe en `.tmp`, valida y sustituye de forma atómica. Si algo falla, no queda nada a medias."""
    final.parent.mkdir(parents=True, exist_ok=True)
    # El temporal conserva la extensión: openpyxl se niega a abrir un Excel que no acabe en .xlsx.
    temporary = final.with_name(f".{final.stem}.tmp{final.suffix}")
    try:
        temporary.write_bytes(content)
        try:
            validate(temporary)
        except HpiFormatError as error:
            detail = str(error).replace(temporary.name, final.name)
            raise ExternalError(
                f"descarga no válida, se conserva la anterior: {detail}"
            ) from None
        meta_tmp = final.with_name(f".{final.name}.meta.json.tmp")
        meta_tmp.write_text(json.dumps({**meta, "downloaded_at": date.today().isoformat()}, indent=2) + "\n",
                            encoding="utf-8")  # fmt: skip
        os.replace(temporary, final)
        os.replace(meta_tmp, final.with_name(f"{final.name}.meta.json"))
    finally:
        temporary.unlink(missing_ok=True)
        final.with_name(f".{final.name}.meta.json.tmp").unlink(missing_ok=True)


def download_all(
    config: Phase2Config, external_dir: Path, *, refresh: bool, env_file: Path
) -> list[DownloadStatus]:
    """Descarga lo que falte (o todo, con `refresh`). Devuelve qué se hizo con cada fichero."""
    paths = external_paths(config, external_dir)
    ext = config.external
    fred_ids = {30: ext.fred_series["term_30"], 15: ext.fred_series["term_15"]}
    pending_fred = [
        term for term, path in paths.pmms.items() if refresh or not path.exists()
    ]
    # La clave se comprueba ANTES de descargar nada: un error a mitad dejaría las series desparejadas.
    key = fred_api_key(ext.fred_api_key_env, env_file) if pending_fred else None

    statuses = []
    for name, url, path, validate in (
        ("hpi_at_zip3", ext.hpi_zip3_url, paths.hpi_zip3, read_hpi_zip3),
        ("hpi_at_state", ext.hpi_state_url, paths.hpi_state, read_hpi_state),
    ):
        if path.exists() and not refresh:
            statuses.append(DownloadStatus(name, path, skipped=True))
            continue
        content = _fetch(url, ext.timeout_seconds, f"FHFA {name}")
        try:
            _publish(content, path, validate, {"source": url})
        except ExternalError as error:
            raise ExternalError(f"{name}: {error}") from None
        statuses.append(DownloadStatus(name, path, skipped=False))

    for term, path in paths.pmms.items():
        series_id = fred_ids[term]
        if term not in pending_fred:
            statuses.append(DownloadStatus(series_id, path, skipped=True))
            continue
        query = urlencode({"series_id": series_id, "api_key": key, "file_type": "json"})
        label = f"FRED {series_id}"
        payload = _fetch(
            f"{ext.fred_base_url}?{query}", ext.timeout_seconds, label, secret=key
        )
        content = _fred_csv(payload, label).encode("utf-8")
        _publish(
            content, path, read_pmms, {"source": ext.fred_base_url, "series": series_id}
        )
        statuses.append(DownloadStatus(series_id, path, skipped=False))
    return statuses


# --- Terminal ------------------------------------------------------------------------------------------------------


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.pd.external",
        description="Descarga el HPI de FHFA (zip3 y estado) y el PMMS de FRED a data/external/.",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="descarga de nuevo aunque el fichero exista",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase2.yaml"))
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Devuelve 0 si todas las series están en disco y 2 si alguna no se pudo obtener."""
    args = _parse_args(argv)
    try:
        config = load_phase2_config(args.config)
        statuses = download_all(
            config, args.external_dir, refresh=args.refresh, env_file=args.env_file
        )
    except (ConfigError, ExternalError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(
            f"Error: no se pudo escribir en {args.external_dir} ({error.strerror})",
            file=sys.stderr,
        )
        return 2
    for status in statuses:
        action = (
            "ya existía (usa --refresh para actualizarla)"
            if status.skipped
            else "descargada"
        )
        print(f"  {status.name:<14} {action}: {status.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
