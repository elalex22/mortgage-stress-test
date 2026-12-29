"""Tablas de variables sintéticas para `pd.validate` (docs/SPEC_fase2.md §7 y §11.8).

El desarrollo es la tabla de `fixtures.pd_train`. Se añaden préstamos con snapshots en el OOT (2019-12 a 2025-06), la
antigüedad, el forbearance, el nivel del HPI y, para las celdas de la Fase 3, la cosecha y el estado. En la moratoria, la
mitad de los préstamos en mora está en forbearance y casi no acaba en default: el overlay debe salir muy por debajo de 1.
En `strict`, esos mismos préstamos sí cuentan como default.
"""

from datetime import date
from pathlib import Path

import numpy as np
import polars as pl
from fixtures.pd_train import ROWS_PER_LOAN, features_table

OOT_START, OOT_END = date(2019, 12, 1), date(2025, 6, 1)
MORATORIUM_END = date(2021, 3, 1)


def validation_table(
    n_loans: int = 12_000, n_oot: int = 5_000, variant: str = "main"
) -> pl.DataFrame:
    dev = features_table(n_loans)
    oot = features_table(n_oot, seed=12).with_columns(
        loan_id=pl.lit("X") + pl.col("loan_id")
    )
    # Cuatro trimestres seguidos a partir de una fecha del OOT, repartidas entre préstamos.
    rng = np.random.default_rng(5)
    first = np.repeat(rng.integers(0, 20, n_oot), ROWS_PER_LOAN)
    index = 2019 * 4 + 3 + first + np.tile(np.arange(ROWS_PER_LOAN), n_oot)
    oot = oot.with_columns(
        snapshot_date=pl.Series(
            [date(int(i) // 4, int(i) % 4 * 3 + 3, 1) for i in index]
        )
    ).filter(pl.col("snapshot_date") <= OOT_END)
    table = pl.concat([dev, oot])

    rng = np.random.default_rng(6)
    n = table["loan_id"].n_unique()
    loans = table.select(pl.col("loan_id").unique(maintain_order=True)).with_columns(
        age0=pl.Series(rng.integers(1, 170, n)), helped=pl.Series(rng.random(n) < 0.5)
    )
    # Con su propio generador, para no mover los números del resto de la tabla.
    loans = loans.with_columns(
        property_state=pl.Series(
            np.random.default_rng(9).choice(["CA", "FL", "NY", "TX", "PR"], n)
        ),
    )
    table = table.join(loans, on="loan_id", how="left", maintain_order="left")
    in_moratorium = pl.col("snapshot_date").is_between(OOT_START, MORATORIUM_END)
    helped = in_moratorium & pl.col("helped") & (pl.col("segment") == "delinquent")
    spared = pl.Series(rng.random(table.height) < 0.9)
    # La cosecha sale de la fecha y la antigüedad, como en la tabla real.
    dates = pl.col("snapshot_date")
    month = dates.dt.year() * 12 + dates.dt.month() - 1
    return table.with_columns(
        vintage=((month - pl.col("age0")) // 12).cast(pl.Int16),
        loan_age_months=pl.col("age0").cast(pl.Int16),
        in_forbearance=pl.when(pl.col("snapshot_date") >= date(2014, 3, 1)).then(
            helped
        ),
        default_12m=pl.when(helped)
        .then(pl.lit(1) if variant == "strict" else pl.col("default_12m") * ~spared)
        .otherwise(pl.col("default_12m"))
        .cast(pl.Int8),
        hpi_level=pl.when(pl.col("age0") % 40 == 0)
        .then(pl.lit("none"))
        .otherwise(pl.lit("zip3")),
    ).drop("age0", "helped")


def write_variant(processed_dir: Path, table: pl.DataFrame, variant: str) -> Path:
    path = processed_dir / "features" / f"variant={variant}" / "data.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    table.write_parquet(path)
    return path
