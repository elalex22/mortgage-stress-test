# Retador LightGBM: entrenamiento

Generado por `uv run python -m mortgage_stress_test.pd.train_challenger --mode full` (docs/SPEC_fase2.md §5.2; decisiones 68-72).

- Modo de muestreo: `full`. Solo se leen las filas de train y de calibración.
- lightgbm 4.7.0, shap 0.54.1, scikit-learn 1.10.0. Semilla 42, learning rate 0.05, sin restricciones monótonas.
- Es un diagnóstico: no sustituye a la scorecard. La comparación está en `validation_report.md` y no se puede deducir de estos Gini, que son de los folds con los que se eligió la rejilla.

## Modelos elegidos

| modelo | segmento | variables | hojas | filas por hoja | árboles | Gini medio de CV (%) | reserva |
|---|---|---|---|---|---|---|---|
| LGBM-A | current | 5 | 7 | 5000 | 200 | 55.5 | no |
| LGBM-B | current | 24 | 7 | 5000 | 400 | 66.9 | no |
| LGBM-C | current | 22 | 31 | 1000 | 200 | 60.4 | sí |
| LGBM-A | delinquent | 4 | 4 | 500 | 50 | 41.2 | no |
| LGBM-B | delinquent | 24 | 15 | 500 | 100 | 46.3 | sí |

**Reserva por capacidad (decisión 70):** el modelo eligió el valor más complejo de algún hiperparámetro, así que pudo quedarse corto. Un empate suyo con la scorecard no bastaría para concluir que falta información. La ganancia frente al valor contiguo ayuda a juzgar si importa. La rejilla no se amplía.

## LGBM-A, `current`

Variables: `ltv_indexed`, `classic_fico`, `num_borrowers_group`, `orig_dti`, `is_relief_refinance`.

**Hallazgos**

- `num_leaves` = 7 (borde simple): gana 1.64 pp de Gini de CV a 31.
- `min_data_in_leaf` = 5000 (borde simple): gana 0.08 pp de Gini de CV a 1000.
- Sin nulos al ajustar: `is_relief_refinance`. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas.

**Importancia** (media de |SHAP|, en log-odds; las 10 primeras)

| variable | media de abs(SHAP) |
|---|---|
| `classic_fico` | 0.782 |
| `ltv_indexed` | 0.497 |
| `num_borrowers_group` | 0.392 |
| `orig_dti` | 0.182 |
| `is_relief_refinance` | 0.063 |

**Pares con mayor interacción** (media en valor absoluto, en log-odds)

| variable 1 | variable 2 | interacción media |
|---|---|---|
| `ltv_indexed` | `classic_fico` | 0.089 |
| `classic_fico` | `num_borrowers_group` | 0.086 |
| `orig_dti` | `is_relief_refinance` | 0.060 |
| `ltv_indexed` | `orig_dti` | 0.057 |
| `classic_fico` | `orig_dti` | 0.044 |
| `num_borrowers_group` | `orig_dti` | 0.041 |
| `ltv_indexed` | `num_borrowers_group` | 0.040 |
| `classic_fico` | `is_relief_refinance` | 0.022 |
| `ltv_indexed` | `is_relief_refinance` | 0.020 |
| `num_borrowers_group` | `is_relief_refinance` | 0.002 |

## LGBM-B, `current`

Variables: `classic_fico`, `orig_ltv`, `orig_cltv`, `ltv_indexed`, `orig_dti`, `sato`, `orig_loan_term`, `mi_pct`, `delinquency_months`, `max_delinquency_12m`, `months_delinquent_12m`, `upb_ratio`, `loan_age_months`, `num_units_group`, `occupancy_status`, `property_type`, `loan_purpose`, `num_borrowers_group`, `first_time_homebuyer`, `is_relief_refinance`, `judicial_state`, `is_modified`, `in_forbearance_model`, `channel_group`.

**Hallazgos**

- `num_leaves` = 7 (borde simple): gana 1.18 pp de Gini de CV a 31.
- `min_data_in_leaf` = 5000 (borde simple): gana 0.46 pp de Gini de CV a 1000.
- Sin nulos al ajustar: `sato`, `orig_loan_term`, `mi_pct`, `max_delinquency_12m`, `months_delinquent_12m`, `upb_ratio`, `loan_age_months`, `is_relief_refinance`, `is_modified`. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas.

