# Especificación de la Fase 3: modelo satélite macro

Este documento dice **qué** debe hacer la Fase 3 y cómo se comprueba. El **porqué** de cada decisión está en
[decisions/0003-modelo-satelite.md](decisions/0003-modelo-satelite.md) (decisiones 74 a 93), donde está también el
vocabulario. El modelo de PD es el de [SPEC_fase2.md](SPEC_fase2.md) y el target, el de [SPEC.md](SPEC.md); aquí no se
redefinen.

Todo lo de este documento se fija **antes** de calcular el índice del ciclo y de estimar ninguna regresión. Los puntos que
quedaban abiertos se cerraron antes de implementar: están en §12, y mandan sobre el resto si hay duda.

## 1. Objetivo y alcance

**Objetivo.** Explicar la parte del ciclo que la scorecard no recoge y proyectarla bajo escenarios macro, por segmento.

```
logit(PD estresada) = logit(PD scorecard, con el LTV del escenario)
                      + índice del ciclo del escenario + efecto de edad + efecto de cosecha
```

**Dentro de la Fase 3:**
1. Series macro y escenarios de la Fed (§2).
2. Celdas ampliadas (§2.1) e índice del ciclo (§3, etapa 1).
3. Regresión del índice sobre la macro, con su inferencia (§4, etapa 2).
4. Contraste por estado (§5).
5. Validación, criterios y repliegue (§6).
6. Índice proyectado por escenario, overlay y anclaje (§7).

**Fuera:**

| Tema | Dónde |
|---|---|
| PD y pérdidas de la cartera, LGD, EAD y Monte Carlo | Fase 4 |
| Puntuar la cartera a 2025-12 (no está en la tabla de modelización: aún no tiene target) | Fase 4 |
| Aplicar el ajuste de los préstamos sin HPI (§7.5) | Fase 4 |
| Scorecard v2 | Trabajo futuro, [prerregistrado](scorecard_v2_prerregistro.md) |
| Separar el efecto cosecha de la selección por prepago | Trabajo futuro |
| Satélite por estado como modelo principal | Descartado (decisión 80) |

**Lo que hereda.** La scorecard está **rechazada por A2 y A3** y congelada (decisión 73). El satélite corrige el nivel, no el
orden entre préstamos, y el informe lo dice.

## 2. Datos de entrada

| Entrada | Ruta | Origen |
|---|---|---|
| PD por fila | `data/processed/pd_scores/variant={v}/data.parquet` | Fase 2 (`pd.score`) |
| Tabla de variables | `data/processed/features/variant={v}/data.parquet` | Fase 2: `vintage`, `property_state`, edad, ayuda, HPI |
| Paro nacional | `data/external/fred/UNRATE.csv` | FRED, mensual, desestacionalizado |
| Paro por estado | `data/external/fred/{ST}UR.csv` | FRED (LAUS), mensual |
| HPI nacional | `data/external/fred/USSTHPI.csv` | FRED (FHFA *all-transactions*), trimestral, NSA |
| HPI por estado y zip3 | `data/external/hpi/` | Fase 2 (SPEC_fase2 §2.3) |
| Escenarios base y adverso | `data/external/fed/` | CSV finales de 2026 (enlaces en la 0003) |
| Historia de la Fed | `data/external/fed/` | `2026_Final_Historic_Domestic.csv`: PIB, tipo hipotecario, BBB, Tesoro a 10 años y precios Z.1 |

- Las series se usan en su **última revisión** y se guardan con su `.meta.json` (fecha de descarga), como en la Fase 2.
- La clave de FRED se lee como en la Fase 2 (`FRED_API_KEY`): nunca en código, logs ni ficheros.

### 2.1 Celdas ampliadas (cambio en `pd.score`)

| Fichero | Claves | Medidas |
|---|---|---|
| `data/processed/oe_cells/variant={v}/` | `snapshot_date`, `segment`, `age_year`, `vintage`, `pd_band`, `in_forbearance`, `no_hpi` | `rows`, `defaults`, `expected` |
| `data/processed/oe_cells_state/variant={v}/` | `property_state` y las anteriores | Las mismas |

- `age_year`: `(loan_age_months − 1) // 12`, con 10 para 10 o más (ya existe).
- `vintage`: el año de concesión. Los grupos de cosecha se forman en la etapa 1, desde configs/, para que las
  sensibilidades no obliguen a volver a puntuar.
