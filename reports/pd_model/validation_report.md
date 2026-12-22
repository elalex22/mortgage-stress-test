# Informe de validación de las scorecards de PD

Generado por `uv run python -m mortgage_stress_test.pd.validate --mode full` (docs/SPEC_fase2.md §7). Cómo leer cada medida: `docs/validacion_pd.md`.

- Modo de muestreo: `full`
- Error estándar del Gini: bootstrap de préstamos, 1000 réplicas, semilla 42; intervalo al 95 % por percentiles (decisión 66). No mide la incertidumbre de haber elegido y estimado el modelo.

## 1. Veredicto

**RECHAZADO (A2, A3)**

Un rechazo es un resultado del análisis, no un error de ejecución (decisión 64).

| condición | qué exige | comprobaciones | no cumplidas | resultado |
|---|---|---|---|---|
| A1 | Sin rojos en el test in-time (Gini, O/E, PSI y O/E por grado) | 34 | 0 | cumple |
| A2 | Sin rojos de Gini ni de PSI en el OOT normal | 6 | 1 | NO cumple |
| A3 | Gini mínimo en `current`, en el test in-time y en el OOT normal | 2 | 1 | NO cumple |

Comprobaciones que no se cumplen:

- **A2**, OOT normal, en mora: PSI por grado = 0.356 (límite 0.25).
- **A3**, OOT normal, al corriente: Gini = 0.524 (límite 0.6).

**A3: Gini mínimo del 60 % en `current`.** Decide el valor puntual; el intervalo dice si la distancia es clara.

- test in-time: 61.6 % [60.7, 62.6], cumple; el 60 % queda fuera del intervalo: la distancia es clara.
- OOT normal: 52.4 % [51.0, 53.8], NO cumple; el 60 % queda fuera del intervalo: la distancia es clara.

**Limitación y plan de análisis (decisión 64, escrito antes de ver el resultado).** El modelo no llega al Gini mínimo en `current`. El umbral no se baja. El LightGBM se comparará con la scorecard en las mismas muestras:

- si la supera en más de 5 puntos, el límite está en la forma del modelo (interacciones, tramos, segmentación);
- si la diferencia no se distingue de 0, apunta a la información disponible en el SFLLD;
- entre medias, las dos cosas en parte.

Semáforo (§7.2): caída de Gini ≤ 5 pp verde, ≤ 10 ámbar; |O/E − 1| ≤ 0.2 y ≤ 0.5; PSI ≤ 0.1 y ≤ 0.25.

## 2. Muestras

| muestra | segmento | filas | préstamos | defaults |
|---|---|---|---|---|
| train | current | 3.547.953 | 234.233 | 25.300 |
| train | delinquent | 48.293 | 19.155 | 15.725 |
| train | total | 3.596.246 | 234.534 | 41.025 |
| test_in_time | current | 2.848.130 | 187.905 | 20.399 |
| test_in_time | delinquent | 38.326 | 15.497 | 12.280 |
| test_in_time | total | 2.886.456 | 188.195 | 32.679 |
| oot_moratorium | current | 1.694.713 | 373.891 | 3.120 |
| oot_moratorium | delinquent | 47.632 | 22.246 | 4.539 |
| oot_moratorium | total | 1.742.345 | 374.947 | 7.659 |
| oot_normal | current | 4.714.752 | 447.661 | 14.284 |
| oot_normal | delinquent | 58.683 | 27.640 | 13.952 |
| oot_normal | total | 4.773.435 | 449.675 | 28.236 |

Los defaults son filas: un mismo default marca hasta cuatro snapshots de su préstamo.

## 3. Variables y modelo

- `current`: `ltv_indexed`, `classic_fico`, `num_borrowers_group`, `orig_dti`.
- `delinquent`: `ltv_indexed`, `delinquency_months`, `orig_dti`.

Filtros, tramos y contraste del LTV indexado con el ELTV: `binning_summary.md` y `features_summary_main.md`. Recorrido del forward, coeficientes, errores agrupados, VIF y puntos: `scorecard_summary.md`. Figuras: `woe_current.png` y `woe_delinquent.png`.

## 4. Discriminación, calibración y estabilidad

