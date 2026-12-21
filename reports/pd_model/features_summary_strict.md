# Tabla de variables de la Fase 2: variante `strict`

Generado por `uv run python -m mortgage_stress_test.pd.features --variant strict` (docs/SPEC_fase2.md §2). Recuentos con supresión de celdas pequeñas (`<10`, `*`).

## Avisos

Ninguno.

## Cobertura del HPI

Nivel del índice usado en el LTV indexado: zip3 (incluye los zip3 que FHFA sustituye por el índice de su MSA o del resto del estado), estado como respaldo, o ninguno (PR y territorios, zip3 o estado nulos): entonces `ltv_indexed` es nulo.

| hpi_level | rows | pct_rows |
|---|---|---|
| zip3 | 22.320.177 | 99.68 |
| state | 1.192 | 0.01 |
| none | 71.042 | 0.32 |

## Nulos de las variables nuevas

| column | null_rows | pct_rows |
|---|---|---|
| ltv_indexed | 71.857 | 0.32 |
| sato | 0 | 0.00 |
| judicial_state | 71.042 | 0.32 |

## Estados con ejecución judicial

22 estados: CT, DE, FL, IA, IL, IN, KS, KY, LA, ME, ND, NE, NJ, NM, NY, OH, OK, PA, SC, SD, VT, WI.

Fuente: Cordell, L. y Lambie-Hanson, L. (2015), "A Cost-Benefit Analysis of Judicial Foreclosure Delay and a Preliminary Look at New Mortgage Servicing Rules", Federal Reserve Bank of Philadelphia, Working Paper 15-14, Figura 1 (p. 18) y p. 4.

`judicial_state` es `true` en esos estados, `false` en el resto de las 51 jurisdicciones que clasifica la fuente, y nulo (desconocido) fuera de ellas (PR, territorios) o con el estado nulo: la fuente no dice que sean extrajudiciales (decisión 42).