- `pd_band`: `floor(logit(pd_scorecard) / 0,25)`.
- `in_forbearance` sigue siendo nulo antes de 2014.
- **La scorecard no cambia,** y las sumas por trimestre y segmento deben reproducir `oe_by_quarter_{v}.csv` (desde
  2002-03). Ninguna celda se publica.

### 2.2 Variables macro

`u_q` es la media de los meses disponibles de `UNRATE` en el trimestre `q` (en 2025T4 faltan los datos de octubre) y `H_q`,
`USSTHPI`. Para el snapshot del trimestre `t`, con la ventana de `t−1` a `t+3` (decisión 79):

| Variable | Definición | Unidad | Signo esperado |
|---|---|---|---|
| `unemp_level` | media de `u_{t−1}` … `u_{t+3}` (5 trimestres) | puntos | + |
| `unemp_change` | `u_{t+3} − u_{t−1}` | puntos | + |
| `hpi_growth` | `ln(H_{t+3} / H_{t−1})` | log | − (o nulo) |

Si falta algún trimestre de la ventana, la variable es nula: no se recorta la ventana.

**Alternativas** (solo sensibilidad, decisión 78), con la misma ventana y desde la historia de la Fed:

| Variable | Definición | Uso | Signo esperado |
|---|---|---|---|
| `gdp_growth` | media del crecimiento trimestral anualizado del PIB real | Sustituye a las dos del paro | − |
| `mortgage_rate_change` | `m_{t+3} − m_{t−1}` | Se añade al principal | + |
| `bbb_spread` | media de (BBB − Tesoro a 10 años) | Se añade al principal | + |

## 3. Etapa 1: índice del ciclo

Un modelo por segmento y variante, sobre las celdas (decisiones 74, 75 y 77):

```
defaults_c ~ Binomial(rows_c, p_c)
logit(p_c) = logit(expected_c / rows_c) + z_t + edad_a + cosecha_g
```

- El primer término es el ***offset***: fijo, sin coeficiente. Así el modelo explica lo que la PD no explica.
- `z_t`: un efecto libre por trimestre. **Es el índice del ciclo.**
- `edad_a`: 0, 1, …, 6, 7-9 y 10+.
- `cosecha_g`: un efecto por grupo de `vintage`: `≤2002`, `2003-04`, `2005-08`, `2009-12`, `2013-19` y `2020+`
  (decisión 77).
- Las celdas `c` son las de §2.1 agregadas a trimestre × edad × grupo de cosecha × `pd_band`.
- **Restricciones:** `Σ w_a·edad_a = 0` y `Σ w_g·cosecha_g = 0`, con `w` = defaults esperados de la muestra.
- **Celdas que entran:** desde `representative_from` (2002-03), sin las filas con `in_forbearance = true` (los nulos sí
  entran) y sin los trimestres excluidos.
- **Trimestres excluidos:** snapshots de 2019-06 a 2021-03 (decisión 83). Quedan **86 trimestres** de 94. Su índice se
  calcula después, con `edad` y `cosecha` fijos, para publicar la diferencia con lo predicho.
- La matriz de diseño debe tener **rango completo**; si no, código 1 y no se escribe nada.
- Los errores estándar de esta etapa son solo orientativos (las filas de un préstamo se repiten): no deciden nada.

## 4. Etapa 2: regresión sobre la macro

### 4.1 Modelo principal

Por segmento, mínimos cuadrados sin ponderar sobre los 86 trimestres (decisiones 76, 81 y 93):

```
z_t = β0 + β1·unemp_level_t + β2·unemp_change_t + β3·hpi_growth_t + ε_t
```

El principal **no se elige entre alternativas**: es este.

### 4.2 Inferencia (decisión 82)

- **Newey-West** con núcleo de Bartlett y `L = 8` (se informan 4 y 12), con la corrección de muestra pequeña `n/(n−k)`.
  La distancia entre dos observaciones se mide en **trimestres de calendario**: el hueco de la COVID cuenta.
- **Bootstrap por bloques** de 8 trimestres consecutivos, sobre pares `(z, X)`. Ningún bloque cruza el hueco. 2.000 réplicas,
  semilla 42, intervalo por percentiles 2,5 y 97,5.
- **El intervalo que decide** es el más ancho entre Newey-West `L = 8` y el bootstrap, coeficiente a coeficiente.

### 4.3 Sensibilidades

Se publican todas, con sus coeficientes y su índice en los escenarios. **Ninguna puede sustituir al principal.**