**Importancia** (media de |SHAP|, en log-odds; las 10 primeras)

| variable | media de abs(SHAP) |
|---|---|
| `classic_fico` | 0.618 |
| `ltv_indexed` | 0.580 |
| `loan_age_months` | 0.437 |
| `num_borrowers_group` | 0.298 |
| `upb_ratio` | 0.188 |
| `orig_ltv` | 0.146 |
| `orig_dti` | 0.143 |
| `loan_purpose` | 0.129 |
| `orig_loan_term` | 0.108 |
| `max_delinquency_12m` | 0.098 |

**Pares con mayor interacción** (media en valor absoluto, en log-odds)

| variable 1 | variable 2 | interacción media |
|---|---|---|
| `orig_ltv` | `ltv_indexed` | 0.144 |
| `upb_ratio` | `loan_age_months` | 0.101 |
| `orig_ltv` | `orig_cltv` | 0.100 |
| `ltv_indexed` | `loan_age_months` | 0.061 |
| `classic_fico` | `loan_age_months` | 0.056 |
| `classic_fico` | `ltv_indexed` | 0.052 |
| `classic_fico` | `num_borrowers_group` | 0.049 |
| `ltv_indexed` | `loan_purpose` | 0.046 |
| `ltv_indexed` | `upb_ratio` | 0.042 |
| `loan_age_months` | `num_borrowers_group` | 0.037 |

## LGBM-C, `current`

Variables: `classic_fico`, `orig_ltv`, `orig_cltv`, `ltv_indexed`, `orig_dti`, `sato`, `orig_loan_term`, `mi_pct`, `delinquency_months`, `upb_ratio`, `loan_age_months`, `num_units_group`, `occupancy_status`, `property_type`, `loan_purpose`, `num_borrowers_group`, `first_time_homebuyer`, `is_relief_refinance`, `judicial_state`, `is_modified`, `in_forbearance_model`, `channel_group`.

**Hallazgos**

- `num_leaves` = 31 (límite de capacidad): gana 0.67 pp de Gini de CV a 7.
- `min_data_in_leaf` = 1000 (límite de capacidad): gana 0.07 pp de Gini de CV a 5000.
- Sin nulos al ajustar: `sato`, `orig_loan_term`, `mi_pct`, `upb_ratio`, `loan_age_months`, `is_relief_refinance`, `is_modified`. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas.

**Importancia** (media de |SHAP|, en log-odds; las 10 primeras)

| variable | media de abs(SHAP) |
|---|---|
| `classic_fico` | 0.731 |
| `ltv_indexed` | 0.562 |
| `loan_age_months` | 0.485 |
| `num_borrowers_group` | 0.366 |
| `upb_ratio` | 0.215 |
| `orig_dti` | 0.157 |
| `orig_ltv` | 0.126 |
| `loan_purpose` | 0.120 |
| `orig_loan_term` | 0.078 |
| `sato` | 0.074 |

**Pares con mayor interacción** (media en valor absoluto, en log-odds)

| variable 1 | variable 2 | interacción media |
|---|---|---|
| `orig_ltv` | `ltv_indexed` | 0.158 |
| `upb_ratio` | `loan_age_months` | 0.131 |
| `ltv_indexed` | `loan_age_months` | 0.121 |
| `classic_fico` | `ltv_indexed` | 0.091 |
| `classic_fico` | `loan_age_months` | 0.082 |
| `classic_fico` | `num_borrowers_group` | 0.074 |
| `orig_ltv` | `orig_cltv` | 0.070 |
| `ltv_indexed` | `upb_ratio` | 0.058 |
| `ltv_indexed` | `orig_dti` | 0.049 |
| `orig_cltv` | `ltv_indexed` | 0.045 |

## LGBM-A, `delinquent`

Variables: `ltv_indexed`, `delinquency_months`, `orig_dti`, `is_relief_refinance`.

**Hallazgos**

