"""Selección forward por Gini en validación cruzada temporal (docs/SPEC_fase2.md §4.5; decisiones 33, 44, 60 y 61).

Se parte de las variables obligatorias y, en cada paso, se prueba a añadir cada candidata que pasó F1-F3:

1. **¿Es admisible?** Con el ajuste sobre el desarrollo completo (train) y los tramos definitivos, todos los
   coeficientes deben ser negativos (F5: un WoE alto es un tramo seguro) y todos los VIF menores que `max_vif` (F4).
   Es el modelo que se usará; en los folds, el signo solo se informa (decisión 60).
2. **¿Cuánto ordena fuera de tiempo?** En cada fold se ajusta el logit con su train y se mide el Gini en su test. El
   binning también se reajusta en cada fold: con los tramos del desarrollo completo, el fold vería el futuro.
3. **Entra la admisible con mayor Gini medio.** Se para si mejora menos de `min_gini_gain_pp` puntos, si el modelo
   llega a `max_variables` o si no queda ninguna admisible.

Las descartadas se evalúan igual en los folds: así se ve qué Gini cuesta cada regla. Una descartada vuelve a probarse
en el paso siguiente, porque su signo y su VIF dependen de las variables que la acompañan.

**Dos piezas.** `selection_data` hace el binning de los folds y prepara las matrices de WoE; `forward` es el algoritmo
y solo ve matrices, así que se prueba sin binning.

**Sin penalización.** En scikit-learn 1.10 es `alpha=0.0` (docstring de `LogisticRegression`,
`sklearn/linear_model/_logistic.py`, líneas 1152-1154: "``alpha = 0`` is equivalent to unpenalized logistic
regression"). `C` está obsoleto desde la 1.10 (líneas 1172-1175) y el valor por defecto, `alpha=1.0`, penaliza: hay que
escribir siempre el 0. El modelo final se ajusta con `statsmodels`, y un test comprueba que los dos coinciden.
"""

import math
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import polars as pl
from scipy.stats import rankdata
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression

from mortgage_stress_test.pd.binning import (
    TARGET,
    BinningError,
    SegmentBinning,
    fit_segment,
)
from mortgage_stress_test.pd.config import Phase2Config, SelectionConfig
from mortgage_stress_test.pd.filters import vif
from mortgage_stress_test.pd.sampling import cv_folds

NO_PENALTY = 0.0
TOLERANCE = 1e-8
MAX_ITER = 500
# Decimales del score antes de ordenar: dos filas con los mismos WoE deben empatar aunque la suma en coma flotante
# difiera en el último bit.
SCORE_DECIMALS = 10
# Por encima, la matriz es singular en la práctica: el logit no tiene una solución única.
SINGULAR_VIF = 1e8

# Decisión de cada fila del recorrido.
FORCED_STEP = "forced"
ADDED = "added"
NOT_BEST = "not_best"  # admisible, pero otra tiene más Gini medio
BELOW_GAIN = "below_min_gain"  # la mejor del paso, pero no mejora lo suficiente: parada
OUT_SIGN = "out_sign"  # F5
OUT_VIF = "out_vif"  # F4


class SelectionError(ValueError):
    """El forward no puede continuar. El mensaje nombra segmento, fold y variables, nunca datos de préstamos."""


# --- Datos ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class FoldData:
    """WoE (con los tramos del train del fold) y target de un fold. Una columna constante en `x_train` es una variable
    que se quedó con un solo tramo en ese fold (decisión 61)."""

    year: int
    x_train: np.ndarray
    y_train: np.ndarray
    x_test: np.ndarray
    y_test: np.ndarray


@dataclass(frozen=True, slots=True, eq=False)
class SelectionData:
    """Matrices de WoE del segmento. `x` son las filas del desarrollo completo con los tramos definitivos; las
    columnas siguen el orden de `names`, igual que en los folds."""

    segment: str
    names: tuple[str, ...]
    x: np.ndarray
    y: np.ndarray
    folds: tuple[FoldData, ...]