| muestra | segmento | Gini [IC 95 %] | caída (pp) | KS (%) | PD media (%) | tasa (%) | O/E | PSI |
|---|---|---|---|---|---|---|---|---|
| train | current | 62.1 % [61.3, 62.9] | - | 47.0 | 0.71 | 0.71 | 1.00 (verde) | - |
| train | delinquent | 43.3 % [41.9, 44.6] | - | 34.1 | 32.56 | 32.56 | 1.00 (verde) | - |
| train | total | 75.5 % [75.0, 76.1] | - | 57.8 | 1.14 | 1.14 | 1.00 (verde) | - |
| test in-time | current | 61.6 % [60.7, 62.6] | 0.4 (verde) | 46.6 | 0.71 | 0.72 | 1.01 (verde) | 0.000 (verde) |
| test in-time | delinquent | 45.0 % [43.4, 46.5] | -1.7 (verde) | 35.1 | 32.54 | 32.04 | 0.98 (verde) | 0.000 (verde) |
| test in-time | total | 74.9 % [74.3, 75.6] | 0.6 (verde) | 57.6 | 1.13 | 1.13 | 1.00 (verde) | 0.000 (verde) |
| OOT moratoria | current | 35.5 % [32.8, 38.3] | 26.6 (rojo) | 27.1 | 0.46 | 0.18 | 0.40 (rojo) | 0.096 (verde) |
| OOT moratoria | delinquent | 9.8 % [7.5, 12.0] | 33.5 (rojo) | 10.4 | 50.07 | 9.53 | 0.19 (rojo) | 1.219 (rojo) |
| OOT moratoria | total | 71.0 % [69.5, 72.5] | 4.5 (verde) | 57.6 | 1.82 | 0.44 | 0.24 (rojo) | 0.129 (ámbar) |
| OOT normal | current | 52.4 % [51.0, 53.8] | 9.6 (ámbar) | 39.8 | 0.43 | 0.30 | 0.71 (ámbar) | 0.133 (ámbar) |
| OOT normal | delinquent | 35.7 % [34.4, 37.1] | 7.6 (ámbar) | 30.5 | 35.94 | 23.78 | 0.66 (ámbar) | 0.356 (rojo) |
| OOT normal | total | 74.9 % [74.2, 75.7] | 0.6 (verde) | 58.8 | 0.86 | 0.59 | 0.68 (ámbar) | 0.136 (ámbar) |

La caída se mide frente al train, que mezcla todos los años del desarrollo. Parte de la caída de un año suelto viene de esa diferencia.

**CSI por variable** (informativo; mismas bandas que el PSI):

| muestra | segmento | variable | CSI |
|---|---|---|---|
| test in-time | current | `ltv_indexed` | 0.000 |
| test in-time | current | `classic_fico` | 0.000 |
| test in-time | current | `num_borrowers_group` | 0.000 |
| test in-time | current | `orig_dti` | 0.000 |
| OOT moratoria | current | `ltv_indexed` | 0.147 |
| OOT moratoria | current | `classic_fico` | 0.042 |
| OOT moratoria | current | `num_borrowers_group` | 0.020 |
| OOT moratoria | current | `orig_dti` | 0.177 |
| OOT normal | current | `ltv_indexed` | 0.329 |
| OOT normal | current | `classic_fico` | 0.045 |
| OOT normal | current | `num_borrowers_group` | 0.037 |
| OOT normal | current | `orig_dti` | 0.250 |
| test in-time | delinquent | `ltv_indexed` | 0.001 |
| test in-time | delinquent | `delinquency_months` | 0.000 |
| test in-time | delinquent | `orig_dti` | 0.002 |
| OOT moratoria | delinquent | `ltv_indexed` | 0.367 |
| OOT moratoria | delinquent | `delinquency_months` | 1.114 |
| OOT moratoria | delinquent | `orig_dti` | 0.381 |
| OOT normal | delinquent | `ltv_indexed` | 0.759 |
| OOT normal | delinquent | `delinquency_months` | 0.180 |
| OOT normal | delinquent | `orig_dti` | 0.390 |

## 5. Calibración por año

