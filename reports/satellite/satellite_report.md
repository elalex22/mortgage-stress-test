# Informe del modelo satélite (Fase 3)

Generado por `uv run python -m mortgage_stress_test.satellite.fit` (docs/SPEC_fase3.md). No editar a mano. El porqué de cada decisión y la lectura de los resultados están en `docs/decisions/0003-modelo-satelite.md`.

**La scorecard que hay debajo está RECHAZADA (A2 y A3) y congelada** (decisión 73). El satélite corrige el nivel de la PD según el ciclo, no el orden entre préstamos.

`z` es el índice del ciclo: en logit, cuánto se desvían los impagos de lo que dice la scorecard una vez descontadas la antigüedad y la cosecha.

## 1. Veredicto

| segmento | usa en la Fase 4 | paso | estado |
|---|---|---|---|
| current | `fallback` | 1 | rechazado |
| delinquent | `fallback` | 1 | rechazado |

`main` es el principal; `no_price`, el principal sin el precio; `fallback`, el repliegue: la senda del índice observada en 2007-2011, **sin modelo macro**. Un rechazo es un resultado, no un error (decisión 92).

**Cambio posterior a los resultados (P21, 2026-12-29; SPEC_fase3 §13).** La senda de repliegue prerregistrada arrancaba en el nivel de 2006T4, por debajo del base. La que aplica la Fase 4 le suma el salto con el nivel reciente, que se desvanece como en §7.3. `scenario_index.csv` publica las dos, con `specification = fallback`: `anchor = none`, la prerregistrada, y `anchor = decay`, la corregida (`used = true`). No cambia el veredicto, los criterios ni los coeficientes.

## 2. Criterios y pruebas de uso

| paso | segmento | criterio | comprobación | valor | límite | cumple |
|---|---|---|---|---|---|---|
| 1 | current | C1 | signo del nivel del paro (> 0) | 0.003 | 0.000 | sí |
| 1 | current | C1 | signo del cambio del paro (> 0) | 0.136 | 0.000 | sí |
| 1 | current | C1 | el mejor límite inferior de los dos del paro (> 0) | -0.067 | 0.000 | **no** |
| 1 | current | C2 | límite inferior del precio (≤ 0) | -8.553 | 0.000 | sí |
| 1 | current | U1 | error fuera de bloque frente al de la media (menor) | 0.473 | 0.438 | **no** |
| 1 | current | U1 | sin 2007-11: ẑ de 2008-09 frente a 2005-06 (mayor) | -0.571 | -0.378 | **no** |
| 1 | current | U2 | subida ajustada en la crisis frente a la mínima (≥) | 0.949 | 0.905 | sí |
| 1 | current | U3 | mínimo de adverso − base (≥ 0) | -0.357 | 0.000 | **no** |
| 1 | delinquent | C1 | signo del nivel del paro (> 0) | 0.054 | 0.000 | sí |
| 1 | delinquent | C1 | signo del cambio del paro (> 0) | 0.149 | 0.000 | sí |
| 1 | delinquent | C1 | el mejor límite inferior de los dos del paro (> 0) | 0.048 | 0.000 | sí |
| 1 | delinquent | C2 | límite inferior del precio (≤ 0) | -3.055 | 0.000 | sí |
| 1 | delinquent | U1 | error fuera de bloque frente al de la media (menor) | 0.132 | 0.195 | sí |
| 1 | delinquent | U1 | sin 2007-11: ẑ de 2008-09 frente a 2005-06 (mayor) | 0.392 | -0.283 | sí |
| 1 | delinquent | U2 | subida ajustada en la crisis frente a la mínima (≥) | 0.992 | 0.753 | sí |
| 1 | delinquent | U3 | mínimo de adverso − base (≥ 0) | -0.064 | 0.000 | **no** |

### Bloques fuera (U1)

