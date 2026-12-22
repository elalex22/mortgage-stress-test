"""Datos sintéticos para el binning y los filtros (docs/SPEC_fase2.md §11.5 y §11.6).

Cada generador fija la semilla, así que los datos son siempre los mismos. Cada préstamo tiene `ROWS_PER_LOAN`
snapshots, como en la tabla real (un préstamo aparece en varios trimestres): así se puede comprobar el mínimo de
préstamos distintos por tramo, que no es lo mismo que el de filas.
"""

from datetime import date

import numpy as np
import polars as pl

ROWS_PER_LOAN = 4


def loan_ids(n: int, rows_per_loan: int = ROWS_PER_LOAN) -> list[str]:
    return [f"L{i // rows_per_loan:07d}" for i in range(n)]


def _draw(rng: np.random.Generator, probability: np.ndarray) -> np.ndarray:
    return rng.random(len(probability)) < probability


def frame(
    columns: dict, default: np.ndarray, rows_per_loan: int = ROWS_PER_LOAN
) -> pl.DataFrame:
    n = len(default)
    return pl.DataFrame(
        {
            "loan_id": loan_ids(n, rows_per_loan),
            "default_12m": default.astype(np.int8),
            **columns,
        }
    )


def logistic(z: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-z))


def monotone(
    trend: str = "ascending", n: int = 20_000, seed: int = 1, noise: bool = False
) -> pl.DataFrame:
    """Variable `x` uniforme en [0, 100] con la tasa de default creciente o decreciente en x (de ~3 % a ~30 %).

    Con `noise`, la tasa cae a la mitad entre 40 y 55: un diente de sierra que rompe la forma y que optbinning debe
    absorber fusionando tramos (B01).
    """
    rng = np.random.default_rng(seed)
    x = rng.uniform(0, 100, n)
    z = -3.5 + 2.5 * x / 100 if trend == "ascending" else -1.0 - 2.5 * x / 100
    p = logistic(z)
    if noise:
        p = np.where((x > 40) & (x < 55), p * 0.5, p)
    return frame({"x": x}, _draw(rng, p))


def peaked(n: int = 30_000, seed: int = 2) -> pl.DataFrame:
    """`loan_age_months` de 1 a 240 con la tasa máxima hacia el mes 48 (curva de seasoning)."""
    rng = np.random.default_rng(seed)
    age = rng.integers(1, 241, n).astype(float)
    p = 0.02 + 0.12 * np.exp(-(((age - 48) / 30) ** 2))
    return frame({"loan_age_months": age}, _draw(rng, p))


def dti_with_relief_refinance(
    n: int = 30_000, seed: int = 3, rr_share: float = 0.1
) -> pl.DataFrame:
    """DTI creciente con dos nulos distintos (decisión 40):
    - Relief Refinance (`rr_share` de las filas): DTI siempre nulo y una tasa muy alta (40 %), para que se note si
      contaminan los cortes.
    - DTI nulo sin RR (3 % de las filas): tasa del 25 %, con eventos de sobra para tener tramo propio (B08).
    """
    rng = np.random.default_rng(seed)
    dti = rng.uniform(10, 50, n)
    rr = rng.random(n) < rr_share
    null_normal = ~rr & (rng.random(n) < 0.03)
    p = logistic(-3.5 + 2.0 * (dti - 10) / 40)
    p = np.where(rr, 0.40, np.where(null_normal, 0.25, p))
    dti_values = np.where(rr | null_normal, np.nan, dti)
    data = frame({"orig_dti": dti_values, "is_relief_refinance": rr}, _draw(rng, p))
    return data.with_columns(pl.col("orig_dti").fill_nan(None))


def categorical_with_rare(n: int = 20_000, seed: int = 4) -> pl.DataFrame:
    """`occupancy_status` con P (80 %), I (15 %), S (3 %) y X (2 %): S y X, por debajo del 5 % de las filas."""
    rng = np.random.default_rng(seed)
    cat = rng.choice(np.array(["P", "I", "S", "X"]), size=n, p=[0.80, 0.15, 0.03, 0.02])
    rate = {"P": 0.05, "I": 0.12, "S": 0.08, "X": 0.20}
    p = np.array([rate[c] for c in cat])
    return frame({"occupancy_status": cat}, _draw(rng, p))


def binary_flag(
    n: int = 20_000, seed: int = 5, rare_share: float = 0.02, rare_rate: float = 0.5
) -> pl.DataFrame:
    """Binaria `in_forbearance_model` con la categoría `true` rara y muy arriesgada, como el forbearance."""
    rng = np.random.default_rng(seed)
    flag = rng.random(n) < rare_share
    p = np.where(flag, rare_rate, 0.05)
    return frame({"in_forbearance_model": flag}, _draw(rng, p))


def with_missing(
    data: pl.DataFrame, column: str, rows: int, rate: float, seed: int = 6
) -> pl.DataFrame:
    """Pone a nulo las `rows` primeras filas de `column` y les da una tasa de default `rate`."""
    rng = np.random.default_rng(seed)
    head = data.head(rows).with_columns(
        pl.lit(None, dtype=data[column].dtype).alias(column),
        pl.Series("default_12m", (rng.random(rows) < rate).astype(np.int8)),
    )
    return pl.concat([head, data.slice(rows)])


def yearly(
    n_per_year: int = 2_000, years: range = range(2003, 2011), seed: int = 7
) -> pl.DataFrame:
    """Snapshots repartidos por año con tres variables para los filtros:
    - `stable`: la misma distribución todos los años (PSI ≈ 0);
    - `drifting`: su media sube con el año (PSI alto en los extremos);
    - `x`: creciente con la tasa de default.
    """
    rng = np.random.default_rng(seed)
    parts = []
    for k, year in enumerate(years):
        x = rng.uniform(0, 100, n_per_year)
        stable = rng.uniform(0, 100, n_per_year)
        drifting = rng.uniform(0, 100, n_per_year) + 12 * k
        p = logistic(-3.0 + 2.5 * x / 100 + 1.5 * (drifting - 50) / 150)
        parts.append(
            pl.DataFrame(
                {
                    "snapshot_date": [
                        date(year, 3 * (i % 4) + 3, 1) for i in range(n_per_year)
                    ],
                    "x": x,
                    "stable": stable,
                    "drifting": drifting,
                    "default_12m": _draw(rng, p).astype(np.int8),
                }
            )
        )
    data = pl.concat(parts)
    return data.with_columns(pl.Series("loan_id", loan_ids(data.height)))


def categorical_exact(
    counts: dict[str, tuple[int, int]], name: str = "num_units_group"
) -> pl.DataFrame:
    """Categórica con recuentos EXACTOS: `{categoría: (filas, eventos)}`. Las filas de cada categoría son contiguas y
    múltiplo de `ROWS_PER_LOAN`, así que ningún préstamo cambia de categoría (como en la tabla real, donde son
    atributos de la originación)."""
    values: list[str] = []
    default: list[bool] = []
    for category, (rows, events) in counts.items():
        assert rows % ROWS_PER_LOAN == 0 and events <= rows
        values += [category] * rows
        default += [True] * events + [False] * (rows - events)
    return frame({name: values}, np.array(default))
