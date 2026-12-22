"""Tabla de variables sintética para `pd.train` (docs/SPEC_fase2.md §11.9).

Imita `data/processed/features/variant=main/data.parquet` solo con las columnas que lee el comando con
`TRAIN_BINNING`. Préstamos de 4 snapshots trimestrales entre 2003 y 2018, un 25 % en mora (con tasa de default
alta), y unos pocos préstamos con FICO nulo: su Missing tiene menos de 10 préstamos y debe salir como `<10` (R02).
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

from mortgage_stress_test.pd.config import Phase2Config
from mortgage_stress_test.pd.sampling import hash_bucket

ROWS_PER_LOAN = 4
SMALL_MISSING_LOANS = 5  # préstamos con classic_fico nulo


def train_config(config: Phase2Config, mode: str = "full") -> Phase2Config:
    """Configuración real con menos candidatas, para que el test sea rápido."""
    binning = replace(
        config.binning,
        trends={
            "classic_fico": "descending",
            "ltv_indexed": "ascending",
            "orig_dti": "ascending",
        },
        categorical=("num_units_group",),
        binary=("is_relief_refinance",),
    )
    return replace(
        config, binning=binning, sampling=replace(config.sampling, mode=mode)
    )


def features_table(n_loans: int = 12_000, seed: int = 11) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    loan = np.repeat(np.arange(n_loans), ROWS_PER_LOAN)
    quarter = np.tile(np.arange(ROWS_PER_LOAN), n_loans)
    start = 2003 + (np.arange(n_loans) % 16)
    delinquent_loan = rng.random(n_loans) < 0.25
    fico = np.repeat(rng.uniform(580, 820, n_loans), ROWS_PER_LOAN)
    ids = [f"F{start[i] % 100:02d}Q1{i:07d}" for i in range(n_loans)]
    # FICO nulo en los primeros préstamos al corriente que caen en el train (buckets [0, 25)).
    small = [
        i for i in range(n_loans) if not delinquent_loan[i] and hash_bucket(ids[i]) < 25
    ]
    fico[np.isin(loan, small[:SMALL_MISSING_LOANS])] = np.nan
    ltv = rng.uniform(30, 120, n_loans * ROWS_PER_LOAN)
    rr = np.repeat(rng.random(n_loans) < 0.08, ROWS_PER_LOAN)
    dti = np.where(rr, np.nan, np.repeat(rng.uniform(10, 50, n_loans), ROWS_PER_LOAN))
    units = np.repeat(
        rng.choice([1, 2, 3, 4], n_loans, p=[0.85, 0.08, 0.04, 0.03]), ROWS_PER_LOAN
    )
    delinquent = np.repeat(delinquent_loan, ROWS_PER_LOAN)
    z = (
        -3.0
        - 2.0 * (np.nan_to_num(fico, nan=700) - 700) / 120
        + 1.5 * (ltv - 75) / 45
        + 0.8 * (np.nan_to_num(dti, nan=30) - 30) / 20
        + np.where(delinquent, 2.5, 0.0)
    )
    default = rng.random(len(z)) < 1 / (1 + np.exp(-z))
    table = pl.DataFrame(
        {
            "loan_id": [ids[i] for i in loan],
            "snapshot_date": [
                date(int(start[i]), 3 * q + 3, 1)
                for i, q in zip(loan, quarter, strict=True)
            ],
            "default_12m": default,
            "segment": np.where(delinquent, "delinquent", "current"),
            "classic_fico": fico,
            "ltv_indexed": ltv,
            "orig_dti": dti,
            "num_units": units,
            "is_relief_refinance": rr,
        }
    )
    return table.with_columns(pl.col("classic_fico", "orig_dti").fill_nan(None))


def write_features(processed_dir: Path, table: pl.DataFrame) -> Path:
    path = processed_dir / "features" / "variant=main" / "data.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    table.write_parquet(path)
    return path