def selection_data(
    binning: SegmentBinning,
    frame: pl.DataFrame,
    config: Phase2Config,
    names: Sequence[str],
) -> SelectionData:
    """Prepara el forward con las filas `train` del desarrollo: WoE definitivos y, por fold, un binning nuevo ajustado
    solo con su train (B10)."""
    folds = []
    for fold in cv_folds(config, config.periods.cv_selection_years):
        train, test = fold.split(frame)
        if train.height == 0 or test.height == 0:
            raise SelectionError(
                f"{binning.segment}, fold {fold.year}: sin filas de train o de test"
            )
        try:
            fold_binning = fit_segment(train, config.binning, binning.segment, names)
        except BinningError as error:
            raise SelectionError(
                f"{binning.segment}, fold {fold.year}: {error}"
            ) from error
        folds.append(
            FoldData(
                fold.year,
                fold_binning.woe_matrix(train, names),
                _target(train),
                fold_binning.woe_matrix(test, names),
                _target(test),
            )
        )
    return SelectionData(
        binning.segment,
        tuple(names),
        binning.woe_matrix(frame, names),
        _target(frame),
        tuple(folds),
    )


def _target(frame: pl.DataFrame) -> np.ndarray:
    return frame[TARGET].cast(pl.Int64).to_numpy()


# --- Medidas --------------------------------------------------------------------------------------------------------


def gini(y: np.ndarray, score: np.ndarray) -> float:
    """`2·AUC − 1`, con un score que crece con el riesgo. El AUC sale de los rangos medios (Mann-Whitney): los empates
    cuentan la mitad."""
    ranks = rankdata(np.round(score, SCORE_DECIMALS))
    events = int(y.sum())
    non_events = len(y) - events
    auc = (ranks[y == 1].sum() - events * (events + 1) / 2) / (events * non_events)
    return float(2 * auc - 1)


@dataclass(frozen=True, slots=True, eq=False)
class LogitFit:
    """Coeficientes del logit del default sobre los WoE. Las columnas constantes tienen coeficiente 0."""

    intercept: float
    coefficients: np.ndarray
    constant: np.ndarray  # columnas constantes en el ajuste

    def score(self, x: np.ndarray) -> np.ndarray:
        return self.intercept + x @ self.coefficients

    @property
    def wrong_sign(self) -> np.ndarray:
        """Columnas con el signo incorrecto (F5). Una constante no tiene signo que comprobar."""
        return (self.coefficients >= 0) & ~self.constant


def fit_logit(x: np.ndarray, y: np.ndarray, where: str) -> LogitFit:
    """Logit sin penalización. `where` describe el ajuste en los mensajes de error."""
    events = int(y.sum())
    if events == 0 or events == len(y):
        raise SelectionError(f"{where}: hacen falta eventos y no eventos")
    constant = np.ptp(x, axis=0) == 0
    coefficients = np.zeros(x.shape[1])
    if constant.all():
        return LogitFit(math.log(events / (len(y) - events)), coefficients, constant)
    used = x if not constant.any() else x[:, ~constant]
    # lbfgs es el más rápido aquí; newton-cholesky, más preciso, queda por si lbfgs se detiene antes de la tolerancia.
    for solver in ("lbfgs", "newton-cholesky"):
        model = LogisticRegression(
            alpha=NO_PENALTY, solver=solver, tol=TOLERANCE, max_iter=MAX_ITER
        )
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            try:
                model.fit(used, y)
            except ConvergenceWarning:
                continue
        coefficients[~constant] = model.coef_[0]
        return LogitFit(float(model.intercept_[0]), coefficients, constant)
    raise SelectionError(f"{where}: el logit no converge")


