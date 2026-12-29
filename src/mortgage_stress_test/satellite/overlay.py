"""Overlay de las ayudas (docs/SPEC_fase3.md §7.4, decisión 85).

La scorecard no tiene ninguna variable de ayuda (forbearance): trata a un préstamo en moratoria como a cualquier otro con su
mora. El overlay mide cuánto se equivocó por eso en la moratoria de la COVID, por segmento y **en logit**, para poder sumarlo
a la PD estresada igual que el índice del ciclo.

`δ(grupo)` es el desplazamiento que hace que las PD del grupo sumen sus defaults: `Σ sigmoide(logit(PD_i) + δ) = defaults`.
El overlay es `δ(con ayuda) − δ(sin ayuda)`: restar el de las filas sin ayuda quita el error general de la scorecard en ese
periodo y deja solo el de la ayuda.

Es la única parte de la Fase 3 (junto con las celdas) que lee filas de préstamos, y solo publica los desplazamientos.
"""

import csv
import tempfile
from pathlib import Path

import duckdb
import numpy as np
import polars as pl
from scipy.optimize import brentq
from scipy.special import expit

from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.data.target import PARQUET_NAME
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.pd.features import features_partition
from mortgage_stress_test.pd.sampling import read_frame
from mortgage_stress_test.pd.score import SCORES
from mortgage_stress_test.satellite.config import Phase3Config

VARIANT = "main"  # la cartera y la Fase 4 usan `main`
PERIOD = "oot_moratorium"
PHASE2_FILE = "overlay.csv"
DUCKDB_MEMORY = "1GB"
SHIFT_BOUNDS = (-50.0, 50.0)
EXPECTED_TOLERANCE = 1e-6  # relativa: overlay.csv viene redondeado a 6 decimales


class OverlayError(ValueError):
    """Las filas de la moratoria no cuadran con la Fase 2 o no admiten un desplazamiento (código 1)."""


class MissingInputError(FileNotFoundError):
    """Falta una salida de la Fase 2 (código 2)."""


def solve_shift(log_odds: np.ndarray, defaults: float) -> float:
    """El `δ` con `Σ sigmoide(log_odds + δ) = defaults`. La suma crece con `δ`, así que la solución es única."""
    log_odds = np.sort(
        np.asarray(log_odds, dtype=float)
    )  # orden fijo: el resultado no depende de la lectura
    if not 0 < defaults < len(log_odds):
        raise OverlayError(
            "un grupo sin ningún default, o con todos, no tiene desplazamiento finito"
        )
    return float(brentq(lambda delta: expit(log_odds + delta).sum() - defaults, *SHIFT_BOUNDS, xtol=1e-12))  # fmt: skip


def pd_with_aid(
    x: np.ndarray,
    aided: np.ndarray,
    h: int,
    overlay: float,
    *,
    share: float = 0.0,
    aid_quarters: int = 0,
) -> np.ndarray:
    """La PD estresada con el overlay, para la Fase 4. `x` es el logit ya estresado (scorecard, índice, edad y cosecha).

    Las filas que **ya** están en ayuda llevan el overlay en todos los escenarios y trimestres. El «adverso con ayudas» añade
    `aid_quarters > 0`: en los trimestres 1 a `aid_quarters`, una proporción `share` de las demás también lo recibe (§7.4).
    """
    shifted, plain = expit(x + overlay), expit(x)
    if 1 <= h <= aid_quarters:
        plain = (1 - share) * plain + share * shifted
    return np.where(aided, shifted, plain)


# --- Datos ----------------------------------------------------------------------------------------------------------


