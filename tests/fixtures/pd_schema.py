"""Tipos reales de la tabla de variables (`data/processed/features`), en DuckDB. Solo nombres y tipos: ningún dato.

Copiados de la tabla real el 2026-12-22. Los tests comparan con ellos las tablas sintéticas y lo que produce el código de las
dos fases: si una columna cambia de tipo, falla un test y no una ejecución con datos reales.
"""

from pathlib import Path

import duckdb

# Salen de la Fase 1 (`data/target.py`), en su orden.
MODELING_TYPES = {
    "loan_id": "VARCHAR",
    "snapshot_date": "DATE",
    "vintage": "SMALLINT",
    "classic_fico": "SMALLINT",
    "vantage_score": "SMALLINT",
    "orig_ltv": "SMALLINT",
    "orig_cltv": "SMALLINT",
    "orig_dti": "SMALLINT",
    "orig_upb": "DECIMAL(14,2)",
    "orig_interest_rate": "DECIMAL(6,3)",
    "orig_loan_term": "SMALLINT",
    "mi_pct": "SMALLINT",
    "num_units": "SMALLINT",
    "num_borrowers": "SMALLINT",
    "first_time_homebuyer": "VARCHAR",
    "occupancy_status": "VARCHAR",
    "property_type": "VARCHAR",
    "loan_purpose": "VARCHAR",
    "channel": "VARCHAR",
    "first_payment_date": "DATE",
    "property_state": "VARCHAR",
    "msa": "VARCHAR",
    "zip3": "VARCHAR",
    "delinquency_months": "SMALLINT",
    "max_delinquency_12m": "SMALLINT",
    "months_delinquent_12m": "SMALLINT",
    "months_observed_12m": "SMALLINT",
    "loan_age_months": "SMALLINT",
    "remaining_months": "SMALLINT",
    "current_upb": "DECIMAL(14,2)",
    "upb_ratio": "DOUBLE",
    "current_interest_rate": "DECIMAL(8,3)",
    "eltv": "SMALLINT",
    "is_relief_refinance": "BOOLEAN",
    "is_harp": "BOOLEAN",
    "is_modified": "BOOLEAN",
    "in_forbearance": "BOOLEAN",
    "is_disaster_delinquency": "BOOLEAN",
    "default_12m": "TINYINT",
    "prepaid_12m": "TINYINT",
}
# Las añade la Fase 2 (`pd/features.py`).
NEW_TYPES = {
    "ltv_indexed": "DOUBLE",
    "hpi_level": "VARCHAR",
    "hpi_ratio": "DOUBLE",
    "sato": "DOUBLE",
    "judicial_state": "BOOLEAN",
    "segment": "VARCHAR",
    "num_borrowers_group": "VARCHAR",
    "in_forbearance_model": "BOOLEAN",
}
# `variant` es la partición de la carpeta.
FEATURES_TYPES = {**MODELING_TYPES, "variant": "VARCHAR", **NEW_TYPES}


def parquet_types(path: Path) -> dict[str, str]:
    """Nombre y tipo de cada columna de un Parquet, sin la partición de la carpeta."""
    query = f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}', hive_partitioning = false)"
    with duckdb.connect() as connection:
        return {row[0]: row[1] for row in connection.execute(query).fetchall()}
