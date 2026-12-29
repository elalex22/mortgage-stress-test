"""Celdas ampliadas y grupos de cosecha (docs/SPEC_fase3.md §2.1, §11.3 y §12). Datos sintéticos.

La etapa 1 (N04 a N09) se añade con `satellite.index`.
"""

from datetime import date
from itertools import pairwise
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from mortgage_stress_test.pd.score import (
    CELL_KEYS,
    SERIES_KEYS,
    STATE_CELL_KEYS,
    DataError,
    cells_of,
    check_cells,
    pd_band,
)
from mortgage_stress_test.satellite.cohorts import group_label, pair_label
from mortgage_stress_test.satellite.config import load_phase3_config

REPO = Path(__file__).parents[1]
CONFIG = load_phase3_config(REPO / "configs" / "phase3.yaml")
UPPER = CONFIG.cells.cohort_group_upper_years
FIRST_VINTAGE = CONFIG.phase2.phase1.vintages_full[0]


def scored_rows(n: int = 5_000, seed: int = 3) -> pl.DataFrame:
    """Filas puntuadas como las de `score_part`, con todas las claves de las celdas y algún nulo."""
    rng = np.random.default_rng(seed)
    quarters = [date(2010, 3, 1), date(2010, 6, 1), date(2015, 9, 1)]
    pds = rng.beta(1, 20, n)
    aid = rng.choice([0, 1, 2], n)
    state = rng.choice(["CA", "TX", "PR", "-"], n)
    return pl.DataFrame(
        {
            "snapshot_date": [quarters[i] for i in rng.integers(0, 3, n)],
            "segment": rng.choice(["current", "delinquent"], n),
            "loan_age_months": pl.Series(rng.integers(1, 200, n), dtype=pl.Int16),
            "vintage": pl.Series(rng.integers(1999, 2016, n), dtype=pl.Int16),
            "property_state": [None if s == "-" else str(s) for s in state],
            "in_forbearance": pl.Series([None if a == 0 else bool(a == 1) for a in aid], dtype=pl.Boolean),
            "no_hpi": state == "PR",
            "default_12m": pl.Series(rng.random(n) < pds, dtype=pl.Int8),
            "pd_scorecard": pds,
            "pd_band": pd_band(np.log(pds / (1 - pds)), CONFIG.cells.pd_band_width_logit),
        }
    )  # fmt: skip


def totals(cells: pl.DataFrame) -> pl.DataFrame:
    keys = ["snapshot_date", "segment"]
    return cells.group_by(keys).agg(pl.col("rows", "defaults", "expected").sum()).sort(keys)  # fmt: skip


@pytest.mark.parametrize("keys", [CELL_KEYS, STATE_CELL_KEYS])
def test_n01_extended_cells_add_up_to_the_old_ones(keys):
    scored = scored_rows()
    old, new = cells_of(scored, SERIES_KEYS), cells_of(scored, keys)
    assert new.columns == [*keys, "rows", "defaults", "expected"]
    assert new.height > old.height
    a, b = totals(old), totals(new)
    assert a.select("snapshot_date", "segment", "rows", "defaults").equals(b.select("snapshot_date", "segment", "rows", "defaults"))  # fmt: skip
    np.testing.assert_allclose(a["expected"], b["expected"], rtol=1e-12)
    check_cells(old, new)


@pytest.mark.parametrize("column", ["rows", "defaults", "expected"])
def test_n01_a_mismatch_stops_the_run(column):
    scored = scored_rows()
    old, new = cells_of(scored, SERIES_KEYS), cells_of(scored, CELL_KEYS)
    broken = new.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.col(column) + 1).otherwise(pl.col(column)).alias(column))  # fmt: skip
    with pytest.raises(DataError, match="celdas"):
        check_cells(old, broken)
    with pytest.raises(DataError, match="celdas"):
        check_cells(old, new.filter(pl.col("snapshot_date") != date(2010, 3, 1)))


@pytest.mark.parametrize(
    ("vintage", "label"),
    [
        (1999, "<=2002"), (2002, "<=2002"), (2003, "2003-04"), (2004, "2003-04"), (2005, "2005-08"),
        (2012, "2009-12"), (2013, "2013-19"), (2019, "2013-19"), (2020, "2020+"), (2031, "2020+"),
    ],
)  # fmt: skip
def test_n02_cohort_groups_at_the_limits(vintage, label):
    assert group_label(vintage, UPPER) == label


def test_n10_vintage_pairs_of_the_real_cuts():
    assert FIRST_VINTAGE == 1999
    labels = dict.fromkeys(
        pair_label(v, UPPER, FIRST_VINTAGE) for v in range(1999, 2026)
    )
    assert list(labels) == [
        "1999-2000", "2001-02", "2003-04", "2005-06", "2007-08", "2009-10", "2011-12", "2013-14", "2015-16",
        "2017-18", "2019", "2020-21", "2022-23", "2024-25",
    ]  # fmt: skip


@pytest.mark.parametrize("upper", [UPPER, (2000, 2003, 2007), (1999, 2004), (2001,)])
def test_n10_no_pair_crosses_a_cut(upper):
    vintages = range(1999, 2035)
    members: dict[str, list[int]] = {}
    for vintage in vintages:
        members.setdefault(pair_label(vintage, upper, FIRST_VINTAGE), []).append(
            vintage
        )
    for label, own in members.items():
        assert len(own) <= 2, label
        assert all(b - a == 1 for a, b in pairwise(own)), label
        assert len({group_label(v, upper) for v in own}) == 1, label


@pytest.mark.parametrize(
    ("log_odds", "band"),
    [
        (-4.5, -18),  # en el límite: pertenece a la banda que empieza ahí
        (-4.5000001, -19), (-4.4999999, -18), (-0.1, -1), (0.0, 0), (0.2499999, 0), (0.25, 1),
        (float(np.log(0.01 / 0.99)), -19),  # PD del 1 %: logit -4,595
    ],
)  # fmt: skip
def test_n03_pd_band_is_the_floor(log_odds, band):
    assert pd_band(np.array([log_odds]), 0.25).tolist() == [band]
