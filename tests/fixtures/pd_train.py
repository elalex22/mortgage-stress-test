"""Tabla de variables sintética para `pd.train` (docs/SPEC_fase2.md §11.9).

Imita `data/processed/features/variant=main/data.parquet` solo con las columnas que lee el comando con
`TRAIN_BINNING`. Préstamos de 4 snapshots trimestrales entre 2003 y 2018, un 25 % en mora (con tasa de default
alta), y unos pocos préstamos con FICO nulo: su Missing tiene menos de 10 préstamos y debe salir como `<10` (R02).
`with_candidates` añade las demás columnas que usan las 24 candidatas reales. Los tipos son los de la tabla real
(`fixtures.pd_schema`).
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
    whole = pl.col("classic_fico", "orig_dti").fill_nan(None).round()
    return table.with_columns(
        whole.cast(pl.Int16),
        pl.col("num_units").cast(pl.Int16),
        pl.col("default_12m").cast(pl.Int8),
    )


def with_candidates(table: pl.DataFrame, seed: int = 21) -> pl.DataFrame:
    """La tabla con todas las columnas de las que salen las 24 candidatas de configs/, con los códigos y los nulos del
    SFLLD. `num_borrowers` depende del default para que la scorecard lo elija, como en los datos reales: así LGBM-A
    recibe una binaria de texto."""
    rng = np.random.default_rng(seed)
    n = table.height
    default = table["default_12m"].to_numpy() == 1
    late = (table["segment"] == "delinquent").to_numpy()

    def text(values, weights, null=0.0):
        drawn = rng.choice(values, n, p=weights)
        return pl.Series([None if u < null else str(v) for v, u in zip(drawn, rng.random(n), strict=True)], dtype=pl.String)  # fmt: skip

    def whole(values):
        return pl.Series(values, dtype=pl.Int16)

    ltv = rng.integers(40, 98, n)
    borrowers = np.where(rng.random(n) < np.where(default, 0.8, 0.4), 1, 2)
    past = np.where(late | (rng.random(n) < 0.03), rng.integers(1, 3, n), 0)
    columns = {
        "orig_ltv": whole(ltv),
        "orig_cltv": whole(ltv + rng.integers(0, 10, n)),
        "orig_loan_term": whole(rng.choice([180, 360], n)),
        "mi_pct": whole(np.where(ltv > 80, 25, 0)),
        "delinquency_months": whole(np.where(late, rng.integers(1, 3, n), 0)),
        "max_delinquency_12m": whole(past),
        "months_delinquent_12m": whole(past * rng.integers(1, 4, n)),
        "loan_age_months": whole(rng.integers(1, 170, n)),
        "upb_ratio": rng.uniform(0.3, 1.0, n),
        "sato": rng.normal(0, 0.4, n),
        "num_borrowers_group": pl.Series(np.where(borrowers == 1, "1", "2+")),
        "first_time_homebuyer": text(["N", "Y"], [0.85, 0.15], null=0.001),
        "occupancy_status": text(["P", "I", "S"], [0.9, 0.06, 0.04]),
        "property_type": text(["SF", "PU", "CO", "MH", "CP"], [0.7, 0.18, 0.09, 0.02, 0.01]),
        "loan_purpose": text(["P", "C", "N"], [0.4, 0.3, 0.3]),
        "channel": text(["R", "B", "C", "T"], [0.55, 0.1, 0.25, 0.1]),
        "judicial_state": pl.Series([None if u < 0.01 else u < 0.4 for u in rng.random(n)], dtype=pl.Boolean),
        "is_modified": rng.random(n) < 0.02,
        "in_forbearance_model": np.zeros(n, dtype=bool),
    }  # fmt: skip
    new = {k: v for k, v in columns.items() if k not in table.columns}
    if "in_forbearance" in table.columns:
        new["in_forbearance_model"] = table["in_forbearance"].fill_null(False)
    return table.with_columns(**new)


def write_features(processed_dir: Path, table: pl.DataFrame) -> Path:
    path = processed_dir / "features" / "variant=main" / "data.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    table.write_parquet(path)
    return path