| paso | segmento | bloque | crisis | error del modelo | error de la media |
|---|---|---|---|---|---|
| 1 | current | 2002-03 a 2006-12 | no | 0.546 | 0.600 |
| 1 | current | 2007-03 a 2011-12 | sí | 0.784 | 0.527 |
| 1 | current | 2012-03 a 2019-03 | no | 0.142 | 0.250 |
| 1 | current | 2021-06 a 2025-06 | no | 0.731 | 0.464 |
| 1 | delinquent | 2002-03 a 2006-12 | no | 0.131 | 0.196 |
| 1 | delinquent | 2007-03 a 2011-12 | sí | 0.133 | 0.507 |
| 1 | delinquent | 2012-03 a 2019-03 | no | 0.107 | 0.141 |
| 1 | delinquent | 2021-06 a 2025-06 | no | 0.157 | 0.248 |

## 3. Coeficientes: las tres especificaciones de cosecha

Coeficiente e intervalo al 95 % que decide (el más ancho entre Newey-West y el bootstrap). Edad, periodo y cosecha no se pueden separar sin un supuesto: comparar las tres columnas muestra cuánto depende de él.

### current

| término | principal | sin cosecha | cosechas de dos en dos |
|---|---|---|---|
| constante | -0.210 [-1.082; 0.733] | -1.014 [-1.459; -0.610] | -0.130 [-1.078; 0.885] |
| paro, nivel | 0.003 [-0.134; 0.120] | 0.139 [0.079; 0.201] | -0.011 [-0.164; 0.117] |
| paro, cambio | 0.136 [-0.067; 0.403] | 0.274 [0.188; 0.454] | 0.115 [-0.143; 0.378] |
| precio | -3.072 [-8.553; 2.406] | -1.308 [-5.603; 1.340] | -3.380 [-9.442; 2.707] |

### delinquent

| término | principal | sin cosecha | cosechas de dos en dos |
|---|---|---|---|
| constante | -0.407 [-0.664; -0.152] | -0.685 [-0.938; -0.489] | -0.362 [-0.678; -0.035] |
| paro, nivel | 0.054 [0.016; 0.092] | 0.099 [0.067; 0.138] | 0.047 [0.001; 0.093] |
| paro, cambio | 0.149 [0.048; 0.233] | 0.186 [0.110; 0.266] | 0.135 [0.003; 0.223] |
| precio | -1.934 [-3.055; 0.045] | -1.452 [-3.008; 0.706] | -2.166 [-3.559; 0.367] |

## 4. Sensibilidades

Se publican todas; ninguna puede sustituir al principal. La tabla completa, con todos los intervalos, está en `coefficients.csv`.

### current

| especificación | n | paro, nivel | paro, cambio | precio | otros |
|---|---|---|---|---|---|
| principal | 86 | 0.003 [-0.134; 0.120] | 0.136 [-0.067; 0.403] | -3.072 [-8.553; 2.406] | — |
| sin cosecha | 86 | 0.139 [0.079; 0.201] | 0.274 [0.188; 0.454] | -1.308 [-5.603; 1.340] | — |
| cosechas de dos en dos | 86 | -0.011 [-0.164; 0.117] | 0.115 [-0.143; 0.378] | -3.380 [-9.442; 2.707] | — |
| sin el resto de 2021 | 83 | -0.006 [-0.113; 0.124] | 0.136 [-0.039; 0.395] | -4.337 [-8.559; 1.681] | — |
| ventana t a t+4 | 86 | 0.023 [-0.110; 0.164] | 0.125 [-0.012; 0.475] | -3.010 [-8.396; 3.814] | — |
| ventana t−2 a t+2 | 86 | -0.023 [-0.163; 0.073] | 0.118 [-0.114; 0.330] | -3.450 [-8.456; 1.157] | — |
| con el índice anterior | 84 | -0.023 [-0.042; 0.016] | 0.030 [-0.035; 0.078] | -0.477 [-1.643; 0.689] | índice anterior 0.919 [0.588; 0.973] |
| en diferencias | 84 | 0.079 [0.007; 0.161] | 0.118 [-0.004; 0.165] | -1.888 [-3.869; -0.207] | — |
| paro: solo el cambio | 86 | — | 0.134 [-0.072; 0.367] | -3.145 [-6.455; 0.853] | — |
| paro: solo el nivel | 86 | -0.027 [-0.155; 0.089] | — | -5.327 [-10.172; -2.759] | — |
| PIB en lugar del paro | 85 | — | — | -3.300 [-6.805; -1.052] | PIB -0.085 [-0.139; 0.089] |
| con el tipo hipotecario | 85 | 0.024 [-0.107; 0.123] | 0.166 [-0.035; 0.381] | -3.503 [-8.237; 1.755] | tipo hipotecario 0.148 [-0.054; 0.221] |
| con el diferencial BBB | 85 | -0.009 [-0.137; 0.116] | 0.086 [-0.110; 0.441] | -2.984 [-9.357; 2.648] | diferencial BBB 0.104 [-0.327; 0.475] |
| desde 2013-03 | 42 | 0.100 [-0.328; 0.162] | 0.699 [-0.255; 0.782] | 7.463 [-14.497; 19.139] | — |