| Grupo | Variantes |
|---|---|
| Ventana | `t` a `t+4`; `t−2` a `t+2` (las tres variables) |
| Dinámica | Con `z_{t−1}`; en diferencias. Solo entre trimestres consecutivos |
| Paro | Solo cambio; solo nivel |
| Otras macro | `gdp_growth`; `mortgage_rate_change`; `bbb_spread` |
| Cosecha (etapa 1) | Sin cosecha; cosechas de dos en dos |
| Muestra | Sin el resto de 2021; desde 2013-03 (`sensitivity_from`) |
| Definición | `strict`, con la especificación final de `main` (decisión 87) |

## 5. Contraste por estado (decisión 80)

Un solo modelo binomial por segmento sobre `oe_cells_state`, con el *offset* `logit(PD)` más los efectos de edad y cosecha
de la etapa 1, **fijos**:

```
logit(p) = offset + efecto de estado [+ efecto de trimestre] + β·(paro y precios del estado)
```

- Dos versiones: con efecto de estado solo (comparable con la nacional) y añadiendo el de trimestre (solo variación entre
  estados).
- Errores estándar agrupados por estado. Sin los territorios sin HPI.
- Se publican **solo coeficientes**, junto a los nacionales. **No decide nada.**

## 6. Validación y aceptación

### 6.1 Criterios de coeficientes (decisiones 90 y 93), por segmento

| # | Se cumple si |
|---|---|
| C1 | `β1 > 0` y `β2 > 0`, y al menos uno de los dos tiene el límite inferior del intervalo que decide por encima de 0 |
| C2 | El intervalo que decide de `β3` **no** está entero por encima de 0 |

### 6.2 Pruebas de uso (decisión 91), por segmento

**U1. Bloques fuera.** Bloques: 2002-03 a 2006-12, 2007-03 a 2011-12, 2012-03 a 2019-03 y 2021-06 a 2025-06.
- Para cada uno se reestima la etapa 2 sin él y sin los **3 trimestres contiguos** de cada lado, y se predice el bloque.
- Error = media de `|z − ẑ|` en el bloque. Referencia: predecir la media de `z` del mismo entrenamiento.
- **Se cumple si** la media de los errores de los tres bloques sin crisis es menor que la de la referencia, **y**, dejando
  fuera 2007-11, la media de `ẑ` en 2008-09 es mayor que en 2005-06.

**U2. Tamaño de la crisis.** Con el modelo completo y sin anclaje, `subida = máx(2008T1..2009T4) − media(2005T1..2006T4)`.
- **Se cumple si** `subida(ẑ) ≥ 2/3 · subida(z)`.

**U3. Coherencia.** `ẑ` del severamente adverso `≥ ẑ` del base en **cada** trimestre de 2025T4 a 2028T2 (los que tienen la
ventana completa). Sin contar el canal del LTV.

### 6.3 Veredicto y repliegue (decisión 92)

1. **Se cumplen C1, C2 y U1-U3 en los dos segmentos:** aceptado.
2. **Falla C2 en alguno:** se reestiman **los dos** sin `hpi_growth` y se repiten C1 y U1-U3.
3. **Un segmento sigue sin cumplir** (tras el paso 2, o porque falla algo distinto de C2): ese segmento queda **rechazado** y
   usa el repliegue:
   - adverso: el índice **observado** de 2006T4 + h, para el snapshot 2025T4 + h (`h` = 0 a 10);
   - base: va de la media del índice observado de 2024-09 a 2025-06 a la media del índice en la muestra, con la vida media de
     §7.3;
   - repetición de 2007-2011: la misma senda que el adverso.

**No se prueba nada más.** Un rechazo se publica con el mismo detalle y el programa devuelve 0, como en la decisión 64.

