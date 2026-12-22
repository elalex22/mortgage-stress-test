"""Muestreo por préstamo y particiones temporales (docs/SPEC_fase2.md §3 y §11.4).

Las filas son sintéticas: solo `loan_id`, `snapshot_date` y `num_units`, lo que necesita `sampled_sql`.
"""

import dataclasses
import hashlib
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb
import polars as pl
import pytest

from mortgage_stress_test.pd.config import load_phase2_config
from mortgage_stress_test.pd.features import load_frame
from mortgage_stress_test.pd.sampling import (
    cv_fold,
    hash_bucket,
    sampled_sql,
)

REPO = Path(__file__).parents[1]
# El modo de configs/ es un ajuste de trabajo: los tests fijan el suyo para no depender de él.
_REAL = load_phase2_config(REPO / "configs" / "phase2.yaml")
CONFIG = dataclasses.replace(
    _REAL, sampling=dataclasses.replace(_REAL.sampling, mode="full")
)
DEV_CONFIG = dataclasses.replace(
    _REAL, sampling=dataclasses.replace(_REAL.sampling, mode="dev")
)


def sample(rows: list[tuple[str, date]], config=CONFIG) -> list[dict]:
    """Aplica `sampled_sql` a filas (loan_id, snapshot_date) y devuelve dicts en orden."""
    connection = duckdb.connect()
    frame = pl.DataFrame(
        {
            "loan_id": [r[0] for r in rows],
            "snapshot_date": [r[1] for r in rows],
            "num_units": [1] * len(rows),
        },
        schema={"loan_id": pl.String, "snapshot_date": pl.Date, "num_units": pl.Int16},
    )
    load_frame(connection, "t", frame)
    result = connection.sql(
        f"SELECT loan_id, snapshot_date, hash_bucket, period, split "
        f"FROM ({sampled_sql(config, 't')}) ORDER BY loan_id, snapshot_date"
    )
    return [dict(zip(result.columns, r, strict=True)) for r in result.fetchall()]


def loan_in_bucket(bucket: int, prefix: str = "L") -> str:
    """Primer id sintético `L0`, `L1`... que cae en `bucket`."""
    return next(
        f"{prefix}{i}" for i in range(100_000) if hash_bucket(f"{prefix}{i}") == bucket
    )


def test_m01_known_id_has_a_fixed_bucket():
    """Valor fijado: si cambia, la muestra de todas las ejecuciones anteriores deja de ser la misma."""
    expected = int(hashlib.sha256(b"F108Q1000001").hexdigest()[:8], 16) % 100
    assert expected == 7
    assert hash_bucket("F108Q1000001") == 7
    # DuckDB da lo mismo que hashlib, también con texto no ASCII.
    for loan_id in ("F108Q1000001", "L001", "ñandú"):
        [row] = sample([(loan_id, date(2010, 3, 1))])
        assert row["hash_bucket"] == hash_bucket(loan_id)
    # Y en dos ejecuciones.
    assert sample([("L001", date(2010, 3, 1))]) == sample([("L001", date(2010, 3, 1))])


def test_m02_role_proportions_on_100k_ids():
    """Con 100.000 ids, cada rol tiene su tamaño a ±1 pp (el hash reparte de forma uniforme)."""
    counts = Counter(hash_bucket(f"ID{i:06d}") for i in range(100_000))
    for role, (low, high) in CONFIG.sampling.roles.items():
        share = sum(counts[b] for b in range(low, high)) / 100_000
        assert share == pytest.approx((high - low) / 100, abs=0.01), role