### delinquent

| especificación | n | paro, nivel | paro, cambio | precio | otros |
|---|---|---|---|---|---|
| principal | 86 | 0.054 [0.016; 0.092] | 0.149 [0.048; 0.233] | -1.934 [-3.055; 0.045] | — |
| sin cosecha | 86 | 0.099 [0.067; 0.138] | 0.186 [0.110; 0.266] | -1.452 [-3.008; 0.706] | — |
| cosechas de dos en dos | 86 | 0.047 [0.001; 0.093] | 0.135 [0.003; 0.223] | -2.166 [-3.559; 0.367] | — |
| sin el resto de 2021 | 83 | 0.057 [0.011; 0.093] | 0.147 [0.018; 0.211] | -1.749 [-3.288; -0.209] | — |
| ventana t a t+4 | 86 | 0.077 [0.031; 0.131] | 0.131 [0.055; 0.272] | -1.542 [-2.898; 1.187] | — |
| ventana t−2 a t+2 | 86 | 0.028 [-0.003; 0.056] | 0.145 [0.032; 0.199] | -2.436 [-3.644; -1.228] | — |
| con el índice anterior | 84 | 0.018 [-0.002; 0.058] | 0.089 [0.017; 0.156] | -0.940 [-1.808; -0.137] | índice anterior 0.493 [0.210; 0.554] |
| en diferencias | 84 | 0.084 [-0.014; 0.170] | 0.096 [-0.040; 0.162] | -1.675 [-3.813; 0.224] | — |
| paro: solo el cambio | 86 | — | 0.108 [-0.004; 0.174] | -3.445 [-4.515; -1.041] | — |
| paro: solo el nivel | 86 | 0.022 [-0.022; 0.087] | — | -4.389 [-6.387; -1.703] | — |
| PIB en lugar del paro | 85 | — | — | -3.841 [-5.224; -0.874] | PIB -0.053 [-0.116; 0.093] |
| con el tipo hipotecario | 85 | 0.052 [0.005; 0.094] | 0.142 [0.013; 0.211] | -1.769 [-2.942; 0.253] | tipo hipotecario -0.036 [-0.097; 0.073] |
| con el diferencial BBB | 85 | 0.062 [0.014; 0.090] | 0.169 [0.033; 0.227] | -1.896 [-3.467; -0.010] | diferencial BBB -0.042 [-0.115; 0.121] |
| desde 2013-03 | 42 | 0.079 [-0.082; 0.299] | 0.233 [-0.066; 0.406] | -1.922 [-6.080; 15.746] | — |

## 5. Años recientes: residuos y residuo de partida

Residuo medio (`z − ẑ`) de cada año y `r0`, el residuo de 2024-09 a 2025-06 del que arranca la proyección. En la dinámica y en las diferencias el residuo es a un paso, partiendo del índice observado el trimestre anterior, y no se anclan: no son comparables con las demás. El detalle trimestral está en `residuals.csv`.

### current