# --- Forward --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SelectionStep:
    """Una candidata probada en un paso. Los Gini van de −1 a 1 y `gain_pp`, en puntos, frente al modelo del paso
    anterior. `folds_wrong_sign` cuenta los folds con ALGÚN coeficiente positivo; `folds_constant`, en los que la
    propia variable se quedó con un solo tramo. Con VIF infinito no hay ajuste: los Gini son None."""

    step: int
    variable: str
    decision: str
    reason: str
    gini_mean: float | None
    gini_by_fold: dict[int, float]
    gain_pp: float | None
    folds_improved: int | None
    folds_wrong_sign: int | None
    folds_constant: int
    max_vif: float
    max_vif_variable: str


@dataclass(frozen=True, slots=True)
class ForwardResult:
    segment: str
    selected: tuple[str, ...]  # en orden de entrada
    steps: tuple[SelectionStep, ...]
    stop_reason: str
    years: tuple[int, ...]

    @property
    def path(self) -> tuple[SelectionStep, ...]:
        """Solo las filas que construyen el modelo: las obligatorias y las añadidas."""
        return tuple(s for s in self.steps if s.decision in (FORCED_STEP, ADDED))


@dataclass(frozen=True, slots=True)
class _Evaluation:
    """Un modelo (conjunto de variables) evaluado en el desarrollo y en los folds."""

    gini_by_fold: dict[int, float]
    folds_wrong_sign: int | None
    wrong_sign: tuple[str, ...]  # en el desarrollo completo
    max_vif: float
    max_vif_variable: str

    @property
    def gini_mean(self) -> float | None:
        if not self.gini_by_fold:
            return None
        return float(np.mean(list(self.gini_by_fold.values())))


def _evaluate(data: SelectionData, model: Sequence[str]) -> _Evaluation:
    columns = [data.names.index(name) for name in model]
    label = f"{data.segment}, {' + '.join(model)}"
    x = data.x[:, columns]
    vifs = vif(x)
    worst = int(np.argmax(vifs))
    max_vif = float(vifs[worst])
    # Una matriz singular puede dar un VIF enorme (o negativo, por redondeo) en lugar de un error al invertirla.
    if not np.all(np.isfinite(vifs)) or max_vif > SINGULAR_VIF or vifs.min() < 0:
        return _Evaluation({}, None, (), math.inf, model[worst])
    dev = fit_logit(x, data.y, f"{label}, desarrollo completo")
    wrong = tuple(
        name
        for name, bad in zip(model, dev.wrong_sign | dev.constant, strict=True)
        if bad
    )
    ginis: dict[int, float] = {}
    folds_wrong_sign = 0
    for fold in data.folds:
        where = f"{label}, fold {fold.year}"
        if not 0 < fold.y_test.sum() < len(fold.y_test):
            raise SelectionError(f"{where}: el test no tiene eventos y no eventos")
        fit = fit_logit(fold.x_train[:, columns], fold.y_train, where)
        ginis[fold.year] = gini(fold.y_test, fit.score(fold.x_test[:, columns]))
        folds_wrong_sign += bool(fit.wrong_sign.any())
    return _Evaluation(ginis, folds_wrong_sign, wrong, max_vif, model[worst])


def _folds_constant(data: SelectionData, name: str) -> int:
    column = data.names.index(name)
    return sum(bool(np.ptp(f.x_train[:, column]) == 0) for f in data.folds)


def _reason(e: _Evaluation, selection: SelectionConfig) -> tuple[str, str]:
    """(decisión, motivo) si el modelo no es admisible; ('', '') si lo es."""
    vif_text = f"VIF {e.max_vif:.2f} de {e.max_vif_variable} >= {selection.max_vif:g}"
    sign_text = "coeficiente con signo incorrecto: " + ", ".join(e.wrong_sign)
    if e.max_vif >= selection.max_vif:
        return OUT_VIF, vif_text + (f"; {sign_text}" if e.wrong_sign else "")
    if e.wrong_sign:
        return OUT_SIGN, sign_text
    return "", ""


