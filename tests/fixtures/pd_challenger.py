"""Datos y configuración sintéticos del retador (docs/SPEC_fase2.md §5.2 y §11.7b).

La rejilla de los tests es mínima: comprueban el proceso, no el resultado de la rejilla real.
"""

from dataclasses import replace
from datetime import date

import numpy as np
import polars as pl
from fixtures.pd_train import train_config

from mortgage_stress_test.pd.config import Phase2Config, _challenger

ROWS_PER_LOAN = 4

# Mismo formato que el bloque `challenger` del YAML. `num_units_group` hace de "historial": con las candidatas de
# `train_config` no existen las variables reales, y lo que se comprueba es que C es B sin ellas.
CHALLENGER_BLOCK = {
    "seed": 42,
    "num_threads": 2,
    "learning_rate": 0.1,
    "trees": [5, 20],
    "grid": {
        "current": {"num_leaves": [3, 7], "min_data_in_leaf": [50, 200]},
        "delinquent": {"num_leaves": [3, 7], "min_data_in_leaf": [50, 200]},
    },
    "history_variables": ["num_units_group"],
    "shap": {"rows": 300, "interaction_rows": 60, "top_pairs": 3},
}


def challenger_config(config: Phase2Config, mode: str = "full") -> Phase2Config:
    """La de `train_config`, con una rejilla que se ajusta en segundos."""
    config = train_config(config, mode=mode)
    return replace(config, challenger=_challenger(CHALLENGER_BLOCK, config.binning))


def real_candidates_config(config: Phase2Config) -> Phase2Config:
    """Las 24 candidatas y el historial de configs/, con la rejilla mínima."""
    block = CHALLENGER_BLOCK | {
        "history_variables": list(config.challenger.history_variables)
    }
    return replace(config, challenger=_challenger(block, config.binning))


def with_variables(config: Phase2Config, trends=(), categorical=(), binary=()):
    """Configuración cuyas candidatas son las columnas de `panel`."""
    binning = replace(
        config.binning,
        trends=dict.fromkeys(trends, "ascending"),
        categorical=tuple(categorical),
        binary=tuple(binary),
    )
    return replace(config, binning=binning)


def panel(columns: dict, logit: np.ndarray, seed: int = 0) -> pl.DataFrame:
    """Préstamos con 4 snapshots trimestrales entre 2002 y 2018. `columns` y `logit` tienen un valor por fila."""
    # Otra semilla que la de las variables: con la misma, el sorteo del default repetiría sus números y las delataría.
    rng = np.random.default_rng([seed, 1])
    n = len(logit) // ROWS_PER_LOAN
    years = np.repeat(2002 + np.arange(n) % 17, ROWS_PER_LOAN)
    quarters = np.tile(np.arange(ROWS_PER_LOAN), n)
    default = rng.random(len(logit)) < 1 / (1 + np.exp(-np.asarray(logit)))
    return pl.DataFrame(
        {
            "loan_id": [f"F{i:07d}" for i in np.repeat(np.arange(n), ROWS_PER_LOAN)],
            "snapshot_date": [
                date(int(y), 3 * int(q) + 3, 1)
                for y, q in zip(years, quarters, strict=True)
            ],
            "default_12m": default.astype(np.int8),
            **columns,
        }
    )
