"""Muestreo por préstamo y particiones temporales (docs/SPEC_fase2.md §3; decisiones 31-34 y 54).

**Muestreo.** Cada préstamo cae en un bucket fijo:

    hash_bucket = int(sha256(loan_id en UTF-8)[:8 cifras hexadecimales], 16) mod n_buckets

Un préstamo entra con todos sus snapshots o con ninguno, así que nunca está a la vez en entrenamiento y en test. No
se usa `hash()` de Python (cambia en cada proceso) ni el de DuckDB (puede cambiar entre versiones): SHA-256 es un
estándar y da lo mismo en cualquier máquina. El muestreo no mira el target, así que la tasa de default de la muestra
es la de la población.

**Al vuelo (decisión 54).** `hash_bucket`, `period` y `split` no se guardan en la tabla de variables: `sampled_sql`
los añade al leerla. Así `split` siempre corresponde al `sampling.mode` de configs/, y cambiar de `dev` a `full` no
obliga a rehacer `pd.features`.

- `period` depende solo de la fecha del snapshot: `pre_development`, `development`, `gap`, `oot_moratorium`,
  `oot_normal` o `post_oot`.
- `split` combina fecha y bucket: en el desarrollo, `train`, `calibration`, `test` o `unused` según el bucket; en el
  OOT, `oot_moratorium` u `oot_normal` con TODOS los buckets (es fuera de tiempo, no fuera de muestra); en el resto,
  `unused`.
"""

import hashlib
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import polars as pl

from mortgage_stress_test.data.quality import literal
from mortgage_stress_test.pd.config import SAMPLE_ROLES, Phase2Config

PERIODS = (
    "pre_development",
    "development",
    "gap",
    "oot_moratorium",
    "oot_normal",
    "post_oot",
)
UNUSED = "unused"
SPLITS = (*SAMPLE_ROLES, "oot_moratorium", "oot_normal", UNUSED)

# Variables que se derivan al leer, como el split. `num_units` agrupa 3 y 4 viviendas: son pocas y parecidas (§4.2).
# `channel` se armoniza en Retail frente a TPO (decisión 58): `T` es "Third Party Origination - Not Specified", un
# préstamo de terceros del que no consta si fue Broker o Correspondent, y su peso cambia por cómo se informa el canal.
DERIVED_COLUMNS = {
    "num_units_group": (
        "CASE WHEN num_units = 1 THEN '1' WHEN num_units = 2 THEN '2' WHEN num_units >= 3 THEN '3-4' END"
    ),
    "channel_group": "CASE WHEN channel = 'R' THEN 'retail' WHEN channel IN ('B', 'C', 'T') THEN 'tpo' END",
}
# Columna de la tabla de variables de la que sale cada derivada (para comprobar que existe antes de leer).
DERIVED_FROM = {"num_units_group": "num_units", "channel_group": "channel"}