> **Cambiado después de ver los resultados (P21, [§13](#13-cambios-posteriores-a-los-resultados)).** El adverso y la
> repetición del repliegue se anclan al nivel reciente. Lo de arriba es la regla prerregistrada, que se sigue publicando.

### 6.4 Examen futuro (prerregistrado, decisión 84)

- **Muestra:** snapshots desde 2026-06, con la primera versión del SFLLD que tenga rendimiento hasta 2027-09 o después (al
  menos dos snapshots limpios).
- **Congelar antes de abrir:** el satélite se commitea antes de cargar datos de rendimiento posteriores a 2026-06.
- **Se cumple si,** por segmento, la media de `|z − ẑ|` (con la macro realizada y sin anclaje) es menor que la de predecir la
  media de `z` de la muestra de estimación. `z` se calcula con la edad y la cosecha ya estimadas.
- **Límite:** con dos o tres trimestres la prueba es débil. Se publica igual.

### 6.5 Comprobación del doble conteo (SPEC_fase2 §12)

Con datos sintéticos donde el default depende **solo** del LTV indexado: el satélite sobre el índice debe dar un coeficiente
de `hpi_growth` ≈ 0, y la misma regresión sobre la tasa bruta, no.

## 7. Escenarios y proyección

### 7.1 Escenarios (decisión 88)

| Escenario | Paro | Precios |
|---|---|---|
| Base (Fed 2026) | CSV base | CSV base |
| Severamente adverso (Fed 2026) | CSV adverso | CSV adverso |
| Repetición 2007-2011 | `u(2025T4) + u(2006T4+h) − u(2006T4)` | `H(2025T4) · H(2006T4+h) / H(2006T4)` |
| Adverso con ayudas (sensibilidad) | Como el adverso | Como el adverso, más el overlay (§7.4) |

- Punto de partida: **2025T4**. Cartera a 2025-12. Horizonte de 3 años. `h` = 1 a 13 (2026T1 a 2029T1).
- Hasta 2025T4 se usa la historia observada (`UNRATE`, `USSTHPI`).
- **Precios de la Fed (Z.1):** `H_proy(q) = H(2025T4) · Z1_esc(q) / Z1(2025T4)`, con `Z1(2025T4)` de la historia de la Fed
  (323,4). El mismo cociente se aplica a los índices por zip3 y estado que recalculan `ltv_indexed`, con el desfase de un
  trimestre de la Fase 2 (decisión 36).

### 7.2 Edad y cosecha

En la proyección **la edad avanza** con el horizonte (cambia `edad_a`) y **la cosecha se mantiene** (atributo fijo del
préstamo).

### 7.3 Anclaje (decisión 89)

```
r0 = media de (z − ẑ) en los snapshots de 2024-09 a 2025-06
ẑ_anclado(2025T4 + h) = ẑ(2025T4 + h) + r0 · 0,5^(h/2)
```

Igual en todos los escenarios. A los 8 trimestres queda un 6 % de `r0`. Se publican además las versiones sin anclaje y con
anclaje constante.

### 7.4 Overlay de las ayudas (decisión 85), por segmento

- `δ(grupo)` es el desplazamiento que resuelve `Σ sigmoide(logit(PD_i) + δ) = defaults` del grupo, en el OOT moratoria.
- `overlay = δ(con ayuda) − δ(sin ayuda)`. Con las cifras de la Fase 2 se espera positivo en `current` (O/E de 1,77 frente a
  0,39) y negativo en `delinquent` (0,14 frente a 0,42).
- **En todos los escenarios,** se suma a las filas con ayuda activa en la cartera inicial.
- **Adverso con ayudas:** además, durante los 6 primeros trimestres, una proporción de las filas sin ayuda (la de la
  moratoria: 0,4 % en `current` y 71 % en `delinquent`, calculada de `overlay.csv`) lo recibe:
  `PD = (1 − s) · sigmoide(x) + s · sigmoide(x + overlay)`.

### 7.5 Préstamos sin HPI (decisión 86; se aplica en la Fase 4)

Se suma, además del índice, la media en las filas **con** HPI del mismo segmento de
`logit(PD con el LTV del escenario) − logit(PD con el LTV del punto de partida)`, en cada trimestre del horizonte.

## 8. Salidas

### 8.1 Comandos

| Comando | Qué hace |
|---|---|
| `uv run python -m mortgage_stress_test.satellite.external [--refresh]` | Descarga las series de FRED y los CSV de la Fed |
| `uv run python -m mortgage_stress_test.pd.score --variant {main,strict}` | Como en la Fase 2, con las celdas ampliadas (§2.1) |
| `uv run python -m mortgage_stress_test.satellite.index --variant {main,strict}` | Etapa 1 |
| `uv run python -m mortgage_stress_test.satellite.fit` | Etapa 2, inferencia, sensibilidades, contraste por estado, criterios e informe |
| `uv run python -m mortgage_stress_test.satellite.scenarios` | Índice por escenario y overlay |

Todos aceptan `--config` (por defecto `configs/phase3.yaml`). Código en `src/mortgage_stress_test/satellite/`. Códigos: 0
publica (también si el veredicto es de rechazo), 1 los datos no cumplen la spec, 2 falta una entrada. Con 1 y 2 no escribe
nada.

### 8.2 Ficheros (`reports/satellite/`)

| Fichero | Contenido |
|---|---|
| `index_by_quarter_{v}.csv` | `z` por trimestre y segmento, incluidos los excluidos, marcados |
| `age_cohort_effects_{v}.csv` | Efectos de edad y cosecha, con su error orientativo |
| `coefficients.csv` | Principal y sensibilidades: coeficiente, errores de Newey-West y bootstrap, intervalos y `L` |
| `criteria.csv` | Una fila por comprobación (C1, C2, U1-U3): segmento, valor, límite y si se cumple |
| `block_validation.csv` | Error del modelo y de la referencia por bloque |
| `state_contrast.csv` | Coeficientes del panel por estado |
| `overlay.csv` | Desplazamientos con y sin ayuda y overlay por segmento |
| `scenario_index.csv` | Índice por escenario, segmento, trimestre y versión de anclaje |
| `residuals.csv` | `z`, ajustado y residuo de cada trimestre y especificación, con los excluidos (§12, P17) |
| `anchor.csv` | `r0` (§7.3) de cada especificación en niveles y segmento |
| `verdict.csv` | Qué usa cada segmento (`main`, `no_price` o `fallback`), en qué paso y si queda aceptado |
| `satellite_report.md` | Informe: veredicto, limitaciones y lectura |
| `index_fit.png`, `age_effects.png`, `scenario_index.png` | Índice observado y ajustado (COVID sombreada), curva de edad y sendas |

### 8.3 Protección de los datos

- Las reglas de SPEC_fase2 §8.5: los recuentos pasan por `data/disclosure.py`, sin `loan_id` y sin figuras de préstamos.
- Las celdas, también las estatales, **no se publican**.
- Dos ejecuciones con la misma configuración y las mismas entradas producen ficheros idénticos.

## 9. Limitaciones conocidas

- **Una sola crisis.** La respuesta a la macro sale casi entera de 2007-2011, y cualquier escenario peor extrapola.
- **86 trimestres muy correlacionados:** los intervalos pueden quedarse cortos.
- **No queda periodo sin mirar:** la serie O/E se conocía al diseñar el satélite.
- **La restricción edad-periodo-cosecha es un supuesto,** y los datos no la pueden contrastar. Las sensibilidades solo
  muestran cuánto importa.
- **El nivel del paro es persistente:** riesgo de regresión espuria.
- **La etapa 2 ignora el error de la etapa 1.**
- **Dos índices de precios:** el satélite se estima con FHFA y los escenarios vienen en Z.1. La correlación entre los dos se
  informa. El *all-transactions* de FHFA es más suave que un índice de compraventas.
- **Series revisadas:** se usa la última publicación, no la que había en cada momento.
- **Paro de 2025T4** con solo dos meses, justo en el punto de partida.
- **Quien salió de una ayuda sigue en el índice,** sobre todo en `delinquent` en 2021-2022. Las moras por desastre tampoco
  se separan.
- **El overlay sale de un solo episodio,** y el de `current`, de 88 defaults.
- **Selección por prepago** sin separar del efecto cosecha.
- **La scorecard está rechazada** (A2 y A3) y no ve a los préstamos recién curados.
- **Juicio experto:** el 2/3 de U2, la vida media del anclaje y los cortes de las cosechas.

## 10. Parámetros en `configs/phase3.yaml`

El código no contiene estos valores: los lee y los valida al arrancar, como en las fases anteriores.

```yaml
inputs:
  phase2_config: configs/phase2.yaml

external:
  fred_series: {unemployment: UNRATE, hpi: USSTHPI, state_unemployment_suffix: UR}
  fed_scenarios:
    baseline: "https://www.federalreserve.gov/supervisionreg/files/2026_Final_Supervisory_Baseline_Domestic.csv"
    severely_adverse: "https://www.federalreserve.gov/supervisionreg/files/2026_Final_Supervisory_Severely_Adverse_Domestic.csv"
    historic: "https://www.federalreserve.gov/supervisionreg/files/2026_Final_Historic_Domestic.csv"

cells:
  pd_band_width_logit: 0.25
  cohort_group_upper_years: [2002, 2004, 2008, 2012, 2019]   # el último grupo es lo posterior

index:
  age_groups: [0, 1, 2, 3, 4, 5, 6, [7, 9], 10]
  excluded_snapshots: {from: "2019-06", to: "2021-03"}

satellite:
  window_quarters: {from: -1, to: 3}
  variables: [unemp_level, unemp_change, hpi_growth]
  alternatives: [gdp_growth, mortgage_rate_change, bbb_spread]
  newey_west_lags: {decision: 8, report: [4, 12]}
  bootstrap: {block_quarters: 8, replicates: 2000, seed: 42}

validation:
  blocks: [["2002-03", "2006-12"], ["2007-03", "2011-12"], ["2012-03", "2019-03"], ["2021-06", "2025-06"]]
  crisis_block: 1                        # posición en la lista, desde 0
  purge_quarters: 3
  crisis_rise: {base: ["2005-03", "2006-12"], peak: ["2008-03", "2009-12"], min_share: 0.6667}

scenarios:
  jump_off: "2025-12"
  last_quarter: "2029-03"
  replay_from: "2006-12"                 # trimestre que corresponde al punto de partida
  anchor: {observed: {from: "2024-09", to: "2025-06"}, half_life_quarters: 2}
  aid_scenario_quarters: 6
```

`representative_from` (2002-03) y `sensitivity_from` (2013-03) se leen de `configs/phase1.yaml`.

## 11. Criterios de aceptación y tests

Solo con datos sintéticos (`tests/fixtures/`). Los tests de más de 1 s se marcan `@pytest.mark.slow`.

### 11.1 Configuración (`test_sat_config.py`)

| ID | Caso | Esperado |
|---|---|---|
| Q01 | `configs/phase3.yaml` | Carga |
| Q02 | Clave desconocida | Error que la nombra |
| Q03 | Bloques solapados, o que no cubren los trimestres no excluidos | Error |
| Q04 | Grupos de cosecha o de edad no crecientes | Error |

### 11.2 Series y variables (`test_sat_macro.py`)

| ID | Caso | Esperado |
|---|---|---|
| Z01 | Trimestre con un mes sin dato | Media de los otros dos |
| Z02 | Caso a mano de `unemp_level`, `unemp_change` y `hpi_growth` | Valores exactos; el nivel es la media de 5 trimestres, de `t−1` a `t+3` |
| Z03 | Ventana incompleta | Nulo |
| Z04 | Ventanas de sensibilidad | El nivel usa la misma ventana que el cambio |
| Z05 | Descarga de FRED con error | La clave no aparece en el mensaje |

### 11.3 Celdas y etapa 1 (`test_sat_index.py`)

| ID | Caso | Esperado |
|---|---|---|
| N01 | Celdas ampliadas sumadas por trimestre y segmento | Las mismas filas, defaults y esperados que antes |
| N02 | Grupo de cosecha en los límites (2002, 2003, 2019, 2020) | Grupo correcto |
| N03 | `pd_band` en un límite | `floor`, caso a mano |
| N04 | Datos generados con índice, edad y cosecha conocidos | Se recuperan |
| N05 | Matriz de diseño sin rango completo | Código 1 |
| N06 | Filas con ayuda activa | No entran; las de ayuda nula, sí |
| N07 | Trimestres excluidos | No mueven edad ni cosecha, y tienen índice |
| N08 | Efectos de edad y cosecha | Media ponderada 0 |
| N09 | Celdas por tramo frente a ajuste fila a fila | Índice igual dentro de la tolerancia fijada en el test |
| N10 | Parejas de cosechas (§12) | Ninguna cruza un corte entre grupos principales |

### 11.4 Etapa 2 e inferencia (`test_sat_fit.py`)

| ID | Caso | Esperado |
|---|---|---|
| T01 | Regresión a mano | Coeficientes exactos |
| T02 | Newey-West sin huecos | Coincide con `statsmodels` |
| T03 | Newey-West con un hueco | La distancia es de calendario |
| T04 | Bootstrap por bloques | Ningún bloque cruza el hueco; dos ejecuciones, idénticas |
| T05 | Intervalo que decide | El más ancho |
| T06 | Dinámica y diferencias tras un hueco | La primera observación se descarta |
| T07 | Doble conteo (§6.5) | `hpi_growth` ≈ 0 sobre el índice y distinto de 0 sobre la tasa bruta |

### 11.5 Criterios (`test_sat_criteria.py`)

| ID | Caso | Esperado |
|---|---|---|
| U01 | C1 con un coeficiente del paro negativo, y con ninguno significativo | No cumple |
| U02 | C2 con el precio positivo no significativo, y significativo | Cumple y no cumple |
| U03 | Purga de bloques | Los 3 contiguos de cada lado, fuera del entrenamiento |
| U04 | U1, U2 y U3 en casos construidos | Cumple y no cumple |
| U05 | Falla C2 en un segmento | Los dos se reestiman sin precio |
| U06 | Un segmento sigue sin cumplir | Solo él usa el repliegue |
| U07 | Rechazo | Informe publicado y código 0 |

### 11.6 Escenarios (`test_sat_scenarios.py`)

| ID | Caso | Esperado |
|---|---|---|
| Y01 | Traducción de Z.1 a FHFA | El cociente a mano; en el punto de partida, 1 |
| Y02 | Repetición de 2007-2011 | `h` = 0 es el dato de 2025T4; `h` = 13, el cambio hasta 2010T1 |
| Y03 | Anclaje en `h` = 0, 2 y 8 | `r0`, `r0/2` y `r0/16` |
| Y04 | Overlay | Los desplazamientos reproducen los defaults de cada grupo |
| Y05 | Adverso con ayudas tras el trimestre 6 | Igual que el adverso |
| Y06 | Repliegue corregido (P21, **añadido después de los resultados**; `test_p21_the_corrected_fallback_starts_at_the_current_level`) | En `h` = 0 el adverso es igual al base; se separa de la senda prerregistrada en el salto con hoy por `0,5^(h/2)`; adverso y repetición, iguales; el base no cambia |

### 11.7 Informes (`test_sat_reports.py`)

| ID | Caso | Esperado |
|---|---|---|
| J01 | Salidas | Sin `loan_id`, sin celdas y con las marcas de `disclosure` |
| J02 | Dos ejecuciones | Ficheros idénticos |

### 11.8 La Fase 3 está terminada cuando

Revisada el 2026-12-30. Los cinco puntos se cumplen.

- [x] **1.** Los tests de §11 pasan y la suite completa sigue en verde. *939 tests, incluidos los lentos, y `ruff` sin
  errores. Cada caso de §11 (Q01 a J02) tiene su test.*
- [x] **2.** Las celdas ampliadas reproducen `oe_by_quarter_{v}.csv` con datos reales. *`pd.score` falla si no suman lo
  mismo. En la ejecución real terminó con 22.558.342 filas en `main` y 22.392.411 en `strict`, y los ficheros de
  `reports/pd_model/` quedaron sin cambios.*
- [x] **3.** Están publicados el índice, los coeficientes, **todas** las sensibilidades, los criterios y el veredicto, sea
  cual sea. *En `reports/satellite/`: el principal y 13 variantes en `coefficients.csv` y en `scenario_index.csv`, además de
  `strict` y el repliegue. `strict` tiene índice, efectos y senda, pero no coeficientes: la especificación final de `main`
  es el repliegue (P10), que no los tiene.*
- [x] **4.** El informe dice qué especificación usa la Fase 4 (principal, sin precio o repliegue, por segmento) y que la
  scorecard está rechazada. ***Repliegue** en los dos segmentos, sección 1; la cabecera recuerda el rechazo (A2 y A3).*
- [x] **5.** La 0003 recoge la lectura de los resultados, sin cambiar los criterios. *Sección «Lectura de los resultados».
  Desde el commit anterior a ejecutar la regresión (`11dc688`), en `src/` y `configs/` solo cambiaron el repliegue y su nota
  en el informe (P21, §13).*

Comprobado además el 2026-12-30: ni los ficheros actuales ni el historial contienen datos de préstamos, series
descargadas, `models/` ni la clave de FRED.

### 11.9 Qué hereda la Fase 4

`scenario_index.csv`, los efectos de edad y cosecha, el overlay, la regla de los préstamos sin HPI (§7.5), la traducción de
precios (§7.1) y el veredicto.

## 12. Precisiones fijadas antes de implementar (2026-12-28)

Se fijan antes de calcular el índice y de estimar. No cambian ninguna decisión ni ningún criterio; el motivo de cada una está
en la [0003](decisions/0003-modelo-satelite.md), "Precisiones antes de implementar".

| # | Apartado | Regla |
|---|---|---|
| P1 | §4.2 | El intervalo de Newey-West es `β ± t(0,975; n−k) · error`, con la t de Student |
| P2 | §4.2 | Bootstrap de bloques móviles (solapados) dentro de cada tramo sin hueco; los bloques sorteados se encadenan y se recortan a `n` |
| P3 | §4.3 | "Sin el resto de 2021" reestima **las dos etapas**: excluye además de 2021-06 a 2021-12, y su índice se calcula después, como el de la COVID |
| P4 | §4.3 | "Desde 2013-03" afecta **solo a la etapa 2**, con el índice principal |
| P5 | §4.3 | "Cosechas de dos en dos": parejas **dentro de cada grupo principal**, desde su primer año (en `≤2002`, 1999); si sobra un año, va solo: 1999-2000, 2001-02, 2003-04, 2005-06, 2007-08, 2009-10, 2011-12, 2013-14, 2015-16, 2017-18, 2019, 2020-21, 2022-23, 2024-25 |
| P6 | §4.3, §7.1 | Repetición 2007-2011 de las alternativas: tipo hipotecario y diferencial BBB, `x(2025T4) + x(2006T4+h) − x(2006T4)`; PIB, las tasas observadas en `2006T4+h` |
| P7 | §4.3, §7.3 | La dinámica y las diferencias se proyectan desde el último `z` observado (2025-06) y **no se anclan** |
| P8 | §4.3 | Las definiciones de las sensibilidades son constantes del código: §10 no tiene claves para ellas |
| P9 | §6.2 | La purga de 3 trimestres se cuenta en trimestres de calendario |
| P10 | §6.3, §7.3 | El repliegue no se ancla (cambiado después de los resultados: P21, §13). `strict` sigue la especificación que decida `main` (también el repliegue) |
| P11 | §7 | El índice de escenario solo existe con la ventana completa (principal: `h` = 0 a 10) |
| P12 | §7.4 | "Los 6 primeros trimestres" del adverso con ayudas son `h` = 1 a 6 |
| P13 | §8.1 | `pd.score --config` es `configs/phase3.yaml` por defecto; apunta a `phase2.yaml` con `inputs.phase2_config` |
| P14 | §2.2, §4.3 | La historia de la Fed acaba en 2025T4: en el snapshot 2025-06 las tres alternativas son nulas y sus sensibilidades usan 85 trimestres (añadida el 2026-12-29) |
| P15 | §3 | El índice de los trimestres excluidos se calcula sin las filas en ayuda activa, como el resto de la serie (añadida el 2026-12-29) |
| P16 | §4.3 | La regresión en diferencias va **sin constante** (añadida el 2026-12-29, con el índice ya calculado y antes de estimar ninguna regresión) |
| P17 | §8.2 | Además se publican `residuals.csv`, `anchor.csv` y `verdict.csv`, y `coefficients.csv` ordena por segmento y término para leer las especificaciones juntas (añadida como la P16; no cambia ningún cálculo) |
| P18 | §4.3, §7.3 | Las diferencias parten del valor **publicado** de las variables en 2025-06, no del de la senda (añadida como la P16) |
| P19 | §8.2 | `scenario_index.csv` marca con `used = true` las filas que aplica la Fase 4. El adverso con ayudas no tiene filas propias (su índice es el del adverso): `overlay.csv` lleva el overlay, la proporción y los trimestres (añadida el 2026-12-29, antes de estimar; solo formato) |
| P20 | §5, §8.2 | Contraste por estado: variante `main`, los mismos trimestres que la etapa 2 (sin la COVID) y sin las filas en ayuda; las tres variables del principal aunque el veredicto quite el precio; agrupado con `G/(G−1)` e intervalo `t(G−1)`. La correlación FHFA-Fed del informe se calcula en los trimestres que estiman el principal (añadida el 2026-12-29, antes de estimar) |

## 13. Cambios posteriores a los resultados

Todo lo anterior se fijó antes de estimar. Lo de esta sección se cambió **después de ver los resultados**; las salidas del
código prerregistrado quedaron antes en el repositorio (commit `9223b47`). El motivo, en la
[0003](decisions/0003-modelo-satelite.md), "Cambios posteriores a los resultados".

| # | Fecha | Apartado | Cambio |
|---|---|---|---|
| P21 | 2026-12-29 | §6.3, P10 | Adverso y repetición del repliegue: `z(2006T4+h) + (r − z(2006T4)) · 0,5^(h/2)`, con `r` la media del índice de 2024-09 a 2025-06. El base no cambia. `scenario_index.csv` publica también la prerregistrada (`anchor = none`, `used = false`) |

**No cambia** ningún criterio, coeficiente ni veredicto, ni el examen futuro (§6.4).