def read_moratorium(processed_dir: Path, config: Phase3Config) -> pl.DataFrame:
    """`segment, pd, y, aided` de las filas del OOT moratoria: la PD de `pd.score` cruzada con la tabla de variables."""
    scores = processed_dir / SCORES / f"variant={VARIANT}" / PARQUET_NAME
    features = features_partition(processed_dir, VARIANT) / PARQUET_NAME
    for path, command in ((scores, "pd.score"), (features, "pd.features")):
        if not path.is_file():
            raise MissingInputError(
                f"No existe {path}: ejecuta antes uv run python -m mortgage_stress_test.{command} --variant {VARIANT}"
            )
    period = config.phase2.periods.oot_moratorium
    dates = f"snapshot_date BETWEEN DATE '{period.start}' AND DATE '{period.end}'"
    with tempfile.TemporaryDirectory(dir=processed_dir) as work, duckdb.connect() as connection:  # fmt: skip
        connection.execute(f"SET memory_limit = {literal(DUCKDB_MEMORY)}")
        connection.execute(f"SET temp_directory = {literal(Path(work))}")
        connection.execute("SET enable_progress_bar = false")
        return read_frame(
            connection,
            f"""SELECT s.segment, s.pd_scorecard AS pd, f.default_12m AS y,
                       coalesce(CAST(f.in_forbearance AS BOOLEAN), false) AS aided
                FROM (SELECT loan_id, snapshot_date, segment, pd_scorecard FROM read_parquet({literal(scores)})
                      WHERE period = {literal(PERIOD)} AND {dates}) AS s
                JOIN (SELECT loan_id, snapshot_date, default_12m, in_forbearance FROM read_parquet({literal(features)})
                      WHERE {dates}) AS f
                USING (loan_id, snapshot_date)""",
        )


def read_phase2(pd_report_dir: Path) -> dict[tuple[str, bool], tuple[int, int, float]]:
    """`(segmento, en ayuda) → (filas, defaults, PD sumada)` del `overlay.csv` publicado en la Fase 2."""
    path = pd_report_dir / PHASE2_FILE
    if not path.is_file():
        raise MissingInputError(
            f"No existe {path}: ejecuta antes uv run python -m mortgage_stress_test.pd.validate --mode full"
        )
    with path.open(encoding="utf-8", newline="") as f:
        records = list(csv.DictReader(f))
    try:
        found = {
            (r["segment"], r["in_forbearance"] == "true"): (int(r["rows"]), int(r["defaults"]), float(r["expected"]))
            for r in records
            if r["segment"] in SEGMENTS
        }  # fmt: skip
    except (KeyError, ValueError):
        raise OverlayError(
            f"{PHASE2_FILE} de la Fase 2 tiene otro formato o celdas ocultas"
        ) from None
    if set(found) != {(s, aided) for s in SEGMENTS for aided in (False, True)}:
        raise OverlayError(
            f"{PHASE2_FILE} de la Fase 2 no tiene los cuatro grupos (segmento y ayuda)"
        )
    return found


def overlay_rows(
    frame: pl.DataFrame,
    phase2: dict[tuple[str, bool], tuple[int, int, float]],
    config: Phase3Config,
) -> list[dict]:
    """Los desplazamientos por segmento, después de comprobar que las filas son las mismas que en la Fase 2."""
    rows = []
    for segment in SEGMENTS:
        deltas = {}
        for aided in (True, False):
            own = frame.filter(pl.col("segment") == segment, pl.col("aided") == aided)
            pds = own["pd"].to_numpy()
            wanted_rows, wanted_defaults, wanted_expected = phase2[segment, aided]
            if (
                own.height != wanted_rows
                or own["y"].sum() != wanted_defaults
                or not np.isclose(
                    pds.sum(), wanted_expected, rtol=EXPECTED_TOLERANCE, atol=0
                )
            ):
                raise OverlayError(
                    f"las filas de {segment} {'con' if aided else 'sin'} ayuda no cuadran con {PHASE2_FILE} de la Fase 2: "
                    "vuelve a ejecutar pd.score con el mismo modelo y la misma tabla"
                )
            deltas[aided] = solve_shift(np.log(pds / (1 - pds)), wanted_defaults)
        aided_rows, other_rows = phase2[segment, True][0], phase2[segment, False][0]
        rows.append(
            {
                "segment": segment, "delta_aided": deltas[True], "delta_other": deltas[False],
                "overlay": deltas[True] - deltas[False],
                "share": aided_rows / (aided_rows + other_rows),  # la proporción en ayuda de entonces
                "from_h": 1, "to_h": config.scenarios.aid_scenario_quarters,
            }
        )  # fmt: skip
    return rows