| especificación | 2022 | 2023 | 2024 | 2025 (ene-jun) | r0 |
|---|---|---|---|---|---|
| principal | 0.320 | 0.457 | 0.533 | 0.517 | 0.502 |
| sin cosecha | 0.076 | 0.116 | 0.162 | 0.122 | 0.122 |
| cosechas de dos en dos | 0.363 | 0.462 | 0.518 | 0.503 | 0.487 |
| sin el resto de 2021 | 0.340 | 0.459 | 0.522 | 0.496 | 0.482 |
| ventana t a t+4 | 0.304 | 0.507 | 0.565 | 0.568 | 0.545 |
| ventana t−2 a t+2 | 0.409 | 0.418 | 0.492 | 0.477 | 0.467 |
| con el índice anterior | 0.047 | 0.014 | -0.009 | 0.006 | — |
| en diferencias | -0.008 | 0.029 | 0.002 | 0.014 | — |
| paro: solo el cambio | 0.316 | 0.454 | 0.530 | 0.513 | 0.499 |
| paro: solo el nivel | 0.304 | 0.504 | 0.551 | 0.522 | 0.503 |
| PIB en lugar del paro | 0.326 | 0.602 | 0.598 | 0.588 | 0.565 |
| con el tipo hipotecario | 0.063 | 0.469 | 0.596 | 0.626 | 0.561 |
| con el diferencial BBB | 0.282 | 0.475 | 0.599 | 0.625 | 0.579 |
| desde 2013-03 | 0.100 | -0.004 | 0.214 | 0.261 | 0.264 |

### delinquent

| especificación | 2022 | 2023 | 2024 | 2025 (ene-jun) | r0 |
|---|---|---|---|---|---|
| principal | -0.146 | 0.136 | 0.127 | 0.186 | 0.147 |
| sin cosecha | -0.236 | 0.035 | 0.023 | 0.075 | 0.041 |
| cosechas de dos en dos | -0.124 | 0.152 | 0.119 | 0.175 | 0.134 |
| sin el resto de 2021 | -0.151 | 0.130 | 0.119 | 0.178 | 0.139 |
| ventana t a t+4 | -0.151 | 0.178 | 0.161 | 0.241 | 0.191 |
| ventana t−2 a t+2 | -0.073 | 0.101 | 0.080 | 0.145 | 0.107 |
| con el índice anterior | -0.055 | 0.067 | 0.031 | 0.118 | — |
| en diferencias | 0.022 | 0.051 | -0.013 | 0.099 | — |
| paro: solo el cambio | -0.224 | 0.073 | 0.062 | 0.120 | 0.077 |
| paro: solo el nivel | -0.164 | 0.187 | 0.146 | 0.192 | 0.147 |
| PIB en lugar del paro | -0.213 | 0.181 | 0.114 | 0.090 | 0.086 |
| con el tipo hipotecario | -0.075 | 0.143 | 0.121 | 0.100 | 0.104 |
| con el diferencial BBB | -0.121 | 0.140 | 0.111 | 0.089 | 0.090 |
| desde 2013-03 | -0.174 | 0.054 | 0.046 | 0.101 | 0.065 |

## 6. Trimestres excluidos (COVID)

No estiman nada. Su índice se calcula con la edad y la cosecha fijas y sin las filas en ayuda, así que la diferencia con lo predicho no recoge todo el efecto de las ayudas, y quienes no la pidieron son un grupo seleccionado.

### current

| snapshot | índice observado | predicho | diferencia |
|---|---|---|---|
| 2019-06 | -0.569 | -0.357 | -0.211 |
| 2019-09 | -0.506 | 0.950 | -1.456 |
| 2019-12 | -0.401 | 0.370 | -0.770 |
| 2020-03 | -0.267 | 0.054 | -0.320 |
| 2020-06 | -0.988 | -0.087 | -0.901 |
| 2020-09 | -1.046 | -1.513 | 0.467 |
| 2020-12 | -0.904 | -1.175 | 0.270 |
| 2021-03 | -0.693 | -1.059 | 0.366 |

### delinquent