def hash_bucket(loan_id: str, n_buckets: int = 100) -> int:
    """Bucket de un préstamo. Es la referencia: `sampled_sql` hace lo mismo en DuckDB (test M01)."""
    digest = hashlib.sha256(loan_id.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % n_buckets


def _date(value: date) -> str:
    return f"DATE '{value.isoformat()}'"


def period_sql(config: Phase2Config, column: str = "snapshot_date") -> str:
    p = config.periods
    return f"""CASE
        WHEN {column} < {_date(p.development.start)} THEN 'pre_development'
        WHEN {column} <= {_date(p.development.end)} THEN 'development'
        WHEN {column} BETWEEN {_date(p.oot_moratorium.start)} AND {_date(p.oot_moratorium.end)} THEN 'oot_moratorium'
        WHEN {column} BETWEEN {_date(p.oot_normal.start)} AND {_date(p.oot_normal.end)} THEN 'oot_normal'
        WHEN {column} > {_date(p.oot_normal.end)} THEN 'post_oot'
        ELSE 'gap' END"""


def split_sql(config: Phase2Config, period: str, bucket: str) -> str:
    """`split` a partir de las expresiones del periodo y del bucket, con los rangos del modo activo."""
    roles = " ".join(
        f"WHEN {bucket} >= {low} AND {bucket} < {high} THEN '{role}'"
        for role, (low, high) in config.sampling.roles.items()
    )
    return f"""CASE
        WHEN {period} = 'development' THEN CASE {roles} ELSE '{UNUSED}' END
        WHEN {period} IN ('oot_moratorium', 'oot_normal') THEN {period}
        ELSE '{UNUSED}' END"""


def sampled_sql(config: Phase2Config, source: str, derived: Sequence[str] = ()) -> str:
    """SQL que añade `hash_bucket`, `period`, `split` y las columnas `derived` de `DERIVED_COLUMNS` a `source` (tabla,
    vista o `read_parquet(...)`). Solo se derivan las pedidas: cada una necesita su columna de origen."""
    n = config.sampling.n_buckets
    extra = "".join(f", {DERIVED_COLUMNS[name]} AS {name}" for name in derived)
    return f"""
    WITH hashed AS (
        SELECT *,
               CAST(CAST(('0x' || left(sha256(loan_id), 8)) AS UBIGINT) % {n} AS INTEGER) AS hash_bucket,
               {period_sql(config)} AS period
        FROM {source}
    )
    SELECT *, {split_sql(config, "period", "hash_bucket")} AS split{extra}
    FROM hashed
    """


# --- Validación cruzada temporal (§3.3) ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fold:
    """Fold del año `year`: train de `train_from` a `train_to` y test de `test_from` a `test_to`, todo incluido."""

    year: int
    train_from: date
    train_to: date
    test_from: date
    test_to: date

    def split(self, frame: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
        """Separa un frame con `snapshot_date` en el train y el test del fold. El binning de un fold se ajusta solo
        con su train (B10): con los tramos del desarrollo completo vería el futuro."""
        dates = pl.col("snapshot_date")
        train = frame.filter(dates.is_between(self.train_from, self.train_to))
        test = frame.filter(dates.is_between(self.test_from, self.test_to))
        return train, test


def cv_fold(config: Phase2Config, year: int) -> Fold:
    """Ventana expansiva: train desde el inicio del desarrollo hasta `(Y−1)`-03, al menos 12 meses antes del primer
    snapshot de test, para que ninguna etiqueta de train vea meses del test."""
    return Fold(
        year=year,
        train_from=config.periods.development.start,
        train_to=date(year - 1, 3, 1),
        test_from=date(year, 3, 1),
        test_to=date(year, 12, 1),
    )


def cv_folds(config: Phase2Config, years: Sequence[int]) -> list[Fold]:
    return [cv_fold(config, year) for year in years]


# --- Lectura ------------------------------------------------------------------------------------------------------


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_frame(connection: duckdb.DuckDBPyConnection, query: str) -> pl.DataFrame:
    """Resultado de una consulta como tabla de polars. Pasa por un Parquet temporal en lugar de `.pl()`, que necesitaría
    pyarrow (como `features.load_frame`)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "rows.parquet"
        connection.execute(f"COPY ({query}) TO {literal(path)} (FORMAT parquet)")
        return pl.read_parquet(path)


def load_rows(
    connection: duckdb.DuckDBPyConnection,
    config: Phase2Config,
    source: str,
    columns: Sequence[str],
    *,
    segment: str,
    split: str = "train",
) -> pl.DataFrame:
    """Filas de un segmento y un split (por defecto, el train del desarrollo) con `loan_id`, `snapshot_date`,
    `default_12m` y `columns`.

    El `loan_id` solo se usa en memoria, para contar préstamos distintos por tramo; nunca se escribe.
    """
    if split not in SPLITS:
        raise ValueError(f"split debe ser uno de {SPLITS}")
    wanted = ", ".join(
        _quote(c)
        for c in dict.fromkeys(("loan_id", "snapshot_date", "default_12m", *columns))
    )
    query = f"""
        SELECT {wanted} FROM ({sampled_sql(config, source, [c for c in columns if c in DERIVED_COLUMNS])})
        WHERE split = {literal(split)} AND segment = {literal(segment)} AND default_12m IS NOT NULL
        ORDER BY loan_id, snapshot_date
    """
    return read_frame(connection, query)