- `num_leaves` = 4 (borde simple): gana 0.30 pp de Gini de CV a 15.
- `min_data_in_leaf` = 500 (borde simple): gana 0.18 pp de Gini de CV a 100.
- `trees` = 50 (borde simple): gana 0.05 pp de Gini de CV a 100.
- Sin nulos al ajustar: `delinquency_months`. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas.

**Importancia** (media de |SHAP|, en log-odds; las 10 primeras)

| variable | media de abs(SHAP) |
|---|---|
| `delinquency_months` | 0.527 |
| `ltv_indexed` | 0.231 |
| `orig_dti` | 0.034 |
| `is_relief_refinance` | 0.000 |

**Pares con mayor interacción** (media en valor absoluto, en log-odds)

| variable 1 | variable 2 | interacción media |
|---|---|---|
| `ltv_indexed` | `delinquency_months` | 0.024 |
| `ltv_indexed` | `orig_dti` | 0.014 |
| `delinquency_months` | `orig_dti` | 0.013 |
| `delinquency_months` | `is_relief_refinance` | 0.000 |
| `ltv_indexed` | `is_relief_refinance` | 0.000 |
| `orig_dti` | `is_relief_refinance` | 0.000 |

## LGBM-B, `delinquent`

Variables: `classic_fico`, `orig_ltv`, `orig_cltv`, `ltv_indexed`, `orig_dti`, `sato`, `orig_loan_term`, `mi_pct`, `delinquency_months`, `max_delinquency_12m`, `months_delinquent_12m`, `upb_ratio`, `loan_age_months`, `num_units_group`, `occupancy_status`, `property_type`, `loan_purpose`, `num_borrowers_group`, `first_time_homebuyer`, `is_relief_refinance`, `judicial_state`, `is_modified`, `in_forbearance_model`, `channel_group`.

**Hallazgos**

- `num_leaves` = 15 (límite de capacidad): gana 1.45 pp de Gini de CV a 4.
- `min_data_in_leaf` = 500 (borde simple): gana 0.54 pp de Gini de CV a 100.
- Sin nulos al ajustar: `orig_ltv`, `orig_cltv`, `sato`, `orig_loan_term`, `mi_pct`, `delinquency_months`, `max_delinquency_12m`, `months_delinquent_12m`, `upb_ratio`, `loan_age_months`, `is_relief_refinance`, `channel_group`. LightGBM trataría uno nuevo como un 0; `pd.validate` cuenta las filas.

**Importancia** (media de |SHAP|, en log-odds; las 10 primeras)

| variable | media de abs(SHAP) |
|---|---|
| `delinquency_months` | 0.497 |
| `ltv_indexed` | 0.274 |
| `max_delinquency_12m` | 0.228 |
| `months_delinquent_12m` | 0.120 |
| `loan_age_months` | 0.087 |
| `upb_ratio` | 0.062 |
| `orig_dti` | 0.056 |
| `loan_purpose` | 0.053 |
| `orig_ltv` | 0.050 |
| `classic_fico` | 0.035 |

**Pares con mayor interacción** (media en valor absoluto, en log-odds)

| variable 1 | variable 2 | interacción media |
|---|---|---|
| `delinquency_months` | `max_delinquency_12m` | 0.081 |
| `delinquency_months` | `months_delinquent_12m` | 0.071 |
| `ltv_indexed` | `months_delinquent_12m` | 0.069 |
| `orig_ltv` | `ltv_indexed` | 0.044 |
| `ltv_indexed` | `loan_age_months` | 0.040 |
| `classic_fico` | `loan_age_months` | 0.037 |
| `ltv_indexed` | `delinquency_months` | 0.026 |
| `max_delinquency_12m` | `months_delinquent_12m` | 0.025 |
| `months_delinquent_12m` | `loan_age_months` | 0.024 |
| `ltv_indexed` | `max_delinquency_12m` | 0.024 |

## Cómo leer SHAP

- Describe la predicción del modelo, no su Gini. Una variable que mueve mucho a pocas filas, como la mora pasada en `current`, sale con poca importancia aunque ayude a ordenar. Lo que aporta lo mide B − C.
- Las variables correlacionadas (`orig_ltv`, `orig_cltv`, `ltv_indexed`) se reparten el mérito.
- Submuestra fija del train: 20000 filas para la importancia y 2000 para las interacciones.
