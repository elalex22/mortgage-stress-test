"""SHAP del retador: qué variables usa y qué pares combina (docs/SPEC_fase2.md §5.2; decisión 72).

**Qué es SHAP.** Reparte la predicción de cada fila entre sus variables: cuánto sube o baja el log-odds cada una respecto a
la media. Los valores de una fila suman exactamente su predicción. La importancia de una variable es la media de |SHAP|.

**Interacciones.** Parte de lo que aporta una variable depende de otra: un LTV alto puede pesar más con un FICO bajo. SHAP
separa ese efecto conjunto y lo reparte a medias entre las dos, así que la interacción de un par es el doble del valor de
una celda. La scorecard no puede tener ninguna: por eso son la pista de qué forma le falta.

**Límite.** Describe la predicción, no el Gini. Una variable que mueve mucho pocas filas (la mora pasada en `current`) sale
con poca importancia aunque ayude a ordenar; lo que aporta lo mide B − C.

LightGBM calcula los SHAP, pero no las interacciones: esas salen de la librería `shap`. Las dos cuentas tienen que cuadrar.
"""

import lightgbm as lgb
import numpy as np
import polars as pl
import shap

from mortgage_stress_test.pd.challenger import ChallengerError, Encoder, Explanation
from mortgage_stress_test.pd.config import Phase2Config

# Diferencia máxima entre la suma de las interacciones y el SHAP nativo, en log-odds.
TOLERANCE = 1e-6


def interaction_values(booster: lgb.Booster, x: np.ndarray) -> np.ndarray:
    """Matriz filas × variables × variables. Falla si no suma los SHAP de LightGBM."""
    explainer = shap.TreeExplainer(booster, feature_perturbation="tree_path_dependent")
    values = np.asarray(explainer.shap_interaction_values(x))
    native = booster.predict(x, pred_contrib=True)[:, :-1]
    gap = float(np.abs(values.sum(axis=2) - native).max())
    if not gap <= TOLERANCE:
        raise ChallengerError(
            f"SHAP: las interacciones no suman la contribución de cada variable (diferencia de {gap:.2g})"
        )
    return values


def explain(
    booster: lgb.Booster, encoder: Encoder, frame: pl.DataFrame, config: Phase2Config
) -> Explanation:
    """Importancia y pares principales sobre una submuestra fija de `frame` (el train)."""
    settings = config.challenger.shap
    rng = np.random.default_rng(config.challenger.seed)
    # Todos los modelos de un segmento ven las mismas filas. Las primeras del sorteo son las de las interacciones.
    chosen = rng.permutation(frame.height)[: settings.rows]
    x = encoder.matrix(frame[chosen])
    contributions = np.abs(booster.predict(x, pred_contrib=True)[:, :-1]).mean(axis=0)
    importance = sorted(
        ((n, float(v)) for n, v in zip(encoder.names, contributions, strict=True)),
        key=lambda pair: (-pair[1], pair[0]),
    )
    values = interaction_values(booster, x[: settings.interaction_rows])
    strength = 2 * np.abs(values).mean(axis=0)
    names = encoder.names
    pairs = sorted(
        (
            (names[i], names[j], float(strength[i, j]))
            for i in range(len(names))
            for j in range(i + 1, len(names))
        ),
        key=lambda p: (-p[2], p[0], p[1]),
    )
    return Explanation(tuple(importance), tuple(pairs[: settings.top_pairs]))