No se recalibra (decisión 49): la PD está anclada a la media del ciclo. **Debe** fallar por año; esa diferencia es lo que explicará el satélite de la Fase 3. En la CV, cada año se puntúa con un modelo ajustado solo con su pasado; las variables, en cambio, se eligieron con cinco de esos años, así que su Gini es algo optimista. Un fold no tiene PSI: sus grados salen de otro modelo y no se pueden comparar con los del train final.

| muestra | segmento | Gini [IC 95 %] | caída (pp) | KS (%) | PD media (%) | tasa (%) | O/E | PSI |
|---|---|---|---|---|---|---|---|---|
| CV 2005 | current | 58.5 % [53.0, 63.3] | 3.6 (verde) | 44.2 | 0.40 | 0.39 | 0.98 (verde) | - |
| CV 2005 | delinquent | 31.4 % [23.4, 39.1] | 11.9 (rojo) | 23.9 | 22.48 | 22.81 | 1.01 (verde) | - |
| CV 2005 | total | 74.2 % [70.6, 77.5] | 1.3 (verde) | 58.2 | 0.66 | 0.65 | 0.99 (verde) | - |
| CV 2006 | current | 62.6 % [58.2, 66.6] | -0.5 (verde) | 49.1 | 0.38 | 0.40 | 1.05 (verde) | - |
| CV 2006 | delinquent | 45.1 % [39.1, 51.5] | -1.8 (verde) | 38.1 | 22.76 | 23.51 | 1.03 (verde) | - |
| CV 2006 | total | 76.8 % [73.9, 79.5] | -1.3 (verde) | 59.1 | 0.63 | 0.66 | 1.04 (verde) | - |
| CV 2007 | current | 62.3 % [59.5, 65.2] | -0.2 (verde) | 48.2 | 0.40 | 0.71 | 1.75 (rojo) | - |
| CV 2007 | delinquent | 35.3 % [29.7, 40.8] | 8.1 (ámbar) | 26.4 | 23.44 | 27.01 | 1.15 (verde) | - |
| CV 2007 | total | 73.9 % [71.8, 76.0] | 1.6 (verde) | 56.9 | 0.71 | 1.05 | 1.49 (ámbar) | - |
| CV 2008 | current | 61.6 % [59.9, 63.2] | 0.5 (verde) | 47.2 | 0.45 | 1.82 | 3.99 (rojo) | - |
| CV 2008 | delinquent | 39.9 % [36.1, 43.5] | 3.4 (verde) | 29.4 | 28.12 | 45.95 | 1.63 (rojo) | - |
| CV 2008 | total | 71.9 % [70.6, 73.1] | 3.6 (verde) | 53.9 | 0.92 | 2.55 | 2.78 (rojo) | - |
| CV 2009 | current | 56.9 % [55.2, 58.6] | 5.2 (ámbar) | 42.8 | 0.60 | 1.95 | 3.26 (rojo) | - |
| CV 2009 | delinquent | 44.2 % [41.3, 47.2] | -0.9 (verde) | 33.8 | 34.46 | 49.32 | 1.43 (ámbar) | - |
| CV 2009 | total | 71.8 % [70.6, 73.0] | 3.7 (verde) | 53.3 | 1.40 | 3.07 | 2.19 (rojo) | - |
| CV 2010 | current | 59.2 % [57.0, 61.2] | 2.8 (verde) | 45.5 | 1.05 | 1.32 | 1.25 (ámbar) | - |
| CV 2010 | delinquent | 45.8 % [42.1, 49.3] | -2.5 (verde) | 36.5 | 42.12 | 40.44 | 0.96 (verde) | - |
| CV 2010 | total | 74.0 % [72.5, 75.4] | 1.5 (verde) | 55.5 | 1.92 | 2.14 | 1.12 (verde) | - |
| CV 2011 | current | 60.4 % [58.1, 62.4] | 1.7 (verde) | 46.6 | 1.24 | 1.10 | 0.88 (verde) | - |
| CV 2011 | delinquent | 45.4 % [41.6, 49.2] | -2.1 (verde) | 35.7 | 42.45 | 37.45 | 0.88 (verde) | - |
| CV 2011 | total | 73.7 % [72.2, 75.2] | 1.8 (verde) | 55.4 | 1.94 | 1.71 | 0.88 (verde) | - |
| CV 2012 | current | 56.6 % [53.5, 59.6] | 5.4 (ámbar) | 44.1 | 1.22 | 0.76 | 0.62 (ámbar) | - |
| CV 2012 | delinquent | 43.3 % [38.8, 47.9] | 0.0 (verde) | 35.8 | 39.92 | 30.59 | 0.77 (ámbar) | - |
| CV 2012 | total | 71.9 % [69.9, 73.9] | 3.6 (verde) | 54.7 | 1.81 | 1.21 | 0.67 (ámbar) | - |
| CV 2013 | current | 51.7 % [47.8, 55.4] | 10.4 (rojo) | 39.3 | 1.04 | 0.51 | 0.49 (rojo) | - |
| CV 2013 | delinquent | 36.8 % [31.2, 42.5] | 6.5 (ámbar) | 31.5 | 36.64 | 26.44 | 0.72 (ámbar) | - |
| CV 2013 | total | 70.3 % [67.6, 72.9] | 5.2 (ámbar) | 53.4 | 1.50 | 0.85 | 0.56 (ámbar) | - |
| CV 2014 | current | 48.8 % [44.5, 53.1] | 13.3 (rojo) | 36.5 | 0.88 | 0.39 | 0.44 (rojo) | - |
| CV 2014 | delinquent | 35.9 % [30.2, 42.2] | 7.4 (ámbar) | 34.1 | 33.87 | 26.18 | 0.77 (ámbar) | - |
| CV 2014 | total | 69.0 % [65.9, 71.8] | 6.5 (ámbar) | 50.7 | 1.22 | 0.66 | 0.54 (ámbar) | - |
| CV 2015 | current | 49.5 % [44.7, 54.1] | 12.6 (rojo) | 38.0 | 0.74 | 0.28 | 0.38 (rojo) | - |
| CV 2015 | delinquent | 37.9 % [31.4, 43.8] | 5.4 (ámbar) | 36.5 | 32.37 | 26.91 | 0.83 (verde) | - |
| CV 2015 | total | 72.0 % [68.9, 74.9] | 3.5 (verde) | 54.0 | 1.02 | 0.52 | 0.51 (ámbar) | - |
| CV 2016 | current | 46.4 % [41.7, 51.4] | 15.7 (rojo) | 35.7 | 0.65 | 0.29 | 0.44 (rojo) | - |
| CV 2016 | delinquent | 38.8 % [31.4, 45.6] | 4.6 (verde) | 36.9 | 31.03 | 23.95 | 0.77 (ámbar) | - |
| CV 2016 | total | 66.8 % [63.6, 70.1] | 8.7 (ámbar) | 48.5 | 0.88 | 0.47 | 0.53 (ámbar) | - |
| CV 2017 | current | 49.7 % [45.0, 54.3] | 12.3 (rojo) | 37.7 | 0.58 | 0.31 | 0.54 (ámbar) | - |
| CV 2017 | delinquent | 34.2 % [27.6, 40.4] | 9.1 (ámbar) | 32.3 | 31.61 | 23.61 | 0.75 (ámbar) | - |
| CV 2017 | total | 69.7 % [66.5, 72.6] | 5.8 (ámbar) | 53.1 | 0.86 | 0.52 | 0.61 (ámbar) | - |
| CV 2018 | current | 44.5 % [39.2, 49.4] | 17.6 (rojo) | 34.1 | 0.54 | 0.25 | 0.46 (rojo) | - |
| CV 2018 | delinquent | 35.3 % [28.4, 41.6] | 8.0 (ámbar) | 34.7 | 30.44 | 23.79 | 0.78 (ámbar) | - |
| CV 2018 | total | 68.8 % [65.4, 72.1] | 6.7 (ámbar) | 52.6 | 0.80 | 0.45 | 0.56 (ámbar) | - |
| OOT 2019 | current | 36.3 % [32.8, 40.1] | 25.8 (rojo) | 28.3 | 0.49 | 0.24 | 0.50 (rojo) | 0.071 (verde) |
| OOT 2019 | delinquent | 38.1 % [31.7, 44.2] | 5.2 (ámbar) | 36.6 | 27.97 | 14.75 | 0.53 (ámbar) | 0.140 (ámbar) |
| OOT 2019 | total | 58.6 % [55.8, 61.5] | 16.9 (rojo) | 43.2 | 0.74 | 0.38 | 0.51 (ámbar) | 0.073 (verde) |
| OOT 2020 | current | 34.7 % [31.4, 38.0] | 27.4 (rojo) | 26.7 | 0.46 | 0.17 | 0.37 (rojo) | 0.096 (verde) |
| OOT 2020 | delinquent | 7.2 % [4.6, 9.7] | 36.1 (rojo) | 8.4 | 50.94 | 8.12 | 0.16 (rojo) | 1.305 (rojo) |
| OOT 2020 | total | 71.3 % [69.6, 72.9] | 4.2 (verde) | 58.8 | 2.07 | 0.43 | 0.21 (rojo) | 0.140 (ámbar) |
| OOT 2021 | current | 41.1 % [37.3, 44.4] | 21.0 (rojo) | 31.5 | 0.40 | 0.17 | 0.43 (rojo) | 0.174 (ámbar) |
| OOT 2021 | delinquent | 18.0 % [15.4, 20.4] | 25.3 (rojo) | 17.5 | 50.39 | 18.61 | 0.37 (rojo) | 1.507 (rojo) |
| OOT 2021 | total | 81.0 % [79.5, 82.4] | -5.5 (verde) | 69.2 | 1.50 | 0.58 | 0.38 (rojo) | 0.201 (ámbar) |
| OOT 2022 | current | 46.6 % [43.5, 49.6] | 15.4 (rojo) | 35.4 | 0.38 | 0.23 | 0.62 (ámbar) | 0.220 (ámbar) |
| OOT 2022 | delinquent | 33.4 % [30.3, 36.4] | 9.9 (ámbar) | 31.3 | 35.74 | 21.05 | 0.59 (ámbar) | 0.611 (rojo) |
| OOT 2022 | total | 72.8 % [71.0, 74.6] | 2.7 (verde) | 57.2 | 0.77 | 0.47 | 0.60 (ámbar) | 0.225 (ámbar) |
| OOT 2023 | current | 53.2 % [51.0, 55.4] | 8.9 (ámbar) | 41.0 | 0.44 | 0.32 | 0.74 (ámbar) | 0.125 (ámbar) |
| OOT 2023 | delinquent | 46.7 % [44.3, 49.4] | -3.4 (verde) | 39.0 | 31.33 | 25.56 | 0.82 (verde) | 0.249 (ámbar) |
| OOT 2023 | total | 73.7 % [72.2, 75.1] | 1.8 (verde) | 57.4 | 0.76 | 0.59 | 0.77 (ámbar) | 0.127 (ámbar) |
| OOT 2024 | current | 54.2 % [52.1, 56.2] | 7.9 (ámbar) | 42.3 | 0.46 | 0.37 | 0.81 (verde) | 0.096 (verde) |
| OOT 2024 | delinquent | 45.8 % [43.5, 48.3] | -2.5 (verde) | 37.4 | 29.93 | 26.05 | 0.87 (verde) | 0.118 (ámbar) |
| OOT 2024 | total | 73.6 % [72.3, 74.8] | 1.9 (verde) | 57.3 | 0.80 | 0.66 | 0.84 (verde) | 0.097 (verde) |
| OOT 2025 | current | 55.9 % [53.8, 58.2] | 6.2 (ámbar) | 42.7 | 0.47 | 0.39 | 0.82 (verde) | 0.088 (verde) |
| OOT 2025 | delinquent | 43.6 % [40.2, 46.7] | -0.3 (verde) | 36.7 | 30.08 | 27.32 | 0.91 (verde) | 0.083 (verde) |
| OOT 2025 | total | 73.8 % [72.3, 75.2] | 1.7 (verde) | 57.0 | 0.78 | 0.66 | 0.86 (verde) | 0.088 (verde) |