| snapshot | índice observado | predicho | diferencia |
|---|---|---|---|
| 2019-06 | -0.648 | -0.307 | -0.342 |
| 2019-09 | -0.532 | 1.202 | -1.734 |
| 2019-12 | -0.784 | 0.630 | -1.414 |
| 2020-03 | -0.975 | 0.337 | -1.312 |
| 2020-06 | -1.163 | 0.228 | -1.391 |
| 2020-09 | -1.295 | -1.241 | -0.054 |
| 2020-12 | -1.172 | -0.903 | -0.269 |
| 2021-03 | -1.321 | -0.808 | -0.514 |

## 7. Contraste por estado

Los mismos tres coeficientes estimados con las diferencias entre estados. Solo se mira si el signo y el tamaño se parecen: **no decide nada**. «Estado y trimestre» quita todo lo común al país. Intervalos agrupados por estado.

### current

| término | nacional | por estado | estado y trimestre |
|---|---|---|---|
| paro, nivel | 0.003 [-0.134; 0.120] | 0.030 [0.005; 0.056] | 0.051 [-0.010; 0.112] |
| paro, cambio | 0.136 [-0.067; 0.403] | 0.117 [0.093; 0.141] | 0.058 [0.025; 0.091] |
| precio | -3.072 [-8.553; 2.406] | -3.272 [-3.869; -2.676] | -4.109 [-4.705; -3.512] |

### delinquent

| término | nacional | por estado | estado y trimestre |
|---|---|---|---|
| paro, nivel | 0.054 [0.016; 0.092] | 0.044 [0.030; 0.059] | 0.022 [-0.013; 0.058] |
| paro, cambio | 0.149 [0.048; 0.233] | 0.121 [0.096; 0.147] | 0.036 [0.004; 0.068] |
| precio | -1.934 [-3.055; 0.045] | -2.488 [-2.992; -1.984] | -2.823 [-3.509; -2.137] |

## 8. Precios: FHFA frente a la Fed

Correlación del crecimiento del precio (`hpi_growth`) calculado con el índice de FHFA, con el que se estima, y con el Z.1 de la historia de la Fed, en el que vienen los escenarios, en los trimestres de la estimación: **0.84**.

## 9. Figuras

![Índice observado y ajustado, con la COVID sombreada](index_fit.png)

![Efecto de la antigüedad](age_effects.png)

![Índice por escenario](scenario_index.png)

La última la genera `satellite.scenarios`, que se ejecuta después.

## 10. Limitaciones

- **Una sola crisis.** La respuesta a la macro sale casi entera de 2007-2011, y un escenario peor extrapola.
- **Trimestres muy correlacionados:** los intervalos pueden quedarse cortos.
- **No queda periodo sin mirar:** la serie O/E se conocía al diseñar el satélite.
- **La restricción edad-periodo-cosecha es un supuesto** que los datos no pueden contrastar.
- **El nivel del paro es persistente:** riesgo de regresión espuria.
- **La etapa 2 ignora el error de la etapa 1.**
- **Dos índices de precios:** se estima con FHFA, más suave que un índice de compraventas, y los escenarios vienen en Z.1.
- **Series revisadas:** se usa la última publicación, no la que había en cada momento.
- **Paro de 2025T4** con solo dos meses, justo en el punto de partida.
- **Quien salió de una ayuda sigue en el índice,** sobre todo en mora en 2021-2022; las moras por desastre tampoco se separan.
- **El overlay sale de un solo episodio,** y el de las hipotecas al corriente, de muy pocos impagos.
- **Selección por prepago** sin separar del efecto cosecha.
- **La scorecard está rechazada** y no ve a los préstamos recién curados.
- **Juicio experto:** los 2/3 de la prueba de tamaño, la vida media del anclaje y los cortes de las cosechas.

## 11. Qué hereda la Fase 4, y el examen pendiente

- El índice por escenario (`scenario_index.csv`, filas con `used = true`), los efectos de edad y cosecha (`age_cohort_effects_main.csv`), el overlay (`overlay.csv`), la traducción de precios (§7.1), la regla de los préstamos sin HPI (§7.5) y el veredicto de la sección 1.
- **Examen prerregistrado** (decisión 84): con los snapshots desde 2026-06, cuando tengan 12 meses de rendimiento, el error del satélite tiene que ser menor que el de predecir la media del índice.