def test_m03_all_snapshots_of_a_loan_share_the_role():
    dates = [date(2003 + q // 4, 3 * (q % 4) + 3, 1) for q in range(20)]
    rows = sample([("LOAN-X", d) for d in dates])
    assert len(rows) == 20
    assert len({r["hash_bucket"] for r in rows}) == 1
    assert len({r["split"] for r in rows}) == 1


def test_m04_roles_are_disjoint_by_loan():
    rows = sample(
        [
            (f"ID{i}", d)
            for i in range(2_000)
            for d in (date(2005, 3, 1), date(2010, 6, 1))
        ]
    )
    roles: dict[str, set[str]] = {}
    for r in rows:
        roles.setdefault(r["loan_id"], set()).add(r["split"])
    assert all(len(r) == 1 for r in roles.values())
    by_role = {
        role: {lid for lid, rs in roles.items() if role in rs}
        for role in ("train", "calibration", "test")
    }
    assert not by_role["train"] & by_role["test"]
    assert not by_role["train"] & by_role["calibration"]
    assert not by_role["calibration"] & by_role["test"]
    assert all(by_role.values())  # con 2.000 préstamos hay de todos


def test_m05_2019_separation_is_neither_development_nor_oot():
    loan = loan_in_bucket(0)  # bucket de train: solo el periodo puede dejarlo fuera
    rows = sample([(loan, date(2019, m, 1)) for m in (3, 6, 9)])
    assert {r["period"] for r in rows} == {"gap"}
    assert {r["split"] for r in rows} == {"unused"}


def test_m06_2001_12_is_before_development():
    [row] = sample([(loan_in_bucket(0), date(2001, 12, 1))])
    assert row["period"] == "pre_development"
    assert row["split"] == "unused"


def test_m07_fold_2008():
    fold = cv_fold(CONFIG, 2008)
    assert fold.train_from == date(2002, 3, 1)
    assert fold.train_to == date(2007, 3, 1)
    assert (fold.test_from, fold.test_to) == (date(2008, 3, 1), date(2008, 12, 1))
    frame = pl.DataFrame(
        {
            "snapshot_date": [
                date(2007, 3, 1),
                date(2007, 6, 1),
                date(2008, 3, 1),
                date(2008, 12, 1),
                date(2009, 3, 1),
            ]
        }
    )
    train, test = fold.split(frame)
    assert train["snapshot_date"].to_list() == [
        date(2007, 3, 1)
    ]  # 2007-06 ya no: su etiqueta ve 2008
    assert test["snapshot_date"].to_list() == [date(2008, 3, 1), date(2008, 12, 1)]


def test_m08_bucket_70_is_scored_in_oot_but_not_in_development():
    loan = loan_in_bucket(70)
    rows = sample(
        [(loan, date(2010, 3, 1)), (loan, date(2020, 6, 1)), (loan, date(2023, 3, 1))]
    )
    assert [r["split"] for r in rows] == ["unused", "oot_moratorium", "oot_normal"]
    assert rows[0]["period"] == "development"


def test_m09_dev_mode_uses_dev_ranges():
    in_full_only = loan_in_bucket(
        10
    )  # train en full ([0, 25)), fuera de train en dev ([0, 5))
    in_both = loan_in_bucket(2)
    calibration_dev = loan_in_bucket(25)
    rows = sample(
        [(lid, date(2010, 3, 1)) for lid in (in_full_only, in_both, calibration_dev)],
        DEV_CONFIG,
    )
    split = {r["loan_id"]: r["split"] for r in rows}
    assert split[in_full_only] == "unused"
    assert split[in_both] == "train"
    assert split[calibration_dev] == "calibration"
    full = {
        r["loan_id"]: r["split"] for r in sample([(in_full_only, date(2010, 3, 1))])
    }
    assert full[in_full_only] == "train"


def test_period_boundaries_are_inclusive():
    loan = loan_in_bucket(0)
    rows = sample(
        [
            (loan, date(2002, 3, 1)),
            (loan, date(2018, 12, 1)),
            (loan, date(2019, 12, 1)),
            (loan, date(2021, 3, 1)),
            (loan, date(2021, 6, 1)),
            (loan, date(2025, 6, 1)),
            (loan, date(2025, 9, 1)),
        ]
    )
    assert [r["period"] for r in rows] == [
        "development",
        "development",
        "oot_moratorium",
        "oot_moratorium",
        "oot_normal",
        "oot_normal",
        "post_oot",
    ]


def test_derived_columns_num_units_and_channel():
    """`num_units_group` agrupa 3 y 4 viviendas; `channel_group` armoniza el canal (decisión 58): R es retail y B, C y
    T (terceros sin especificar) son tpo. El nulo (código 9 en la capa raw) sigue nulo: irá al Missing."""
    frame = pl.DataFrame(
        {
            "loan_id": [f"L{i}" for i in range(7)],
            "snapshot_date": [date(2010, 3, 1)] * 7,
            "num_units": [1, 2, 3, 4, None, 1, 1],
            "channel": ["R", "B", "C", "T", None, "R", "T"],
        },
        schema={
            "loan_id": pl.String,
            "snapshot_date": pl.Date,
            "num_units": pl.Int16,
            "channel": pl.String,
        },
    )
    connection = duckdb.connect()
    load_frame(connection, "t", frame)
    sql = sampled_sql(CONFIG, "t", ["num_units_group", "channel_group"])
    rows = connection.sql(
        f"SELECT num_units_group, channel_group FROM ({sql}) ORDER BY loan_id"
    ).fetchall()
    assert [r[0] for r in rows] == ["1", "2", "3-4", "3-4", None, "1", "1"]
    assert [r[1] for r in rows] == [
        "retail",
        "tpo",
        "tpo",
        "tpo",
        None,
        "retail",
        "tpo",
    ]


def test_only_requested_derived_columns_are_computed():
    """Sin `channel` en la tabla, pedir solo `num_units_group` funciona: cada derivada necesita su columna."""
    rows = sample(
        [(loan_in_bucket(1), date(2010, 3, 1))]
    )  # el frame de `sample` no tiene `channel`
    assert rows[0]["split"] == "train"