**Rojos que no bloquean** (§7.3):

- `cv_2007`, al corriente: O/E 1.75.
- `cv_2008`, al corriente: O/E 3.99.
- `cv_2008`, en mora: O/E 1.63.
- `cv_2008`, total de la cartera: O/E 2.78.
- `cv_2009`, al corriente: O/E 3.26.
- `cv_2009`, total de la cartera: O/E 2.19.
- `cv_2013`, al corriente: O/E 0.49.
- `cv_2014`, al corriente: O/E 0.44.
- `cv_2015`, al corriente: O/E 0.38.
- `cv_2016`, al corriente: O/E 0.44.
- `cv_2018`, al corriente: O/E 0.46.
- `oot_moratorium`, al corriente: O/E 0.40.
- `oot_moratorium`, al corriente: caída de Gini de 26.6 puntos.
- `oot_moratorium`, en mora: O/E 0.19.
- `oot_moratorium`, en mora: caída de Gini de 33.5 puntos.
- `oot_moratorium`, en mora: PSI 1.219.
- `oot_moratorium`, total de la cartera: O/E 0.24.
- `oot_2019`, al corriente: O/E 0.50.
- `oot_2020`, al corriente: O/E 0.37.
- `oot_2020`, en mora: O/E 0.16.
- `oot_2020`, total de la cartera: O/E 0.21.
- `oot_2021`, al corriente: O/E 0.43.
- `oot_2021`, en mora: O/E 0.37.
- `oot_2021`, total de la cartera: O/E 0.38.

