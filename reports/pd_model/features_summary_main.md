# Tabla de variables de la Fase 2: variante `main`

Generado por `uv run python -m mortgage_stress_test.pd.features --variant main` (docs/SPEC_fase2.md §2). Recuentos con supresión de celdas pequeñas (`<10`, `*`).

## Avisos

Ninguno.

## Cobertura del HPI

Nivel del índice usado en el LTV indexado: zip3 (incluye los zip3 que FHFA sustituye por el índice de su MSA o del resto del estado), estado como respaldo, o ninguno (PR y territorios, zip3 o estado nulos): entonces `ltv_indexed` es nulo.

| hpi_level | rows | pct_rows |
|---|---|---|
| zip3 | 22.484.597 | 99.67 |
| state | 1.196 | 0.01 |
| none | 72.549 | 0.32 |

## Nulos de las variables nuevas

| column | null_rows | pct_rows |
|---|---|---|
| ltv_indexed | 73.364 | 0.33 |
| sato | 0 | 0.00 |
| judicial_state | 72.549 | 0.32 |

## Estados con ejecución judicial

22 estados: CT, DE, FL, IA, IL, IN, KS, KY, LA, ME, ND, NE, NJ, NM, NY, OH, OK, PA, SC, SD, VT, WI.

Fuente: Cordell, L. y Lambie-Hanson, L. (2015), "A Cost-Benefit Analysis of Judicial Foreclosure Delay and a Preliminary Look at New Mortgage Servicing Rules", Federal Reserve Bank of Philadelphia, Working Paper 15-14, Figura 1 (p. 18) y p. 4.

`judicial_state` es `true` en esos estados, `false` en el resto de las 51 jurisdicciones que clasifica la fuente, y nulo (desconocido) fuera de ellas (PR, territorios) o con el estado nulo: la fuente no dice que sean extrajudiciales (decisión 42).

## Contraste con el ELTV de Freddie Mac

Desde el snapshot 2017-06, filas con ELTV y LTV indexado. `diff` = ltv_indexed − eltv; `pct_large_diff` = % de filas con |diff| > 10. Avisa si Spearman < 0.8 o |mediana| > 10 (decisión 37; no bloquea).

| year | rows | loans | spearman | mean_diff | median_diff | pct_large_diff |
|---|---|---|---|---|---|---|
| 2017 | 735.827 | 279.768 | 0.95 | 1.09 | 0.82 | 7.97 |
| 2018 | 1.027.903 | 298.440 | 0.96 | 0.51 | 0.33 | 7.03 |
| 2019 | 1.118.957 | 331.575 | 0.96 | 0.14 | -0.01 | 6.19 |
| 2020 | 1.064.909 | 324.883 | 0.96 | 1.32 | 1.02 | 6.40 |
| 2021 | 898.078 | 276.797 | 0.96 | 3.91 | 3.31 | 15.64 |
| 2022 | 866.302 | 257.160 | 0.95 | 0.01 | -0.31 | 10.67 |
| 2023 | 1.006.438 | 283.826 | 0.98 | -0.10 | -0.30 | 4.19 |
| 2024 | 1.113.394 | 311.847 | 0.98 | -0.13 | -0.32 | 4.07 |
| 2025 | 587.595 | 306.783 | 0.98 | -0.46 | -0.48 | 4.30 |
