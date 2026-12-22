"""Filtros previos al forward (docs/SPEC_fase2.md §4.4; decisiones 43 y 56).

Se aplican por segmento sobre el train del desarrollo, con los tramos de `binning.fit_segment`, en este orden:

- **F1, poder predictivo:** IV ≥ `min_iv`.
- **F2, estabilidad:** PSI de la distribución por tramos de cada año frente al desarrollo completo; el máximo debe ser
  menor que `max_psi`. El Missing cuenta como un tramo más. Las filas con WoE 0 por construcción (el DTI de las Relief
  Refinance, decisión 40) no entran en el PSI de esa variable (decisión 57): su peso cambia con el programa, no con
  la variable. Las variables de `psi_exempt` no pueden caer por F2 (decisión 59): su PSI es de composición de la
  cartera, no de definición; se calcula y se publica igual.
- **F3, correlación:** Spearman entre los WoE de las que pasan F1-F2. Recorrido voraz: primero las obligatorias y
  luego por IV de mayor a menor; una variable se queda si |ρ| ≤ `max_abs_corr` con todas las ya aceptadas. Así, en
  un choque gana la de mayor IV, salvo que la otra sea obligatoria, que gana siempre (S04b).
- **VIF, informativo (decisión 56):** el de las supervivientes de F1-F3. No elimina nada: F4 es una restricción del
  forward, sobre el modelo que se está construyendo.

Las obligatorias (`forced_variables`) están exentas de F1, F2 y F3. Su IV y su PSI se informan siempre y, si no
pasarían algún filtro, queda un hallazgo para el informe.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import polars as pl
from scipy.stats import rankdata

from mortgage_stress_test.pd.binning import SegmentBinning, VariableBinning
from mortgage_stress_test.pd.config import SelectionConfig

# Suelo de las proporciones en el PSI: sin él, un tramo vacío en un año daría ln(0) (fijado al implementar).
PSI_FLOOR = 1e-4

# Estados de una variable tras los filtros.
FORCED = "forced"
CANDIDATE = "candidate"  # pasa F1-F3: entra en el forward
OUT_F1, OUT_F2, OUT_F3 = "out_F1", "out_F2", "out_F3"


# --- Medidas --------------------------------------------------------------------------------------------------------


def psi(
    expected: Sequence[float], actual: Sequence[float], floor: float = PSI_FLOOR
) -> float:
    """`Σ (a − e) · ln(a / e)` entre dos distribuciones (proporciones que suman 1), con un suelo en las nulas."""
    e = np.maximum(np.asarray(expected, dtype=float), floor)
    a = np.maximum(np.asarray(actual, dtype=float), floor)
    return float(np.sum((a - e) * np.log(a / e)))


def _shares(index: np.ndarray, n: int) -> np.ndarray:
    """Proporción de filas en cada posición 0..n−1 (la n−1 recoge lo no visto, índice −1)."""
    counts = np.bincount(np.where(index < 0, n - 1, index), minlength=n).astype(float)
    return counts / counts.sum()


def psi_by_year(binning: VariableBinning, frame: pl.DataFrame) -> dict[int, float]:
    """PSI de cada año de `snapshot_date` frente a todas las filas de `frame`, sobre los tramos de `binning`.

    Sin las filas neutras (`neutral_flag`, decisión 57): en el DTI, el peso de las Relief Refinance pasa de 0 antes de
    2009 a ~30 % en 2010 por el programa, y medirlo como inestabilidad del DTI sería atribuirle algo que no mide.
    """
    if binning.neutral_flag is not None:
        frame = frame.filter(
            ~pl.col(binning.neutral_flag).fill_null(False).cast(pl.Boolean)
        )
    if frame.height == 0:
        return {}
    index = binning.bin_index(frame)
    n = len(binning.bins) + 1
    expected = _shares(index, n)
    years = frame["snapshot_date"].dt.year().to_numpy()
    return {
        int(y): psi(expected, _shares(index[years == y], n)) for y in np.unique(years)
    }


def spearman_matrix(matrix: np.ndarray) -> np.ndarray:
    """Spearman entre las columnas: Pearson de los rangos medios (los empates reciben la media de sus posiciones,
    algo que en un WoE con 3-8 valores distintos es lo normal). Una columna constante tiene correlación 0 con las demás
    y 1 consigo misma."""
    ranks = np.column_stack([rankdata(matrix[:, j]) for j in range(matrix.shape[1])])
    return _pearson(ranks)


def _pearson(matrix: np.ndarray) -> np.ndarray:
    k = matrix.shape[1]
    if k == 0:
        return np.empty((0, 0))
    centered = matrix - matrix.mean(axis=0)
    norms = np.sqrt((centered**2).sum(axis=0))
    constant = norms == 0
    norms[constant] = 1.0
    scaled = centered / norms
    corr = scaled.T @ scaled
    corr[constant, :] = 0.0
    corr[:, constant] = 0.0
    np.fill_diagonal(corr, 1.0)
    return np.clip(corr, -1.0, 1.0)


def vif(matrix: np.ndarray) -> np.ndarray:
    """VIF de cada columna: la diagonal de la inversa de su matriz de correlación de Pearson, igual a 1 / (1 − R²) de
    la regresión de cada columna sobre las demás. Infinito si la matriz es singular."""
    k = matrix.shape[1]
    if k == 0:
        return np.empty(0)
    if k == 1:
        return np.ones(1)
    try:
        return np.diag(np.linalg.inv(_pearson(matrix))).copy()
    except np.linalg.LinAlgError:
        return np.full(k, math.inf)


# --- Filtros --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VariableFilter:
    """Resultado de los filtros de una variable. `f3` es None si no llegó a F3. `max_corr` es la mayor |ρ| con las
    variables aceptadas antes que ella en el recorrido voraz, y `max_corr_with` cuál; `vif` solo existe para las
    supervivientes."""

    name: str
    kind: str
    trend: str | None
    forced: bool
    iv: float
    psi_by_year: dict[int, float]
    f1: bool
    f2: bool
    f3: bool | None
    status: str
    psi_exempt: bool = False  # exenta de F2 por composición (decisión 59); `f2` dice si lo habría pasado
    max_corr: float | None = None
    max_corr_with: str | None = None
    vif: float | None = None
    finding: str = ""

    @property
    def max_psi(self) -> float:
        return max(self.psi_by_year.values(), default=0.0)

    @property
    def max_psi_year(self) -> int | None:
        if not self.psi_by_year:
            return None
        return max(self.psi_by_year, key=lambda y: (self.psi_by_year[y], -y))


@dataclass(frozen=True, slots=True)
class SegmentFilters:
    """Filtros de un segmento. `correlation` es la matriz de Spearman entre `correlated` (las que pasan F1-F2 y las
    obligatorias), en ese orden."""

    segment: str
    variables: dict[str, VariableFilter]
    correlated: tuple[str, ...] = ()
    correlation: np.ndarray = field(default_factory=lambda: np.empty((0, 0)))

    @property
    def survivors(self) -> tuple[str, ...]:
        """Variables que llegan al forward: obligatorias y candidatas."""
        return tuple(
            n for n, v in self.variables.items() if v.status in (FORCED, CANDIDATE)
        )

    @property
    def findings(self) -> list[str]:
        return [f"{v.name}: {v.finding}" for v in self.variables.values() if v.finding]


def apply_filters(
    binning: SegmentBinning, frame: pl.DataFrame, selection: SelectionConfig
) -> SegmentFilters:
    """F1, F2, F3 y VIF informativo de todas las variables de `binning`, con las filas de `frame` (las mismas con las
    que se ajustó el binning)."""
    forced = set(selection.forced_variables)
    first: dict[str, dict] = {}
    for name, vb in binning.variables.items():
        by_year = psi_by_year(vb, frame)
        iv = vb.iv
        f1 = iv >= selection.min_iv
        f2 = max(by_year.values(), default=0.0) < selection.max_psi
        first[name] = {"vb": vb, "iv": iv, "psi": by_year, "f1": f1, "f2": f2}

    # F3, voraz: obligatorias en el orden de configs/, después por IV descendente (el nombre desempata).
    pool = [n for n in selection.forced_variables if n in first]
    exempt = selection.psi_exempt
    pool += sorted(
        (
            n
            for n, r in first.items()
            if n not in forced and r["f1"] and (r["f2"] or n in exempt)
        ),
        key=lambda n: (-first[n]["iv"], n),
    )
    corr = (
        spearman_matrix(binning.woe_matrix(frame, pool)) if pool else np.empty((0, 0))
    )
    position = {n: i for i, n in enumerate(pool)}
    accepted: list[str] = []
    f3: dict[str, bool] = {}
    max_corr: dict[str, tuple[float | None, str | None]] = {}
    for name in pool:
        if accepted:
            values = [abs(corr[position[name], position[a]]) for a in accepted]
            worst = int(np.argmax(values))
            max_corr[name] = (float(values[worst]), accepted[worst])
        else:
            max_corr[name] = (None, None)
        ok = max_corr[name][0] is None or max_corr[name][0] <= selection.max_abs_corr
        f3[name] = ok
        if ok or name in forced:
            accepted.append(name)

    vifs = dict(zip(accepted, vif(binning.woe_matrix(frame, accepted)), strict=True))

    results: dict[str, VariableFilter] = {}
    for name, r in first.items():
        is_forced = name in forced
        f3_value = f3.get(name)
        if is_forced:
            status = FORCED
        elif not r["f1"]:
            status = OUT_F1
        elif not r["f2"] and name not in exempt:
            status = OUT_F2
        elif not f3_value:
            status = OUT_F3
        else:
            status = CANDIDATE
        corr_value, corr_with = max_corr.get(name, (None, None))
        results[name] = VariableFilter(
            name=name,
            kind=r["vb"].kind,
            trend=r["vb"].trend,
            forced=is_forced,
            iv=r["iv"],
            psi_by_year=r["psi"],
            f1=r["f1"],
            f2=r["f2"],
            f3=f3_value,
            status=status,
            psi_exempt=name in exempt,
            max_corr=corr_value,
            max_corr_with=corr_with,
            vif=float(vifs[name]) if name in vifs else None,
            finding=_finding(r, f3_value, corr_with, selection)
            if is_forced
            else _exempt_finding(name, r, selection),
        )
    return SegmentFilters(binning.segment, results, tuple(pool), corr)


def _finding(
    r: dict,
    f3: bool | None,
    corr_with: str | None,
    selection: SelectionConfig,
) -> str:
    """Hallazgo de una obligatoria que no pasaría algún filtro: se queda igualmente (§4.4)."""
    reasons = []
    if not r["f1"]:
        reasons.append(f"IV {r['iv']:.4f} < {selection.min_iv}")
    if not r["f2"]:
        reasons.append(
            f"PSI máximo {max(r['psi'].values()):.3f} >= {selection.max_psi}"
        )
    if f3 is False:
        reasons.append(f"|rho| > {selection.max_abs_corr} con {corr_with}")
    if not reasons:
        return ""
    return (
        "obligatoria; no pasaría " + "; ".join(reasons) + ". Se mantiene (decisión 43)"
    )


def _exempt_finding(name: str, r: dict, selection: SelectionConfig) -> str:
    """Hallazgo de una variable exenta de F2 que no lo habría pasado: se publica su PSI y el motivo de la exención."""
    if name not in selection.psi_exempt or r["f2"]:
        return ""
    year = max(r["psi"], key=lambda y: (r["psi"][y], -y))
    return (
        f"exenta de F2 (decisión 59); no lo pasaría: PSI máximo {r['psi'][year]:.3f} en {year} "
        f">= {selection.max_psi}. Motivo: {selection.psi_exempt[name]}"
    )