## 6. Calibración por grado

Color solo con al menos 30 defaults observados o esperados. Jeffreys es informativo: supone filas independientes. Cerca de 0, la PD se queda corta; cerca de 1, le sobra.

### test in-time

| segmento | grado | filas | defaults | PD media (%) | tasa (%) | O/E | color | Jeffreys |
|---|---|---|---|---|---|---|---|---|
| current | 1 | 157.551 | 45 | 0.04 | 0.03 | 0.76 | ámbar | 0.97 |
| current | 2 | 332.334 | 211 | 0.07 | 0.06 | 0.85 | verde | 0.99 |
| current | 3 | 510.358 | 729 | 0.15 | 0.14 | 0.97 | verde | 0.82 |
| current | 4 | 542.333 | 1.496 | 0.29 | 0.28 | 0.94 | verde | 0.99 |
| current | 5 | 557.090 | 3.142 | 0.57 | 0.56 | 0.98 | verde | 0.83 |
| current | 6 | 441.195 | 5.008 | 1.12 | 1.14 | 1.01 | verde | 0.24 |
| current | 7 | 211.956 | 5.212 | 2.19 | 2.46 | 1.12 | verde | 0.00 |
| current | 8 | 78.348 | 3.344 | 4.29 | 4.27 | 0.99 | verde | 0.64 |
| current | 9 | 16.277 | 1.160 | 8.32 | 7.13 | 0.86 | verde | 1.00 |
| current | 10 | 688 | 52 | 14.68 | 7.56 | 0.51 | ámbar | 1.00 |
| delinquent | 10 | 21.344 | 4.010 | 20.06 | 18.79 | 0.94 | verde | 1.00 |
| delinquent | 11 | 9.700 | 3.365 | 33.33 | 34.69 | 1.04 | verde | 0.00 |
| delinquent | 12 | 7.282 | 4.905 | 68.08 | 67.36 | 0.99 | verde | 0.91 |

