# Selección forward y scorecards

- Modo de muestreo: `full`
- Forward (§4.5): en cada paso entra la candidata con mayor Gini medio en el test de los folds, si con ella todos los coeficientes son negativos y todos los VIF < 5 en el desarrollo completo. Parada: mejora < 0.5 puntos o 15 variables.
- Modelo final: logit de statsmodels 0.15.0 sobre los WoE. El error estándar agrupado por préstamo es el válido; el error sin agrupar trata como independientes los snapshots de un mismo préstamo y solo se muestra para comparar.
- Puntos (§5.1): 600 a odds 50:1 y 20 más cada vez que los odds se doblan. Más puntos = menos riesgo. Aquí van redondeados; en los JSON, no.
- Los p-valores son optimistas: no descuentan que las variables se eligieron con los mismos datos.

## Segmento `current`

### Recorrido del forward (Gini en %)

| paso | variable | Gini medio | mejora (pp) | 2006 | 2009 | 2012 | 2015 | 2018 | folds en que mejora |
|---|---|---|---|---|---|---|---|---|---|
| 0 | ltv_indexed | 32.3 | - | 36.0 | 45.7 | 40.8 | 25.5 | 13.3 | - |
| 1 | classic_fico | 50.5 | 18.19 | 58.6 | 54.7 | 54.4 | 45.8 | 38.9 | 5 |
| 2 | num_borrowers_group | 53.4 | 2.92 | 62.2 | 55.7 | 56.1 | 48.6 | 44.3 | 5 |
| 3 | orig_dti | 54.0 | 0.63 | 62.6 | 56.9 | 56.6 | 49.5 | 44.5 | 5 |

Parada: la mejor candidata (sato) mejora el Gini medio en 0.34 puntos, menos de 0.5.

### Coeficientes

| variable | coeficiente | error agrupado | error sin agrupar | z | p-valor | IC 95 % | VIF |
|---|---|---|---|---|---|---|---|
| intercept | -4.9535 | 0.0126 | 0.0075 | -394.3 | < 0.001 | [-4.9781, -4.9289] | - |
| ltv_indexed | -0.8578 | 0.0135 | 0.0076 | -63.7 | < 0.001 | [-0.8842, -0.8315] | 1.05 |
| classic_fico | -0.8960 | 0.0153 | 0.0086 | -58.4 | < 0.001 | [-0.9261, -0.8660] | 1.04 |
| num_borrowers_group | -0.8479 | 0.0365 | 0.0211 | -23.2 | < 0.001 | [-0.9195, -0.7762] | 1.02 |
| orig_dti | -0.5959 | 0.0274 | 0.0147 | -21.7 | < 0.001 | [-0.6496, -0.5421] | 1.06 |

### Puntos por tramo

| variable | tramo | WoE | puntos |
|---|---|---|---|
| ltv_indexed | (-inf, 23.5351) | 1.483 | 194 |
| ltv_indexed | [23.5351, 39.8954) | 1.216 | 188 |
| ltv_indexed | [39.8954, 53.4017) | 0.809 | 178 |
| ltv_indexed | [53.4017, 64.6131) | 0.422 | 168 |
| ltv_indexed | [64.6131, 73.0815) | 0.134 | 161 |
| ltv_indexed | [73.0815, 80.0008) | -0.084 | 155 |
| ltv_indexed | [80.0008, 93.1465) | -0.712 | 140 |
| ltv_indexed | [93.1465, inf) | -1.539 | 119 |
| ltv_indexed | Missing | -0.494 | 145 |
| classic_fico | (-inf, 645.5) | -1.204 | 126 |
| classic_fico | [645.5, 667.5) | -0.975 | 132 |
| classic_fico | [667.5, 696.5) | -0.630 | 141 |
| classic_fico | [696.5, 725.5), incluye Missing | -0.244 | 151 |
| classic_fico | [725.5, 751.5) | 0.142 | 161 |
| classic_fico | [751.5, 769.5) | 0.600 | 173 |
| classic_fico | [769.5, 789.5) | 1.091 | 186 |
| classic_fico | [789.5, inf) | 1.570 | 198 |
| num_borrowers_group | 1, incluye Missing | -0.304 | 150 |
| num_borrowers_group | 2+ | 0.307 | 165 |
| orig_dti | (-inf, 19.5) | 0.922 | 173 |
| orig_dti | [19.5, 25.5) | 0.621 | 168 |
| orig_dti | [25.5, 28.5) | 0.389 | 164 |
| orig_dti | [28.5, 34.5) | 0.169 | 160 |
| orig_dti | [34.5, 38.5) | -0.075 | 156 |
| orig_dti | [38.5, 45.5) | -0.203 | 154 |
| orig_dti | [45.5, 50.5) | -0.548 | 148 |
| orig_dti | [50.5, inf) | -0.900 | 142 |
| orig_dti | Missing | -0.405 | 151 |
| orig_dti | Relief Refinance (WoE 0) | 0.000 | 158 |