def forward(
    data: SelectionData,
    selection: SelectionConfig,
    progress: Callable[[str], None] = lambda message: None,
) -> ForwardResult:
    """Recorrido completo del forward de un segmento (ver el docstring del módulo). `progress` recibe una línea por
    paso."""
    selected = [n for n in selection.forced_variables if n in data.names]
    steps: list[SelectionStep] = []
    current = dict.fromkeys((f.year for f in data.folds), 0.0)  # sin variables: Gini 0
    if selected:
        e = _evaluate(data, selected)
        decision, reason = _reason(e, selection)
        if decision:
            raise SelectionError(
                f"{data.segment}: las variables obligatorias no son admisibles ({reason})"
            )
        steps += [
            _step(data, 0, n, FORCED_STEP, "obligatoria (decisión 43)", e, None)
            for n in selected
        ]
        current = e.gini_by_fold

    while True:
        remaining = sorted(n for n in data.names if n not in selected)
        if len(selected) >= selection.max_variables:
            stop = f"el modelo llega a {selection.max_variables} variables"
            break
        if not remaining:
            stop = "no quedan candidatas"
            break
        step = max((s.step for s in steps), default=0) + 1
        progress(f"{data.segment}: forward, paso {step} ({len(remaining)} candidatas)")
        tried = {n: _evaluate(data, [*selected, n]) for n in remaining}
        verdicts = {n: _reason(e, selection) for n, e in tried.items()}
        admissible = [n for n in remaining if not verdicts[n][0]]
        # `remaining` va en orden alfabético y max() se queda con la primera: el nombre desempata.
        best = max(admissible, key=lambda n: tried[n].gini_mean, default=None)
        gain = None if best is None else _gain_pp(tried[best], current)
        enough = gain is not None and gain >= selection.min_gini_gain_pp
        for n in remaining:
            decision, reason = verdicts[n]
            if n == best:
                decision = ADDED if enough else BELOW_GAIN
                reason = "" if enough else "la mejor del paso no mejora lo suficiente"
            elif not decision:
                decision, reason = NOT_BEST, f"{best} tiene más Gini medio"
            steps.append(_step(data, step, n, decision, reason, tried[n], current))
        if best is None:
            stop = "ninguna candidata es admisible (signo o VIF)"
            break
        if not enough:
            stop = (
                f"la mejor candidata ({best}) mejora el Gini medio en {gain:.2f} puntos, menos de "
                f"{selection.min_gini_gain_pp:g}"
            )
            break
        selected.append(best)
        current = tried[best].gini_by_fold
    if not selected:
        raise SelectionError(f"{data.segment}: el forward no selecciona nada ({stop})")
    return ForwardResult(
        data.segment,
        tuple(selected),
        tuple(steps),
        stop,
        tuple(f.year for f in data.folds),
    )


def _gain_pp(e: _Evaluation, current: dict[int, float]) -> float:
    return 100 * (e.gini_mean - float(np.mean(list(current.values()))))


def _step(
    data: SelectionData,
    step: int,
    name: str,
    decision: str,
    reason: str,
    e: _Evaluation,
    current: dict[int, float] | None,
) -> SelectionStep:
    comparable = current is not None and bool(e.gini_by_fold)
    return SelectionStep(
        step=step,
        variable=name,
        decision=decision,
        reason=reason,
        gini_mean=e.gini_mean,
        gini_by_fold=e.gini_by_fold,
        gain_pp=_gain_pp(e, current) if comparable else None,
        folds_improved=sum(e.gini_by_fold[y] > current[y] for y in e.gini_by_fold)
        if comparable
        else None,
        folds_wrong_sign=e.folds_wrong_sign,
        folds_constant=_folds_constant(data, name),
        max_vif=e.max_vif,
        max_vif_variable=e.max_vif_variable,
    )