### OOT normal

| segmento | grado | filas | defaults | PD media (%) | tasa (%) | O/E | color | Jeffreys |
|---|---|---|---|---|---|---|---|---|
| current | 1 | 414.674 | 149 | 0.04 | 0.04 | 0.96 | verde | 0.68 |
| current | 2 | 769.887 | 551 | 0.07 | 0.07 | 0.98 | verde | 0.71 |
| current | 3 | 979.633 | 1.213 | 0.15 | 0.12 | 0.85 | verde | 1.00 |
| current | 4 | 1.005.002 | 2.041 | 0.29 | 0.20 | 0.70 | ámbar | 1.00 |
| current | 5 | 871.418 | 3.443 | 0.56 | 0.40 | 0.70 | ámbar | 1.00 |
| current | 6 | 483.756 | 3.932 | 1.09 | 0.81 | 0.75 | ámbar | 1.00 |
| current | 7 | 149.330 | 2.049 | 2.11 | 1.37 | 0.65 | ámbar | 1.00 |
| current | 8 | 39.018 | 818 | 4.12 | 2.10 | 0.51 | ámbar | 1.00 |
| current | 9 | 2.034 | 88 | 8.17 | 4.33 | 0.53 | ámbar | 1.00 |
| delinquent | 10 | 32.181 | 4.498 | 18.69 | 13.98 | 0.75 | ámbar | 1.00 |
| delinquent | 11 | 4.288 | 1.027 | 30.64 | 23.95 | 0.78 | ámbar | 1.00 |
| delinquent | 12 | 22.214 | 8.427 | 61.96 | 37.94 | 0.61 | ámbar | 1.00 |