### Hallazgos

- mi_pct: descartada en el último paso; añadirla cambiaría el Gini medio en 0.02 puntos. Motivo: coeficiente con signo incorrecto: mi_pct
- upb_ratio: descartada en el último paso; añadirla cambiaría el Gini medio en 0.24 puntos. Motivo: coeficiente con signo incorrecto: upb_ratio

## Segmento `delinquent`

### Recorrido del forward (Gini en %)

| paso | variable | Gini medio | mejora (pp) | 2006 | 2009 | 2012 | 2015 | 2018 | folds en que mejora |
|---|---|---|---|---|---|---|---|---|---|
| 0 | ltv_indexed | 13.3 | - | 14.7 | 23.5 | 18.0 | 5.7 | 4.7 | - |
| 1 | delinquency_months | 40.5 | 27.20 | 42.8 | 44.0 | 43.0 | 38.0 | 34.8 | 5 |
| 2 | orig_dti | 41.2 | 0.65 | 45.1 | 44.2 | 43.3 | 37.9 | 35.3 | 4 |

Parada: la mejor candidata (loan_age_months) mejora el Gini medio en 0.10 puntos, menos de 0.5.

### Coeficientes

| variable | coeficiente | error agrupado | error sin agrupar | z | p-valor | IC 95 % | VIF |
|---|---|---|---|---|---|---|---|
| intercept | -0.7272 | 0.0174 | 0.0106 | -41.7 | < 0.001 | [-0.7613, -0.6930] | - |
| ltv_indexed | -0.9172 | 0.0445 | 0.0263 | -20.6 | < 0.001 | [-1.0044, -0.8299] | 1.03 |
| delinquency_months | -0.9845 | 0.0167 | 0.0136 | -59.1 | < 0.001 | [-1.0172, -0.9519] | 1.01 |
| orig_dti | -0.5869 | 0.1126 | 0.0680 | -5.2 | < 0.001 | [-0.8076, -0.3663] | 1.02 |

### Puntos por tramo

| variable | tramo | WoE | puntos |
|---|---|---|---|
| ltv_indexed | (-inf, 46.1914) | 0.494 | 182 |
| ltv_indexed | [46.1914, 65.5496) | 0.278 | 177 |
| ltv_indexed | [65.5496, 71.875) | 0.204 | 175 |
| ltv_indexed | [71.875, 80.0742) | 0.017 | 170 |
| ltv_indexed | [80.0742, 84.896) | -0.255 | 163 |
| ltv_indexed | [84.896, 92.5191) | -0.355 | 160 |
| ltv_indexed | [92.5191, 99.6782) | -0.518 | 156 |
| ltv_indexed | [99.6782, inf) | -0.942 | 144 |
| ltv_indexed | Missing | -0.120 | 166 |
| delinquency_months | (-inf, 1.5) | 0.411 | 181 |
| delinquency_months | [1.5, inf) | -1.480 | 127 |
| orig_dti | (-inf, 18.5) | 0.362 | 176 |
| orig_dti | [18.5, 26.5) | 0.206 | 173 |
| orig_dti | [26.5, 32.5) | 0.060 | 170 |
| orig_dti | [32.5, 36.5) | 0.056 | 170 |
| orig_dti | [36.5, 41.5) | -0.003 | 169 |
| orig_dti | [41.5, 45.5) | -0.042 | 169 |
| orig_dti | [45.5, 50.5) | -0.137 | 167 |
| orig_dti | [50.5, inf) | -0.318 | 164 |
| orig_dti | Missing | 0.123 | 171 |
| orig_dti | Relief Refinance (WoE 0) | 0.000 | 169 |

### Hallazgos

- orig_cltv: descartada en el último paso; añadirla cambiaría el Gini medio en 0.00 puntos. Motivo: coeficiente con signo incorrecto: orig_cltv
