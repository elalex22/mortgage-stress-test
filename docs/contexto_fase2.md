# Contexto de la Fase 2: modelo de PD a 12 meses

## Objetivo
Estimar la PD a 12 meses de cada préstamo en cada snapshot, con un modelo campeón
interpretable (scorecard logística con WoE) y un retador (gradient boosting),
validados como lo haría un equipo de riesgos (IFRS 9 / Basilea).

## Punto de partida (Fase 1, v0.1-fase1)
- Tabla de modelización en data/processed (variantes main y strict), ~22,5 M filas,
  snapshots trimestrales de 1999-03 a 2025-06.
- representative_from = 2002-03 (solo se modeliza desde esa fecha).
- EDA en reports/eda: FICO, LTV y DTI discriminan; el DTI ausente es informativo.

## Decisiones ya tomadas
- Validación temporal con ventana expansiva por snapshot_date; nunca k-fold aleatorio.
- Medir por separado discriminación (Gini, KS) y calibración (PD media frente a
  tasa observada, por año y por decil). Se espera que la calibración se rompa en
  2007-2010: esa evidencia justificará el modelo satélite (Fase 3).
- Primera tarea: LTV actual indexado con el HPI de FHFA (estado o zip3; msa no
  sirve, cobertura mínima del 44 %). El ELTV solo existe desde 04/2017.
- DTI ausente como categoría propia (estructural en Relief Refinance; informativo
  en el resto). Nunca imputar con la mediana.
- is_relief_refinance como variable; num_borrowers agrupado en 1 y 2+.
- Variante main como referencia; strict como análisis de sensibilidad.
- Clave de la API de FRED en .env (variable de entorno FRED_API_KEY), nunca en
  el código.

## Decisiones abiertas (para la entrevista)
- Muestreo: por préstamo (hash), por frecuencia de snapshot o ambos; tamaño.
- Cortes temporales de entrenamiento, validación y test fuera de tiempo.
- Lista de variables candidatas y criterios de selección (IV, correlación, estabilidad).
- Monotonía del WoE y tratamiento de la irregularidad del LTV 91-95 %.
- Métricas y umbrales de aceptación del modelo.
- Si se entrena también un modelo con la variante strict.