## 7. O/E por antigüedad

Ninguna scorecard incluye la edad del préstamo. Si el O/E cambia con ella, el satélite de la Fase 3 podría atribuir a la macro lo que es seasoning. Es un indicio, no una prueba: la edad y el calendario van juntos.

| año de antigüedad | train, current | train, delinquent | test in-time, current | test in-time, delinquent | OOT normal, current | OOT normal, delinquent |
|---|---|---|---|---|---|---|
| 0 | 0.57 | 0.89 | 0.61 | 0.90 | 0.50 | 0.76 |
| 1 | 0.94 | 1.03 | 0.97 | 1.08 | 0.71 | 0.74 |
| 2 | 1.19 | 1.09 | 1.16 | 1.07 | 0.71 | 0.69 |
| 3 | 1.30 | 1.07 | 1.17 | 1.00 | 0.74 | 0.59 |
| 4 | 1.14 | 1.00 | 1.20 | 0.98 | 0.90 | 0.62 |
| 5 | 1.18 | 0.96 | 1.25 | 0.93 | 0.93 | 0.64 |
| 6 | 1.25 | 0.95 | 1.27 | 0.91 | 0.90 | 0.60 |
| 7 | 1.30 | 0.95 | 1.32 | 0.97 | 0.92 | 0.62 |
| 8 | 1.15 | 0.88 | 1.33 | 0.94 | 0.82 | 0.58 |
| 9 | 1.29 | 0.96 | 1.34 | 0.94 | 0.90 | 0.63 |
| 10+ | 1.54 | 0.92 | 1.35 | 0.79 | 1.10 | 0.62 |

## 8. Overlay de la moratoria y variante `strict`

O/E del OOT moratoria con y sin forbearance. El de las filas en forbearance es el overlay: se documenta, no se aplica a la PD (§6.4). El otro separa el efecto de la moratoria del error general del periodo.

| segmento | en forbearance | filas | defaults | esperados | tasa (%) | O/E |
|---|---|---|---|---|---|---|
| current | false | 1.687.810 | 3.032 | 7747.43 | 0.18 | 0.39 |
| current | true | 6.903 | 88 | 49.80 | 1.27 | 1.77 |
| delinquent | false | 13.603 | 1.734 | 4112.60 | 12.75 | 0.42 |
| delinquent | true | 34.029 | 2.805 | 19738.19 | 8.24 | 0.14 |
| total | false | 1.701.413 | 4.766 | 11860.03 | 0.28 | 0.40 |
| total | true | 40.932 | 2.893 | 19787.99 | 7.07 | 0.15 |

Tasa observada con `main` y con `strict` frente a la PD, por trimestre: `strict_vs_main.csv` y `strict_vs_main_oot.png`. El modelo no se reentrena con `strict` (decisión 51).

## 9. Retador

Pendiente: el LightGBM se compara con la scorecard en la entrega siguiente (§5.2).

## 10. Limitaciones

- El modelo es de media del ciclo: su nivel por año no es de fiar hasta la Fase 3.
- El Gini de la CV es optimista y el del train mezcla 17 años (secciones 4 y 5).
- El intervalo del Gini supone el modelo fijo; Jeffreys, filas independientes.
- El resto, en SPEC_fase2 §9.
