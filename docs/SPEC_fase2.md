# Especificación de la Fase 2: modelo de PD a 12 meses

Este documento dice **qué** debe hacer la Fase 2 y cómo se comprueba. El **porqué** de cada decisión está en
[decisions/0002-modelo-pd.md](decisions/0002-modelo-pd.md) (decisiones 31 a 73, que continúan la numeración de la
[0001](decisions/0001-definicion-default-y-poblacion.md)). La tabla de entrada y el target son los de
[SPEC.md](SPEC.md) (Fase 1); aquí no se redefinen.

Cifras de tamaño: consultas agregadas sobre la tabla `main` de la Fase 1 (vintages 1999-2025, Release 48), hechas el
2026-12-21. Son recuentos, nunca filas de préstamos.

## 1. Objetivo y alcance

**Objetivo.** Estimar, para cada préstamo y snapshot, la probabilidad de default en los 12 meses siguientes
(`default_12m`), con:
- un **modelo campeón** interpretable: dos scorecards logísticas con WoE, una por segmento de mora (§5.1);
- un **modelo retador** de diagnóstico: un gradient boosting (LightGBM) por segmento, sin restricciones monótonas (§5.2);

y validarlos como lo haría un equipo de validación de riesgos: discriminación, calibración y estabilidad medidas por
separado, dentro y fuera de tiempo, con un veredicto de aceptación explícito (§7).

**Qué es la PD de esta fase.** Una PD *de media del ciclo* 2002-2018: ordena bien los préstamos y su nivel medio es
el del periodo de desarrollo, que mezcla años tranquilos y la crisis. **No es todavía una PD point-in-time de
IFRS 9**: la convierte en PiT el modelo satélite de la Fase 3, que mueve la PD con la macro y se estima sobre el
cociente observado/esperado, no sobre la tasa bruta (§12). Por eso se espera que la
calibración por año falle en 2007-2010 (infraestima) y en los años tranquilos (sobreestima): esa evidencia es una
salida de la fase, no un defecto (decisión 49).

**Dentro de la Fase 2:**
1. Datos externos: HPI de FHFA y tipo hipotecario PMMS (§2).
2. Variables derivadas: LTV indexado, SATO y estado con ejecución judicial (§2).
3. Muestreo y particiones temporales (§3).
4. Binning, selección de variables y dos scorecards (§4, §5.1).
5. Retador LightGBM (§5.2).
6. Calibración, escala maestra y overlay de la moratoria (§6).
7. Informe de validación con semáforo y veredicto (§7).
8. PD para toda la tabla (1999-2025), en `main` y `strict`, para la Fase 3 (§8).

**Fuera de la Fase 2:**

| Tema | Dónde se tratará |
|---|---|
| PD point-in-time y relación con la macro | Fase 3 (satélite), estimado sobre el O/E por trimestre y no sobre la tasa bruta (§12) |
| PD lifetime de IFRS 9, riesgos competitivos con `prepaid_12m` | Fase 3-4 |
| Escenarios, LGD, EAD y Monte Carlo | Fase 4 |
| Reestimación de la scorecard con 2002-2024 para medir la estabilidad de los coeficientes | Trabajo futuro (decisión 52) |
| Scorecard v2 de `current` (préstamos curados, primer año, relación entre los dos LTV) | Trabajo futuro, [prerregistrado](scorecard_v2_prerregistro.md) (decisión 73) |
| Reentrenar con la variante `strict` | No se hace: solo se puntúa (decisión 51) |
| Incentivo de refinanciación (tipo actual − mercado) | Descartado: es macro (decisión 42) |

## 2. Datos de entrada y variables derivadas

### 2.1 Entradas

| Entrada | Ruta | Origen |
|---|---|---|
| Tabla de modelización | `data/processed/modeling_table/variant={main,strict}/data.parquet` | Fase 1 (SPEC §3) |
| HPI por zip3 | `data/external/hpi/hpi_at_zip3.xlsx` | FHFA, *All-Transactions, Three-Digit ZIP Codes (Developmental Index; NSA)*, trimestral: `hpi_at_3zip.xlsx` |
| HPI por estado | `data/external/hpi/hpi_at_state.csv` | FHFA, *All-Transactions, States (NSA)*, trimestral: `hpi_at_state.csv` |
| PMMS 30 años | `data/external/fred/MORTGAGE30US.csv` | FRED, serie semanal `MORTGAGE30US` (Freddie Mac PMMS) |
| PMMS 15 años | `data/external/fred/MORTGAGE15US.csv` | FRED, serie semanal `MORTGAGE15US` (desde 1991) |
| Estados con ejecución judicial | `configs/phase2.yaml` (`judicial_states`, `judicial_states_source`) | Lista con fuente citada (§2.5) |

**Formato real de FHFA** (comprobado en fhfa.gov el 2026-12-21; URL en configs/):
- **zip3:** solo se publica en Excel. 4 filas de título y la cabecera `Three-Digit ZIP Code | Year | Quarter |
  Index (NSA) | Index Type`. **El zip3 viene como número** (`10`, no `010`): se rellena con ceros a 3 cifras. 882
  zip3, todos desde 1T-1995 (= 100 en cada zip3) hasta la última publicación, sin huecos; unas pocas celdas vacías.
  Cuando la muestra de un zip3 es pequeña, FHFA publica en su lugar el índice de su MSA o del resto del estado
  (`Index Type`: `Native 3-Digit ZIP index`, `MSA/MSAD Index`, `Balance of State`). El tipo no cambia nunca dentro de
  un zip3, así que el cociente de §2.2 no mezcla índices.
- **Estado:** CSV sin cabecera, `estado,año,trimestre,índice`, desde 1T-1975; 50 estados y DC.
- **Puerto Rico y territorios no tienen índice** en ninguno de los dos ficheros (los zip3 de PR, 006-009, no
  están): su `ltv_indexed` es nulo y va a la categoría `Missing` (§4.3).
- Los lectores buscan la cabecera por su texto y validan columnas, trimestres y valores: si FHFA cambia el formato,
  el error lo dice, y una descarga que no se puede leer no sustituye a la anterior.

- Solo se modelizan snapshots desde `representative_from` (2002-03, SPEC §2.1). Las filas anteriores se puntúan
  (§8), pero no entrenan ni validan.
- Todo `data/external/` queda bajo `/data/`, que ya está en `.gitignore`.
- `uv run python -m mortgage_stress_test.pd.external` descarga las cuatro series. Las URL están en configs/, no en el
  código. La descarga usa la biblioteca estándar (`urllib`); el Excel se lee con `openpyxl`.
- **Clave de FRED:** se lee de la variable de entorno `FRED_API_KEY` o, si no está, del fichero `.env` (`--env-file`).
  Si falta, error claro que nombra la variable, **antes** de descargar nada. **La clave nunca aparece en la terminal, en
  los logs ni en los ficheros escritos**, tampoco dentro de una URL en un mensaje de error: los errores de `urllib`
  se relanzan con un mensaje propio, sin la URL ni la excepción original.
- Las descargas son idempotentes: si el fichero existe, no se vuelve a descargar salvo con `--refresh`. Junto a cada
  fichero se guarda `<fichero>.meta.json` con la fecha de descarga y la URL sin parámetros, porque FHFA y FRED revisan
  sus series (§2.3). FRED se pide en JSON y se guarda como CSV `date,value` (el `.` de FRED, sin dato, queda vacío).

### 2.2 LTV indexado

**Idea.** El LTV original dice cuánto se debía frente al valor de la vivienda **al firmar**. Para predecir el default
importa cuánto se debe frente a lo que vale la vivienda **hoy**: un prestatario con patrimonio negativo
(LTV > 100 %) tiene un incentivo a dejar de pagar que el LTV original no ve. El ELTV de Freddie Mac solo existe desde
04/2017 y no cubre la crisis (SPEC §2.6), así que se construye con el HPI.

**Fórmula** para el préstamo `i` en el snapshot `t`:

```
valor_orig_i  = orig_upb_i / (orig_ltv_i / 100)
base_i        = trimestre de (first_payment_date_i − 2 meses)            -- trimestre de originación, SIN desfase
ref_i(t)      = max(trimestre anterior al que contiene t, base_i)        -- desfase de publicación
valor_t_i     = valor_orig_i × HPI(ref_i(t)) / HPI(base_i)
ltv_indexed   = 100 × current_upb_i,t / valor_t_i
```

**Precisiones:**
1. **Fecha de originación.** El SFLLD no la publica. Se aproxima con `first_payment_date − 2 meses`: el primer pago
   llega uno o dos meses después de la firma. Un error de un mes casi nunca cambia el trimestre de referencia.
2. **Desfase de publicación, solo en la referencia (decisión 36).** FHFA publica el índice de un trimestre unos 2
   meses después de que acabe. En `t` = 2008-03 se usa el 4T-2007, que ya estaba publicado; el 1T-2008 salió en mayo.
   Así se cumple la regla anti-fuga de SPEC §3: todo se calcula con datos disponibles en `t`.
3. **La base no lleva desfase.** El índice del trimestre de originación ya está publicado en cualquier snapshot
   posterior, y la tasación de origen ya incorpora los precios de ese trimestre. Desfasar también la base aplicaría a
   cada préstamo la variación del trimestre **anterior** a su concesión, que ya está en su tasación: en 2008, una
   caída de precios que no le afecta. **Si `ref` no es posterior a `base`** (un préstamo puntuado en su trimestre de
   originación o en el siguiente), aún no se conoce ninguna variación desde la concesión y el cociente vale 1; por eso
   el `max`. Ejemplo: concedido en 1T-2008, en `t` = 2008-06 el cociente es 1; en `t` = 2008-09 es
   HPI(2T-2008) / HPI(1T-2008).
4. **Geografía (decisión 21).** Se usa el índice del `zip3` del préstamo si existe **en los dos trimestres**
   (`ref` y `base`); si no, el del `property_state` en los dos. Nunca se mezclan niveles en el mismo cociente. Los zip3
   que FHFA sustituye por el índice de su MSA o del resto del estado (§2.1) cuentan como `zip3`.
5. **Nulos.** Si falta `orig_ltv`, `current_upb` o el índice en los dos niveles (PR y territorios, §2.1),
   `ltv_indexed` es nulo. El nulo es una categoría propia en el binning (§4.3).
6. **Numerador.** `current_upb` incluye la parte que no devenga intereses de los préstamos modificados: es deuda
   igualmente. En los primeros 6 meses el UPB está redondeado a 1.000 $ (SPEC §2.6); el efecto es despreciable.

Columnas nuevas: `ltv_indexed` (DOUBLE), `hpi_level` (`zip3`, `state` o `none`) y `hpi_ratio`
(`HPI(ref(t)) / HPI(base_i)`, útil para depurar y para la Fase 4).

**Contraste con el ELTV (decisión 37).** El ELTV no entra en el modelo. Desde el snapshot 2017-06 (el primero
trimestral desde que existe el ELTV, 04/2017) se compara con `ltv_indexed` por año, en las filas con los dos:
correlación de Spearman (con rangos medios en los empates), diferencia media y mediana (`ltv_indexed − eltv`) y % de
filas con |diferencia| > 10 puntos. Es una prueba de calidad de la construcción. Genera un **aviso** (no bloquea) si la
correlación de Spearman de algún año es < 0,8 o si la mediana de la diferencia supera ±10 puntos. Solo se evalúan y
publican los años con al menos 10 préstamos. Se hace con `main` (el LTV indexado es igual en las dos variantes) y se
escribe en `reports/pd_model/eltv_check.csv` y `eltv_check.png`.

### 2.3 Serie del HPI (decisión 38)

- **All-transactions** en los dos niveles. A nivel zip3 es la única serie trimestral que publica FHFA; usar la misma
  en el estado hace que el fallback sea coherente.
- Sin desestacionalizar: la estacionalidad de un índice trimestral es pequeña frente a las variaciones de varios
  años que mueven el LTV.
- **Limitación documentada:** FHFA revisa la serie histórica en cada publicación. Se usa la publicación descargada,
  no la que existía en cada `t`. Es una pequeña fuga por revisiones que no se corrige (reconstruir vintages no
  compensa) y se cita en el informe.
- La serie zip3 empieza en 1T-1995; las vintages 1999+ se originan desde 1998, así que su base siempre existe.

### 2.4 SATO (*spread at origination*) (decisión 42)

```
pmms_mes   = media de las observaciones semanales del PMMS dentro del mes de originación (first_payment_date − 2 meses)
sato       = orig_interest_rate − pmms_mes
```

- **Serie según el plazo:** `MORTGAGE15US` si `orig_loan_term <= 180`; `MORTGAGE30US` en el resto. Comparar un
  préstamo a 15 años con el tipo a 30 años inflaría artificialmente su SATO negativo.
- **Por qué funciona.** El tipo de interés absoluto depende sobre todo del nivel de tipos de cada año (6 % en 2006,
  3,5 % en 2012). El SATO quita ese nivel y deja lo que el prestamista añadió por el riesgo que vio y que puede no estar
  en FICO, LTV ni DTI.
- Es una característica fija del préstamo, no una variable macro: no se solapa con el satélite.
- Si falta el PMMS del mes (no debería: la serie empieza en 1971 y en 1991), `sato` es nulo.

### 2.5 Estado con ejecución judicial (decisión 42)

`judicial_state` (BOOLEAN): `property_state` está en `judicial_states` de configs/.

- En estos estados la ejecución pasa por un juez, el proceso es más largo y cambia cómo y cuándo se registran el
  REO y las bajas (E2 y E3 del target).
- Es un rasgo estructural y estable, no cíclico. Sustituye a 50 dummies de estado, que absorberían el ciclo regional
  que debe explicar el satélite por estado.
- **Lista** (22 estados, contrastada el 2026-12-21): CT, DE, FL, IA, IL, IN, KS, KY, LA, ME, ND, NE, NJ, NM, NY, OH,
  OK, PA, SC, SD, VT, WI. **Fuente:** Cordell, L. y Lambie-Hanson, L. (2015), *A Cost-Benefit Analysis of Judicial
  Foreclosure Delay and a Preliminary Look at New Mortgage Servicing Rules*, Federal Reserve Bank of Philadelphia,
  Working Paper 15-14, Figura 1 (p. 18; "28 estados y DC *statutory*, 22 judiciales", p. 4), que sigue la
  clasificación de Cordell et al. (2015) y Cutts y Merrill (2008). Es la **práctica dominante** de cada estado.
- Frente a la lista inicial de esta spec: entran **NE** y **SD**, sale **HI** (*statutory* en la fuente) y sale **PR**,
  que la fuente no clasifica (además, PR no tiene HPI, §2.1).
- La fuente vive en configs/ (`judicial_states_source`). Si se deja en `null`, `pd.features` avisa en la terminal y en
  el informe de que la lista no está contrastada.
- **Tres valores** (decisión 42): `true` si el estado está en `judicial_states`; `false` si está en
  `classified_states` (las 51 jurisdicciones que clasifica la fuente: 50 estados y DC) pero no es judicial; **`NULL`
  (desconocido)** si la fuente no lo clasifica (PR y territorios) o el estado es nulo. La fuente no dice que esos
  préstamos sean extrajudiciales, así que `false` sería una afirmación sin respaldo. El nulo es una categoría propia
  en el binning (§4.3). `judicial_states` debe estar dentro de `classified_states`.

### 2.6 Tabla de variables

`uv run python -m mortgage_stress_test.pd.features --variant main` (o `strict`) lee la tabla de la Fase 1 y los datos
externos y escribe `data/processed/features/variant={v}/data.parquet`: todas las columnas de la Fase 1 más
`ltv_indexed`, `hpi_level`, `hpi_ratio`, `sato`, `judicial_state`, `segment` (§5.1), `num_borrowers_group` (`1`,
`2+`) e `in_forbearance_model` (§4.3). `hash_bucket`, `period` y `split` (§3) **no** se guardan en esta tabla: se
calculan al leerla (decisión 54).

Se calcula para todas las filas, también las anteriores a `representative_from`. La tabla y sus informes se publican a
la vez o no se publica nada. Además escribe `reports/pd_model/features_summary_{v}.md`: avisos, filas por `hpi_level`,
nulos de `ltv_indexed` y `sato`, la lista judicial con su fuente y (con `main`) el contraste con el ELTV. Devuelve 0 si
publica (con o sin avisos) y 2 si falta una entrada.

## 3. Muestreo y particiones temporales

### 3.1 Muestreo por préstamo (decisión 31)

```
hash_bucket = int(sha256(loan_id en UTF-8).hexdigest()[:8], 16) mod 100
```

- Un préstamo cae siempre en el mismo bucket, en cualquier máquina y ejecución. **No se usa `hash()` de Python**
  (tiene semilla aleatoria por proceso) ni el `hash()` de DuckDB (no garantiza estabilidad entre versiones).
- Un préstamo entra con **todos** sus snapshots o con ninguno: así ningún préstamo está a la vez en entrenamiento y
  en test.
- El muestreo no depende del target, así que la tasa de default de la muestra es la de la población y la PD sale
  calibrada sin pesos.

| Rol | Buckets (`full`) | Buckets (`dev`) | Uso |
|---|---|---|---|
| `train` | [0, 25) | [0, 5) | Binning, selección, ajuste de todos los modelos, CV temporal y submuestra de SHAP |
| `calibration` | [25, 30) | [25, 26) | Solo la calibración isotónica del LightGBM (§6.3) |
| `test` | [30, 50) | [30, 34) | Test in-time: no se usa para ninguna decisión |
| (resto) | [50, 100) | | Solo en el OOT y en la puntuación final |

`sampling.mode: full | dev` en configs/. `dev` sirve para iterar rápido; los resultados se publican con `full`. En
`pd.validate`, `dev` no abre el test in-time ni el OOT (decisión 65).

**Al vuelo (decisión 54).** `pd/sampling.py` añade al leer la tabla de variables, con SQL de DuckDB:
- `hash_bucket`, con el `sha256()` de DuckDB (M01 comprueba que coincide con `hashlib`);
- `period` (§3.2), según la fecha: `pre_development`, `development`, `gap`, `oot_moratorium`, `oot_normal` o
  `post_oot`;
- `split`: en el desarrollo, `train`, `calibration`, `test` o `unused` según el bucket y el modo; en el OOT,
  `oot_moratorium` u `oot_normal` con todos los buckets; en el resto, `unused`;
- `num_units_group` (`1`, `2`, `3-4`), derivada de `num_units`;
- `channel_group` (`retail` = R; `tpo` = B, C y T), derivada de `channel` (decisión 58).

Solo se derivan las columnas que se piden, porque cada una necesita su columna de origen.

Así `split` siempre corresponde al `sampling.mode` con el que se ejecuta, y cambiar de modo no obliga a rehacer
`pd.features`. Se guardarán en `pd_scores` (§8.2).

### 3.2 Periodos (decisión 32)

| Periodo | Snapshots | Uso |
|---|---|---|
| Desarrollo | 2002-03 → 2018-12 | Entrenamiento (buckets `train`) y test in-time (buckets `test`) |
| Separación | 2019-03 → 2019-09 | No se usa: sus ventanas solapan con las etiquetas del desarrollo y del OOT |
| OOT moratoria | 2019-12 → 2021-03 | Fuera de tiempo, con la moratoria de la COVID en la ventana |
| OOT normal | 2021-06 → 2025-06 | Fuera de tiempo, periodo poscovid |

- **Regla de separación:** el primer snapshot OOT es al menos 12 meses posterior al último de desarrollo
  (2018-12 + 12 = 2019-12). Así, ninguna etiqueta de entrenamiento (que mira hasta 2019-12) ve meses del OOT.
- **El OOT se evalúa con todos los préstamos** (los 100 buckets): es fuera de tiempo, no fuera de muestra, y usar
  toda la población da las métricas más precisas. Puntuar es barato.

**Tamaños** (`main`, filas / préstamos / defaults):

| Periodo | Al corriente en `t` | En mora en `t` |
|---|---|---|
| Desarrollo, toda la población | 14,18 M / 937 k / 101,7 k | 193 k / 77 k / 62,5 k |
| Desarrollo, `train` (25 %, aprox.) | 3,54 M / 234 k / 25,4 k | 48 k / 19 k / 15,6 k |
| OOT moratoria | 1,69 M / 374 k / 3,1 k | 48 k / 22 k / 4,5 k |
| OOT normal | 4,71 M / 448 k / 14,3 k | 59 k / 28 k / 14,0 k |

Con 15 GB de RAM, la muestra `train` cabe holgadamente (del orden de 1-2 GB con las variables candidatas).

### 3.3 Validación cruzada temporal (decisión 33)

Ventana expansiva sobre los buckets `train` del desarrollo:

- **Fold del año `Y`:** test = snapshots de `Y` (marzo a diciembre); train = snapshots desde 2002-03 hasta
  `(Y − 1)`-03, es decir, al menos 12 meses antes del primer snapshot de test.
- **Folds del informe:** `Y` = 2005 … 2018 (14 folds). El primero entrena con 9 snapshots (2002-03 a 2004-03).
- **Folds de selección** (§4.5): 2006, 2009, 2012, 2015 y 2018. Cinco folds en lugar de 14 por coste en el portátil;
  cubren antes, durante y después de la crisis.
- **El binning se reajusta dentro de cada fold** con los datos de su train. Usar los tramos del desarrollo completo
  filtraría información del futuro al fold.
- Agrupación por préstamo: los errores estándar del modelo final se agrupan por `loan_id` (SPEC §4.7); las métricas
  por fold se calculan por filas, como se usarán.

## 4. Variables candidatas y criterios de selección

### 4.1 Regla general (decisión 39)

**Ninguna variable de calendario es predictor:** ni `snapshot_date`, ni `vintage`, ni `first_payment_date`, ni
dummies de año o de periodo. Absorberían el ciclo, que debe explicar el satélite con la macro, y no tienen valor en un
escenario futuro. Tampoco lo son los identificadores ni los resultados (`loan_id`, `default_12m`, `prepaid_12m`).
El código mantiene una lista de columnas prohibidas y falla si alguna llega al modelo.

### 4.2 Candidatas y forma a priori

Convención de esta spec: `WoE = ln(% no eventos del tramo / % eventos del tramo)`. **Un WoE alto es un tramo más
seguro.** `optbinning` 1.1.0 usa la misma convención. Aun así, los recuentos, el WoE y el IV se calculan en el código
con la asignación propia de tramos y se comparan con la tabla de `optbinning` tras cada ajuste (error si no
coinciden); el WoE que se publica y se aplica es siempre el de esta convención. B05 la fija con un caso a mano. La forma se expresa sobre la **tasa de default**, no sobre el
WoE, para que no dependa del signo.

La forma de cada numérica se fijó el 2026-12-21, antes de ver ningún binning con datos reales, con una justificación
económica de una línea (decisión 45). La variable que no la tenía se excluyó en lugar de elegir su forma mirando los
datos.

| Variable | Tipo | Forma de la tasa de default | Justificación / nota |
|---|---|---|---|
| `classic_fico` | numérica | decreciente | El FICO está construido para ordenar el riesgo de impago |
| `orig_ltv` | numérica | creciente | Menos entrada = menos colchón de patrimonio |
| `orig_cltv` | numérica | creciente | Igual que el LTV, con los préstamos secundarios |
| `ltv_indexed` | numérica | creciente | Patrimonio actual (doble disparador). Obligatoria (§4.4) |
| `orig_dti` | numérica | creciente | Más carga de cuota sobre la renta. Nulos especiales (§4.3) |
| `sato` | numérica | creciente | Prima de riesgo que cobra el prestamista sobre el tipo de mercado |
| `orig_loan_term` | numérica | creciente | Amortiza más despacio; el de 15 años lo eligen prestatarios más solventes |
| `mi_pct` | numérica | creciente | La cobertura del seguro crece con el LTV |
| `delinquency_months` | numérica | creciente | *Roll rates*: cada mes de mora acerca al default. En `current` vale 0 |
| `max_delinquency_12m` | numérica | creciente | Historial: una mora pasada más profunda anticipa más mora |
| `months_delinquent_12m` | numérica | creciente | Historial: más meses en mora en el último año |
| `upb_ratio` | numérica | creciente | A igual antigüedad, ratio bajo = amortizó de más; > 1 = mora capitalizada |
| `loan_age_months` | numérica | **pico** | Curva de seasoning. Única excepción a la monotonía |
| `num_units_group` | categórica | — | 1, 2, 3-4; derivada al leer (§3.1) |
| `occupancy_status`, `property_type`, `loan_purpose` | categóricas | — | Agrupación por eventos (§4.3, decisión 55) |
| `channel_group` | binaria | — | Retail (R) frente a terceros (B, C y T), derivada al leer. Sustituye a `channel`, cuya categoría T cambia de peso por cómo se informa el canal (decisión 58) |
| `num_borrowers_group` | binaria | — | 1 / 2+ (SPEC §2.6) |
| `first_time_homebuyer` | binaria | — | |
| `is_relief_refinance` | binaria | — | |
| `judicial_state` | binaria con nulo | — | Nulo = jurisdicción que la fuente no clasifica (§2.5) |
| `is_modified` | binaria | — | |
| `in_forbearance_model` | binaria | — | §4.3 |

La referencia del pico de `loan_age_months` es la curva SDA (*Standard Default Assumption*) de la PSA: sube hasta el
mes 30, plana hasta el 60, baja después. **Pendiente de contrastar** con el documento original.

En configs/ las numéricas van en `binning.trends`, las categóricas en `binning.categorical` y las binarias en
`binning.binary`. Ni las categóricas ni las binarias pasan por la optimización de `optbinning` (§4.3).

**Fuera de la lista:** `vantage_score` (vacío, decisión 20), `msa` (cobertura parcial, decisión 21), `is_harp`
(es `is_relief_refinance` con LTV > 80, redundante), `eltv` (solo contraste, decisión 37),
`is_disaster_delinquency` (muy pocos casos fuera de los huracanes de 2017; queda como trabajo futuro), las columnas
de §4.1 y cinco numéricas excluidas al fijar las formas (decisión 45):

| Variable | Motivo de la exclusión |
|---|---|
| `orig_interest_rate` | **Calendario encubierto:** sigue el nivel de tipos del año de concesión. En el OOT trataría las hipotecas de 2023-2025 (tipos ~7 %) como las de 2006, y su IV lleva dentro la crisis, así que podría ganar al SATO en F3. El riesgo de precio lo mide `sato`; el de cuota, `orig_dti` |
| `current_interest_rate` | **Calendario encubierto**, por lo mismo; las modificaciones las recoge `is_modified` |
| `orig_upb` | **Calendario encubierto:** el importe nominal crece con los precios de la vivienda y mezcla tamaño con año. Su justificación ("los préstamos pequeños impagan más") ya era débil |
| `months_observed_12m` | **Sin dirección propia:** ≈ `min(antigüedad, 12)`, el denominador de las variables de mora. En el primer año su dirección es ambigua (impagos tempranos) y su contenido ya está en `loan_age_months` |
| `remaining_months` | **Redundante:** `plazo − antigüedad + extensión`, combinación de `orig_loan_term`, `loan_age_months` e `is_modified` sin dirección única |

Las tres primeras están en la lista de columnas prohibidas del código (`FORBIDDEN_PREDICTORS`, como las de §4.1): la
configuración falla si aparecen como candidatas. También lo está `channel` (decisión 58): su categoría T solo existe
en las cosechas hasta 2008; se usa `channel_group`.

**Monotonía (decisión 45).** La forma de cada variable numérica es **obligatoria** y está fijada antes de mirar los
datos (`monotonic_trend` de `optbinning`: `ascending`, `descending`, `peak`). Las formas viven en configs/; la única
excepción a la monotonía es `loan_age_months` (`peak`), con su justificación. Añadir otra excepción exige cambiar
configs/, esta tabla y la decisión 45.

**El caso del LTV 91-95 %.** En el EDA, la tasa del tramo 91-95 (1,32 %) es menor que la del 81-90 (1,39 %). Dentro de
cada periodo la relación es monótona o plana:

| Snapshots | 81-90 | 91-95 | > 95 |
|---|---|---|---|
| 2002-2006 | 1,62 | 2,17 | 2,54 |
| 2007-2010 | 4,11 | 4,31 | 6,32 |
| 2011-2014 | 1,63 | 1,65 | 1,97 |
| 2015-2018 | 0,62 | 0,61 | 1,11 |
| 2019-2025 | 0,63 | 0,84 | 0,99 |

Es una **paradoja de Simpson**: los préstamos 91-95 pesan más en años tranquilos, y al juntar todos los años su tasa
media baja. La forma creciente obligatoria es correcta; si el binning necesita fusionar 91-95 con un vecino, lo hace.

### 4.3 Tratamiento de nulos y categorías especiales

| Variable | Caso | Tratamiento |
|---|---|---|
| `orig_dti` | `is_relief_refinance = true` (nulo estructural, decisión 16) | Se excluye del ajuste del binning del DTI; al transformar recibe **WoE = 0** (neutro). El efecto del programa lo lleva `is_relief_refinance` (decisión 40) |
| `orig_dti` | Nulo sin Relief Refinance | Categoría propia (`Missing` de `optbinning`), con su WoE |
| `in_forbearance` | Nulo (snapshots anteriores a 2014) | `in_forbearance_model = false`. Una categoría "no informado" sería una dummy de "antes de 2014" (decisión 41) |
| `ltv_indexed`, `sato`, `judicial_state`, `classic_fico`, resto | Nulo | Categoría propia `Missing` si tiene ≥ 50 eventos, ≥ 50 no eventos y ≥ 10 préstamos distintos (decisión 55). Si no, se fusiona con el tramo regular de WoE más cercano al suyo (calculado con +0,5 en los recuentos solo para elegirlo): WoE, IV y recuentos se recalculan juntos y la etiqueta añade `, incluye Missing` (decisión 63) |
| Categóricas | Cualquiera | Sin `optbinning`: un grupo por categoría. Mientras algún grupo no tenga ≥ 50 eventos, ≥ 50 no eventos y ≥ 10 préstamos distintos, el de menos eventos se fusiona con el grupo de WoE más cercano (WoE con +0,5 en los recuentos, solo para comparar). Si quedan más de `max_n_bins` grupos, se fusionan los dos de WoE más cercano. Una categoría rara con eventos suficientes conserva su tramo. Las fusiones se anotan en `binning_summary.md` (decisión 55) |
| Binarias | Cualquiera | Sin optimización: un tramo por valor si cada uno cumple los mínimos del Missing; si no, un único tramo (IV 0, cae en F1) |
| Todas | Valor no visto al ajustar (categoría nueva, o nulo sin `Missing`) | WoE 0 (neutro) |

El 5 % de las filas (`min_bin_size`) solo rige los cortes de las variables numéricas: lo que estabiliza un WoE son
los eventos, no la fracción de filas, y categorías raras como las viviendas de 2-4 unidades (casi siempre de
inversión) pueden ser muy informativas.

**Nunca se imputa con la media ni con la mediana.**

### 4.4 Filtros (decisión 43)

Se aplican por segmento, sobre los buckets `train` del desarrollo, en este orden:

| # | Filtro | Regla |
|---|---|---|
| F1 | Poder predictivo | IV ≥ 0,02 |
| F2 | Estabilidad | PSI de la distribución por tramos de cada año del desarrollo frente al desarrollo completo: máximo < 0,25. Sin las filas con WoE 0 por construcción (Relief Refinance en el DTI, decisión 57). No elimina las variables de `psi_exempt` (decisión 59) |
| F3 | Correlación | Si \|ρ de Spearman\| entre los WoE de dos variables > 0,7, se queda la de mayor IV |
| F4 | Colinealidad | En el modelo final, VIF < 5 para todas las variables. Antes del forward, el VIF de las supervivientes de F1-F3 solo se informa (decisión 56) |
| F5 | Signo | Todos los coeficientes sobre el WoE son negativos (un WoE alto es un tramo seguro, §4.2) |

- **IV alto no es fuga.** El umbral clásico "IV > 0,5 es sospechoso" no se aplica a las variables de mora: su IV > 1
  es legítimo.
- **Exención de F2 y F3 para `ltv_indexed`.** Es **obligatoria** en los dos segmentos (`forced_variables`), porque
  es el canal por el que el escenario de precios de la vivienda llega a la PD en la Fase 4. Su PSI es alto **por
  diseño**: se mueve con el ciclo de precios. Se informa su PSI y su IV; si su IV < 0,02 en un segmento, es un
  hallazgo del informe, no un motivo para quitarla.
- **Si F3 enfrenta `ltv_indexed` con otra variable, sale siempre la otra**, aunque tenga más IV. En particular, si
  `orig_ltv` y `ltv_indexed` son redundantes, sale `orig_ltv`, nunca la indexada: el LTV original es fijo y no
  responde a un escenario de precios, así que con él la PD de la Fase 4 no se movería al caer la vivienda. Esta
  excepción a "se queda la de mayor IV" solo existe para las variables de `forced_variables` (decisión 43).
- Como `ltv_indexed` lleva el efecto del precio de la vivienda dentro de la PD, el satélite de la Fase 3 no puede
  estimarse sobre la tasa de default bruta (§12).
- **Un PSI alto se trata según su causa, nunca según el IV** (decisiones 57-59, tras la primera ejecución en `dev`):
  - **El PSI mide algo que no es la variable:** se corrige la medida. El PSI del DTI excluye las filas de Relief
    Refinance, cuyo peso sigue al programa (0 antes de 2009, ~30 % en 2010), no al DTI (decisión 57).
  - **Cambio de definición o de cómo se informa:** se armoniza la variable. `channel` pasa a `channel_group`: la
    categoría T ("TPO Not Specified") se usa en las cosechas hasta 2008 y desaparece desde 2009, cuando se desglosan
    Broker y Correspondent, así que `channel` sin agrupar sería calendario encubierto (decisión 58).
  - **Cambio de composición de la cartera**, con la variable definida igual todos los años: exenta de F2
    (`selection.psi_exempt`, con el motivo). Son `loan_age_months` y `upb_ratio`: la cartera es joven en 2002-2004
    (antigüedad media de 17 meses frente a ~48 desde 2013). Su PSI se sigue publicando y el forward decide si entran
    (decisión 59).
  - **Cambio de la relación con el riesgo o de la población** sin explicación: F2 la elimina, como hasta ahora.
- **F3 es voraz:** primero las obligatorias y después por IV de mayor a menor; una variable se queda si
  |ρ| ≤ 0,7 con todas las ya aceptadas. ρ es el Spearman de los WoE (Pearson de los rangos medios). F2 usa un suelo
  de 0,0001 en las proporciones de cada tramo.
- **Los tipos de interés ya no son candidatas** (decisión 45): no hace falta que F2 los saque.

### 4.5 Selección final: forward por Gini en CV temporal (decisión 44)

1. Se parte de las variables obligatorias.
2. En cada paso se prueba cada candidata que pasó F1-F3: se ajusta el logit en el train de cada fold de selección
   (§3.3) y se mide el Gini en su test. Se añade la de **mayor Gini medio** entre los 5 folds.
3. Se descarta en ese paso una candidata si con ella, **en el ajuste con el desarrollo completo** y los tramos
   definitivos, algún coeficiente queda con el signo incorrecto (F5) o algún VIF ≥ 5 (F4). En los folds, el signo solo
   se informa (decisión 60). Una descartada se vuelve a probar en el paso siguiente.
4. **Parada:** la mejor candidata mejora el Gini medio en menos de 0,5 puntos, el modelo llega a 15 variables (contando
   las obligatorias) o no quedan candidatas admisibles.

- Durante la selección el logit se ajusta con `scikit-learn` (`LogisticRegression` sin penalización): es mucho más
  rápido y da los mismos coeficientes. El modelo final se ajusta con `statsmodels` para tener errores estándar.
- **Tramo único en un fold:** la variable no entra en el logit de ese fold (coeficiente 0) y no cuenta como signo
  incorrecto (decisión 61).
- El Gini medio es la media simple de los folds; los empates los decide el nombre. En `scikit-learn` 1.10 "sin
  penalización" es `alpha=0.0` (el valor por defecto, 1.0, penaliza; decisión 44).
- **Limitación:** F1-F3 usan todo el desarrollo, así que la lista de candidatas ya ha visto los años de test de los
  folds. El Gini de la validación cruzada es algo optimista; los contrastes limpios son el test in-time y el OOT.
- **Por qué no p-valores:** con millones de filas todo es significativo; el stepwise por p-valor lo metería todo.
- Se guarda el recorrido completo en `reports/pd_model/variable_selection_{segment}.csv`: una fila por paso y candidata,
  con la decisión, el Gini medio y por fold, la mejora, los folds en que mejora, con signo incorrecto o constantes, y el
  VIF máximo. Las descartadas llevan también su Gini, para ver qué cuesta cada regla.

## 5. Modelos

### 5.1 Campeón: dos scorecards (decisiones 46 y 47)

**Segmentos**, según la mora en `t`:

| `segment` | Regla | Tasa de default (desarrollo) |
|---|---|---|
| `current` | `delinquency_months = 0` | 0,72 % |
| `delinquent` | `delinquency_months >= 1` | 32,3 % |

El segmento en mora es el 1,3 % de las filas y el 38 % de los defaults del desarrollo. En un solo logit aditivo, la
mora dominaría el score y no se captaría la interacción principal: el FICO discrimina mucho entre préstamos al
corriente y poco entre los que ya deben dos meses. Encaja con IFRS 9, donde 30 días de mora es un disparador de
Stage 2. En `main`, el segmento en mora incluye préstamos con 3+ meses de mora en forbearance (SPEC §4.3).

**Binning** con `optbinning` (`OptimalBinning`), por variable y segmento:

| Parámetro | Valor (configs/) |
|---|---|
| `monotonic_trend` | La forma de §4.2 |
| `max_n_prebins` | 20 |
| `max_n_bins` | 8 |
| `min_bin_size` | 0,05 (5 % de las filas), solo en las numéricas |
| `min_bin_n_event` | 50 eventos (y 50 no eventos); también en el Missing, las binarias y los grupos categóricos (decisión 55) |
| Mínimo de préstamos distintos por tramo | 10 (regla de celdas pequeñas, SPEC §5.3); con los mínimos anteriores se cumple siempre, y se comprueba |

`docs/optbinning_cortes.md` explica cómo elige `optbinning` los cortes.

**Regresión.** `statsmodels` `Logit` sobre los WoE de las variables seleccionadas, con intercepto y errores estándar
agrupados por `loan_id` (`cov_type="cluster"`): un préstamo aparece en hasta 4 snapshots con la misma etiqueta, y sin
agrupar los errores estándar serían demasiado pequeños. Se publican los dos, con z, p-valor e intervalo al 95 % del
agrupado y el VIF. Una variable con p > 0,05 es un hallazgo y se queda (decisión 62). Un coeficiente con el signo
incorrecto, un VIF ≥ 5 o un ajuste que no converge son un error (código 1).

[forward_y_scorecard.md](forward_y_scorecard.md) explica con ejemplos el forward, los errores agrupados y los puntos.

**Puntos** (solo presentación, decisión 49):

```
factor = PDO / ln 2                 PDO = 20
offset = 600 − factor × ln(50)      600 puntos a odds 50:1 (buenos:malos)
score  = offset − factor × (β0 + Σ βj × WoEj)
```

Los puntos de cada tramo se reparten así: `−factor × (βj × WoEj + β0 / k) + offset / k`, con `k` variables. Más
puntos = menos riesgo. No se redondean a enteros en los JSON (12 decimales), para que su suma sea el score.

### 5.2 Retador: LightGBM (decisiones 68, 69, 71 y 72)

**Para qué sirve.** Es un diagnóstico: dice si la scorecard está limitada por su forma o por la información (§7.6). No sustituye al
campeón.

**Variantes,** ajustadas por segmento con los buckets `train`:

| Variante | Segmentos | Variables |
|---|---|---|
| A | `current`, `delinquent` | Las de la scorecard de `models/`, más `is_relief_refinance` si alguna usa la regla neutra del DTI |
| B | `current`, `delinquent` | Las 24 candidatas de §4.2, sin aplicar F1-F3 |
| C | `current` | Las de B sin `challenger.history_variables` (`max_delinquency_12m`, `months_delinquent_12m`) |

- **Matriz de entrada:** variables en bruto, no WoE. Numéricas tal cual; las categóricas de `binning.categorical`, nativas y
  codificadas **desde 1**. Los nulos y las categorías no vistas en el train van como `NaN`: nunca se imputa. Una variable de
  `FORBIDDEN_PREDICTORS` es un error.
- **Binarias:** 0/1 con una correspondencia declarada (`BINARY_VALUES`), en el orden de los tramos de la scorecard:
  `num_borrowers_group` (`1`, `2+`), `first_time_homebuyer` (`N`, `Y`), `channel_group` (`retail`, `tpo`) y, en las booleanas,
  (`false`, `true`). Otro valor es un error, no un nulo.
- **Sin restricciones monótonas.** Sin muestreo de filas ni de columnas.
- **Rejilla por segmento** (configs/): `num_leaves` × `min_data_in_leaf`, con `learning_rate` fijo. Cada combinación se ajusta una vez
  por fold con el máximo de árboles, y se mide con los primeros 50, 100, 200, 400, 800 y 1.600. Gana el mayor **Gini medio en los folds
  de selección** (§3.3); los empates, para el modelo más simple. No hay early stopping.
- **Extremos:** todo hiperparámetro elegido en un borde de su rango, por arriba o por abajo, se anota como hallazgo. Se publica con
  cuánto Gini medio de CV gana al valor contiguo, con los otros dos fijos en lo elegido. La rejilla no se amplía.
- **Límite de capacidad:** son los bordes que limitan la complejidad: el máximo de árboles, el mayor `num_leaves` y el menor
  `min_data_in_leaf`. Basta uno para que la lectura de §7.6 lleve reserva.
- **Modelo final:** los hiperparámetros elegidos, ajustados con todo el `train`.
- **Nada del test in-time ni del OOT** entra en el ajuste, la rejilla o la calibración. El comando que entrena no lee esas filas.
- **SHAP** sobre una submuestra fija del `train`: importancia media |SHAP| con `pred_contrib` de LightGBM, y pares con mayor
  interacción media con la librería `shap`. Las interacciones de cada variable deben sumar su SHAP; si no, error (código 1).
- **Determinismo:** `seed`, `deterministic = true` y `num_threads` fijos en configs/.

## 6. Calibración, escala maestra y overlay

### 6.1 Calibración de la scorecard (decisión 49)

- **No se recalibra.** Con intercepto, la estimación por máxima verosimilitud hace que la PD media en el train sea
  igual a la tasa observada del train: la PD sale anclada a la media del desarrollo 2002-2018.
- El informe muestra la calibración **por año** (CV temporal y OOT) y **por grado** (test in-time y OOT normal).

### 6.2 Escala maestra

Doce grados con límites de PD **fijos** en configs/ (no se ajustan a los datos, para que la escala no cambie entre
ejecuciones): cada límite dobla el anterior desde 0,05 %.

| Grado | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PD hasta (%) | 0,05 | 0,1 | 0,2 | 0,4 | 0,8 | 1,6 | 3,2 | 6,4 | 12,8 | 25,6 | 51,2 | 100 |

Los intervalos son `(límite anterior, límite]`; el grado 1 empieza en 0. La PD 0,05 % coincide con el suelo de PD de
las hipotecas minoristas en Basilea III final (**por contrastar con el texto**).

### 6.3 Calibración del LightGBM

Una regresión isotónica por variante y segmento (`scikit-learn`, `IsotonicRegression`, `out_of_bounds="clip"`), ajustada sobre el
log-odds del modelo en los buckets `calibration` del desarrollo. **No se usa el test in-time** para calibrar: sus métricas
dejarían de ser fuera de muestra (decisión 34).

- **Gini y KS, con el score sin calibrar** (la isotónica crea empates); **O/E, Brier, grados y PSI, con la PD calibrada**
  (decisión 72).
- **Los folds de la CV van sin calibrar.** Tampoco llevan PSI, como los de la scorecard (§7.1).

### 6.4 Overlay de la moratoria (decisión 41)

El modelo no contiene ninguna variable de forbearance: `in_forbearance_model` cae por F1 en los dos segmentos, porque el
desarrollo acaba en 2018 y el forbearance masivo es de 2020 (§9). La scorecard trata un préstamo en moratoria por su
mora como a cualquier otro: en el segmento en mora la tasa media del desarrollo es del 32 %, mientras que solo un 7 % de
los préstamos en la moratoria de la COVID acabó en default (40.932 filas y 2.893 defaults en el OOT). Se espera que
sobreestime la PD de los que están en mora. El efecto de la moratoria lo recoge este overlay, no el modelo.
**Resultado:** así es en mora (O/E 0,14), pero al corriente ocurre lo contrario (1,77): el overlay solo tiene sentido por
segmento (decisión 0002, "Lectura de la validación en modo completo").

- **Cálculo:** `overlay = Σ defaults observados / Σ PD` de las filas con `in_forbearance = true` en el OOT
  moratoria, por segmento. Se informa también el O/E de las filas sin forbearance del mismo periodo, para separar el
  efecto de la moratoria del error general del periodo.
- **Uso:** se documenta como un ajuste post-modelo (overlay), con su cálculo y su justificación, como hicieron los
  bancos en 2020-2021. **No se aplica a la PD guardada:** la Fase 3 decide cómo usarlo.

## 7. Métricas, umbrales y validación

[validacion_pd.md](validacion_pd.md) explica con ejemplos las medidas, las muestras, el bootstrap y el veredicto.

### 7.1 Métricas

| Dimensión | Métrica | Cálculo |
|---|---|---|
| Discriminación | Gini | `2 × AUC − 1` |
| Discriminación | KS | Máxima distancia entre las distribuciones acumuladas del score de defaults y no defaults |
| Calibración | O/E | Defaults observados / suma de PD |
| Calibración | Test de Jeffreys | p-valor unilateral por grado (informativo, §7.2) |
| Calibración | Brier | Media de `(PD − default)²` (informativo) |
| Estabilidad | PSI | `Σ (a − e) × ln(a / e)` sobre la distribución por grado; `e` = train del desarrollo |
| Estabilidad | CSI | PSI de la distribución por tramos de cada variable seleccionada (informativo) |

Se calculan por segmento y para la cartera completa (las dos scorecards juntas), en: train, cada fold de CV, test
in-time, OOT moratoria, OOT normal y cada año natural del OOT. En cada fold se rehacen los tramos y los coeficientes con
las variables ya elegidas. Jeffreys es `P(tasa real ≤ PD media del grado)` con la distribución Beta(D + ½, N − D + ½):
un valor bajo indica que la PD se queda corta. Los folds de la CV no llevan PSI: sus grados salen de un modelo reajustado y no
son comparables con los del train final.

**Error estándar del Gini (decisión 66).** Bootstrap por préstamos: `validation.bootstrap.replicates` réplicas (1.000), cada
una con préstamos extraídos con reemplazo y todas sus filas. Se publican el error estándar y el intervalo al 95 %
(percentiles 2,5 y 97,5) del Gini y de su caída frente al train. La extracción es común a todas las muestras. Informa; no
interviene en el semáforo ni en el veredicto.

**O/E por año de antigüedad (decisión 66).** Año = `(loan_age_months − 1) // 12`, con los años 10 y siguientes juntos, en el
train, el test in-time y el OOT normal. Informativo.

### 7.2 Semáforo

| Dimensión | Verde | Ámbar | Rojo |
|---|---|---|---|
| Caída de Gini frente al train del desarrollo | ≤ 5 pp | 5-10 pp | > 10 pp |
| \|O/E − 1\| | ≤ 20 % | 20-50 % | > 50 % |
| PSI | < 0,10 | 0,10-0,25 | > 0,25 |

- **Jeffreys solo informa.** Con millones de filas rechaza desviaciones sin importancia práctica; por eso el criterio
  es una banda sobre el O/E. Hosmer-Lemeshow no se usa: con muestras grandes rechaza siempre.
- **O/E por grado:** solo se semaforiza en los grados con al menos 30 defaults observados o esperados; en el resto
  se informa sin color.

### 7.3 Veredicto de aceptación (decisión 50)

**El modelo se rechaza** si ocurre cualquiera de estas condiciones:

| # | Condición |
|---|---|
| A1 | Rojo en cualquier dimensión del semáforo en el **test in-time**, por segmento o en total (O/E por grado incluido) |
| A2 | Rojo de Gini o de PSI en el **OOT normal** (2021-06 → 2025-06), por segmento o en total |
| A3 | Gini < 60 % en el segmento `current`, en el test in-time o en el OOT normal. La CV no cuenta (decisión 64) |

Junto a A3, el informe da el Gini con su intervalo al 95 %. Decide el valor puntual. Si A3 no se cumple, el informe incluye
la limitación y el plan de análisis de la decisión 64: comparar con el LightGBM para saber si el límite es la información
disponible o la forma del modelo. El umbral no se baja.

**No bloquean, y se documentan como evidencia:**
- Los rojos de **calibración** en los folds de 2007-2010 (y en cualquier año del CV): son la prueba de que una PD de
  media del ciclo no sigue al ciclo, y la motivación del satélite.
- Cualquier rojo en el **OOT moratoria**: la moratoria cambió el comportamiento; se cuantifica con el overlay (§6.4).
- Los rojos de calibración en el OOT normal: la Fase 3 corrige el nivel con el satélite sobre el O/E (§12).

**Retador.** Si LGBM-A o LGBM-B superan a la scorecard en más de 5 pp de Gini (test in-time u OOT normal, por segmento o total), el
informe lo marca como **hallazgo**. Cómo se interpreta está en §7.6. No cambia el veredicto ni el campeón.

`uv run python -m mortgage_stress_test.pd.validate [--mode {dev,full}]` devuelve **0 siempre que publica el informe**, con
el modelo aceptado o rechazado: un rechazo es un resultado, no un error de ejecución (decisión 64). Devuelve 1 si el
binning, el logit o el retador de un fold no se pueden ajustar y 2 si falta una entrada (también el retador) o algún modelo no es
el definitivo; en los dos casos no escribe nada. El modo `dev` solo usa el train y la CV, y su informe dice "sin veredicto" (decisión 65).

### 7.4 Variante `strict` (decisión 51)

No se reentrena. Los modelos de `main` puntúan la tabla de `strict` (con sus propias variables, §2.6), y el informe
compara en el OOT, por trimestre: tasa observada en `main`, tasa observada en `strict` y PD media. Muestra cómo una
definición que cuenta la mora con ayuda dispara la tasa observada de 2019-2021 sin que la PD lo anticipe.

### 7.5 Modelo final (decisión 52)

La scorecard estimada con el desarrollo 2002-2018 queda **congelada** y es la que usan las Fases 3 y 4. No se
reestima con el OOT. La reestimación con 2002-2024, para medir la estabilidad de los coeficientes, queda como
trabajo futuro.

**Sigue como campeona aunque está rechazada (A2 y A3)** (decisión 73). El veredicto la acompaña en las fases siguientes. El satélite corrige el
nivel de la PD, no el orden entre préstamos. La v2 está [prerregistrada](scorecard_v2_prerregistro.md), sin código.

### 7.6 Lectura del retador (decisión 70, fijada antes de entrenarlo)

**Comparación.** Las métricas de §7.1 se calculan para cada modelo en las mismas muestras. La diferencia de Gini lleva un bootstrap
**pareado** por préstamo: en cada réplica, la misma extracción para los dos modelos. Se publican A − S, B − S y B − A en todas las
muestras y, en `current`, C − S, C − A y B − C (S es la scorecard). El total de la cartera no incluye C.

**Dirime `current` en el OOT normal.** A − S y B − S se leen por separado, en este orden:
1. el intervalo al 95 % contiene el 0: **indistinguible**;
2. todo el intervalo por debajo de 0: **retador peor**;
3. valor puntual > `challenger_gap_pp` (5 pp): **supera el umbral**;
4. resto: **entre medias**.

| A − S | B − S | Conclusión |
|---|---|---|
| indistinguible | indistinguible | Límite en la **información** admisible |
| indistinguible | supera | Límite en el **proceso de tramos y selección**; B − C dice cuánto es historial de mora |
| supera | supera | Límite en la **forma**; B − A dice si además falla la selección |
| supera | indistinguible o peor | **Forma** según A; B no se interpreta |
| cualquier otra | | **Mixto** |

- **Reserva por capacidad:** si la variante eligió algún límite de capacidad (§5.2), "indistinguible" se publica con la reserva de que
  el retador pudo quedarse corto y de que el empate no basta para concluir. La conclusión combinada que se apoye en ese empate la
  hereda. Al lado va la ganancia de CV de cada límite, que ayuda a juzgar si importa; es informativa y no tiene umbral.
- Si gana un borde simple (pocos árboles, pocas hojas u hojas grandes), no hay reserva, solo el hallazgo.
- El informe dice también si el Gini de B llega al mínimo de A3. Ganar a la scorecard no es aprobar.
- El resto de muestras y segmentos es apoyo y no dirime.
- Las expectativas escritas antes de ejecutar están en la decisión 70. El informe pone al lado lo observado.

## 8. Salidas

### 8.1 Comandos

| Comando | Qué hace |
|---|---|
| `uv run python -m mortgage_stress_test.pd.external [--refresh]` | Descarga el HPI y el PMMS a `data/external/` |
| `uv run python -m mortgage_stress_test.pd.features --variant {main,strict}` | Tabla de variables (§2.6) y contraste con el ELTV |
| `uv run python -m mortgage_stress_test.pd.train [--mode {dev,full}]` | Binning, filtros, forward y scorecards (§4.2-§5.1) de los dos segmentos, con `main`. Códigos: 0 publica, 1 un binning o una scorecard no cumple la spec, 2 falta una entrada (y no escribe nada) |
| `uv run python -m mortgage_stress_test.pd.train_challenger [--mode {dev,full}]` | Rejilla, ajuste, isotónica y SHAP del retador (§5.2). Va aparte para no reajustar las scorecards, que lee y comprueba como `pd.validate`. Solo lee `train` y `calibration`, en los dos modos. Códigos: 0 publica, 1 un ajuste falla o SHAP no cuadra, 2 falta una entrada o la scorecard no es la definitiva |
| `uv run python -m mortgage_stress_test.pd.validate [--mode {dev,full}]` | Métricas de todos los modelos, comparación con el retador, semáforo, veredicto, figuras e informe. `dev`: solo train y CV, sin veredicto. Códigos en §7.3 |
| `uv run python -m mortgage_stress_test.pd.score --variant {main,strict}` | PD, puntos y grado de **toda** la tabla, desde 1999, con los modelos de `main`, y serie O/E del satélite. Solo con `sampling.mode: full` y los modelos publicados; no tiene `--mode`. Trabaja por año y segmento, y muestra el progreso. Códigos: 0 publica, 1 las filas no cumplen lo esperado (clave o target nulos, segmento desconocido, préstamo repetido en un trimestre), 2 falta una entrada o el modelo no es el definitivo. Con 1 y 2 no escribe nada. Desde la Fase 3, `--config` es `configs/phase3.yaml`, que apunta a `phase2.yaml` (SPEC_fase3 §12) |

`--mode` sustituye a `sampling.mode` solo en esa ejecución; sin la opción manda el YAML, que se queda en `full`.

Todos aceptan `--config` (por defecto `configs/phase2.yaml`). Código en el subpaquete `src/mortgage_stress_test/pd/`.

### 8.2 Ficheros

| Fichero | Contenido | ¿Se commitea? |
|---|---|---|
| `data/external/...` | Series descargadas | No (`/data/`) |
| `data/processed/features/variant={v}/data.parquet` | Tabla de variables | No |
| `data/processed/pd_scores/variant={v}/data.parquet` | `loan_id`, `snapshot_date`, `segment`, `hash_bucket`, `period`, `split`, `pd_scorecard`, `score_points`, `grade` y `pd_challenger` (LGBM-B calibrada, solo diagnóstico). Ordenado por año, segmento y préstamo. El target se cruza por clave con la tabla de variables | No |
| `data/processed/oe_cells/variant={v}/data.parquet` | Filas, defaults y suma de PD (`expected`) por `snapshot_date`, `segment`, `age_year` (0 a 10; el 10 son 10 o más), `in_forbearance` (nulo si no se informaba) y `no_hpi`. Desde 1999 y sin supresión. La Fase 3 añade las claves `vintage` y `pd_band` y la carpeta `oe_cells_state/` (SPEC_fase3 §2.1) | No |
| `models/challenger_{variante}_{segment}.txt` y `..._isotonic.json` | Cada LightGBM y su calibración (`models/dev/` con el modo `dev`) | No: sus hojas y escalones pueden describir pocos préstamos |
| `reports/pd_model/challenger_models.json` | Variables, hiperparámetros, versiones y SHA-256 de los ficheros de `models/`. `pd.validate` exige que coincidan | Sí (sin recuentos) |
| `reports/pd_model/challenger_grid.csv` | Gini medio y por fold de cada combinación de la rejilla, y la elegida. La ganancia frente al valor contiguo sale de aquí | Sí (sin recuentos) |
| `reports/pd_model/challenger_shap.csv`, `challenger_interactions.csv` | \|SHAP\| medio por variable y los 10 pares con mayor interacción media, por variante y segmento | Sí (medias de la submuestra) |
| `reports/pd_model/challenger_summary.md` | Para leer: variables, rejilla, SHAP y hallazgos | Sí |
| `reports/pd_model/model_comparison.csv` | Diferencias de Gini de §7.6 por muestra y segmento, con error estándar e intervalo pareados y la lectura donde dirime | Sí, con `disclosure` |
| `reports/pd_model/scorecard_{segment}.json` | Tramos, WoE, coeficientes, errores estándar, puntos por tramo y escala maestra. Oculta WoE y puntos en los tramos que oculte `binning_{segment}.csv` | Sí, con `disclosure` |
| `models/scorecard_{segment}.json` | La misma scorecard, siempre completa y con toda la precisión, para `pd.score` (`models/dev/` con el modo `dev`) | No (`/models/`, decisión 63) |
| `reports/pd_model/scorecard_summary.md` | Para leer: recorrido del forward, motivo de parada, coeficientes, puntos por tramo y hallazgos | Sí, con `disclosure` |
| `reports/pd_model/binning_{segment}.csv` | Por variable y tramo: tipo de tramo (regular, Missing, Relief Refinance), filas, préstamos, defaults, tasa, WoE, IV y nota (p. ej., tramo que incluye el Missing, decisión 63). Con un tramo pequeño se ocultan además su tasa, WoE e IV | Sí, con `disclosure` |
| `reports/pd_model/filters_{segment}.csv` | Por candidata: tipo, forma, obligatoria, IV, PSI máximo y su año, mayor \|ρ\| y con qué variable, VIF (informativo), F1-F3, estado (`forced`, `candidate`, `out_F1`, `out_F2`, `out_F3`) y hallazgo | Sí (sin recuentos) |
| `reports/pd_model/psi_by_year_{segment}.csv` | PSI de cada candidata por año del desarrollo | Sí (sin recuentos) |
| `reports/pd_model/correlation_{segment}.csv` | Spearman entre los WoE de las que pasan F1-F2 y las obligatorias | Sí (sin recuentos) |
| `reports/pd_model/binning_summary.md` | Modo, versión de `optbinning`, convención del WoE, embudo de filtros por segmento y hallazgos (obligatoria que no pasaría un filtro, Missing fusionado, estado del solver) | Sí, con `disclosure` |
| `reports/pd_model/dev/` | Las mismas salidas con `sampling.mode: dev` | No (`.gitignore`): se publica `full` |
| `reports/pd_model/variable_selection_{segment}.csv` | Recorrido del forward y descartes por F4-F5 | Sí |
| `reports/pd_model/metrics.csv` | Todas las métricas de §7.1 por modelo (`model`: `scorecard`, `lgbm_a`, `lgbm_b`, `lgbm_c`), segmento y muestra, con el error estándar y el intervalo del Gini y de su caída | Sí, con `disclosure` |
| `reports/pd_model/verdict.csv` | Una fila por comprobación de A1-A3: muestra, segmento, medida, grado, valor, límite y si se cumple (solo `full`). El valor se oculta si la tabla de grados oculta sus recuentos | Sí |
| `reports/pd_model/calibration_by_year.csv`, `calibration_by_grade.csv`, `calibration_by_age.csv` | PD media, tasa, O/E y color; por grado, además Jeffreys; por antigüedad, sin color | Sí, con `disclosure` |
| `reports/pd_model/csi.csv` | CSI de cada variable del modelo por muestra (solo `full`) | Sí (sin recuentos) |
| `reports/pd_model/overlay.csv`, `strict_vs_main.csv`, `eltv_check.csv` | §6.4, §7.4 y §2.2 | Sí, con `disclosure` |
| `reports/pd_model/features_summary_{v}.md` | Cobertura del HPI, nulos, avisos, fuente de la lista judicial y contraste con el ELTV (§2.6) | Sí, con `disclosure` |
| `reports/pd_model/oe_by_quarter_{v}.csv` | Por `snapshot_date` desde `representative_from` y por segmento: filas, defaults, suma de PD, PD media, tasa observada y O/E. Es la serie de partida del satélite (§12). Una celda pequeña (filas, defaults o no defaults) oculta los dos segmentos del trimestre y otro trimestre del mismo año: los totales por trimestre y por año ya son públicos | Sí, con `disclosure` |
| `reports/pd_model/validation_report.md` | Informe de validación | Sí |

### 8.3 Figuras (`reports/pd_model/`)

| Fichero | Contenido |
|---|---|
| `gini_by_year.png` | Gini de la scorecard en cada fold de CV y cada año del OOT, por segmento |
| `calibration_by_year.png` | PD media y tasa observada por año de snapshot (CV y OOT), con la crisis y la moratoria sombreadas |
| `calibration_by_grade.png` | PD del grado frente a tasa observada, en el test in-time y el OOT normal |
| `woe_{segment}.png` | WoE por tramo de cada variable seleccionada |
| `score_distribution.png` | Distribución por grado: train, test in-time, OOT moratoria y OOT normal (PSI) |
| `challenger_shap.png` | Importancia media \|SHAP\| de cada variante, por segmento |
| `challenger_gap.png` | Diferencia de Gini de cada variante frente a la scorecard, con su intervalo, por muestra y segmento |
| `eltv_check.png` | Media del ELTV por decil de `ltv_indexed` y año, desde 2017 |
| `strict_vs_main_oot.png` | Tasa observada en `main` y `strict` y PD media, por trimestre del OOT |

### 8.4 Informe de validación

`validation_report.md` sigue el orden de un informe de validación de modelos:
1. Resumen y **veredicto** (A1-A3), con la tabla del semáforo.
2. Datos, muestra y particiones (§3), con el embudo de filas por periodo.
3. Variables: filtros, recorrido del forward, tramos y WoE, contraste con el ELTV.
4. Modelo: coeficientes, errores estándar agrupados, VIF y puntos.
5. Discriminación, calibración y estabilidad por muestra y segmento.
6. Calibración por año: la evidencia para la Fase 3.
7. Retador: comparación, lectura de §7.6 y hallazgos.
8. Overlay de la moratoria y sensibilidad `strict`.
9. Limitaciones (§9) y trabajo futuro.

### 8.5 Protección de los datos

Las mismas reglas que la Fase 1 (SPEC §5.3 y §8.2):
- Toda celda con recuentos o tasas pasa por `data/disclosure.py` (`mask_row`): menos de 10 préstamos distintos se
  muestra como `<10`; una tasa hereda la marca de sus recuentos y en las figuras es un hueco.
- Ningún `loan_id` en `reports/`, en `models/` ni en la terminal.
- Ninguna figura dibuja préstamos individuales (nada de diagramas de dispersión por préstamo): solo agregados.
- Dos ejecuciones con la misma configuración y las mismas entradas producen ficheros idénticos.

## 9. Limitaciones conocidas

- **Revisiones del HPI:** se usa la publicación actual (§2.3).
- **Fecha de originación aproximada** con `first_payment_date − 2 meses` (§2.2).
- **El índice por zip3 es una media:** no capta el valor de una vivienda concreta. El contraste con el ELTV lo mide
  desde 2017.
- **Forbearance:** `in_forbearance_model` tiene un IV ≈ 0 porque el desarrollo acaba en 2018 y el forbearance masivo es
  de 2020 (OOT), así que no entra en el modelo. Su efecto lo recoge el overlay de la COVID, no el modelo (§6.4). No es que
  no importe: en mora, las 419 filas en forbearance del train tienen un 47,7 % de default frente al 32,4 % del resto,
  pero son un 0,9 % de las filas y el IV se queda en 0,004. En `current` no llegan a 50 eventos.
- **F1-F3 usan todo el desarrollo:** el Gini de la validación cruzada es algo optimista (§4.5).
- **El Gini del train mezcla 17 años y el de un año suelto, no:** parte de la caída frente al train en la CV y en los años
  del OOT viene de esa diferencia, no de una pérdida de capacidad.
- **El error estándar del Gini no incluye la selección del modelo** (decisión 66), y Jeffreys supone filas independientes
  cuando un default marca hasta cuatro. Los dos solo informan.
- **Ruido en `delinquent`:** los años de test de los folds tienen pocas filas, y 0,5 puntos de Gini pueden estar dentro
  del error muestral. La columna de folds en que mejora cada variable ayuda a juzgarlo.
- **Sin antigüedad:** ninguna scorecard incluye `loan_age_months`. El envejecimiento solo actúa a través de `ltv_indexed`, y
  el seasoning que quede va al O/E (§12; decisión 0002, "Lectura de los resultados en modo completo"). **Sesga el nivel
  por edad:** en `current`, el O/E del train es 0,57 en el año 0, 0,94 en el 1 y 1,14-1,54 desde el 2, y el test in-time lo
  repite; en `delinquent` es casi plano. La scorecard no se modifica; se trata en la Fase 3 (decisión 67).
- **Scorecards rechazadas (A2 y A3):** en el OOT normal, el Gini de `current` es del 52,4 % y el PSI de `delinquent`, 0,356.
  A1 cumple. Interpretación: decisión 0002, "Lectura de la validación en modo completo". Se usan así en las Fases 3 y 4 (decisión 73): el
  total de la pérdida será más fiable que su reparto entre préstamos.
- **La mora no significa lo mismo con ayuda:** en forbearance el contador sigue subiendo, así que `delinquency_months` lleva esas filas
  al grado 12 aunque la ayuda las proteja del default. Explica la mitad del PSI de `delinquent` en el OOT normal. Lo trata la Fase 3 con el
  overlay (decisión 73); con otra moratoria masiva volvería a pasar.
- **Historial de mora sin aprovechar en `current`:** `max_delinquency_12m` y `months_delinquent_12m` quedaron en un solo tramo, con IV
  0, probablemente por el 5 % de filas mínimo de las numéricas. No demuestra falta de señal. LGBM-C mide lo que aportan (decisión 71).
- **El retador no es un benchmark limpio de época:** el test in-time y el OOT ya se habían abierto para las scorecards. Ninguna elección
  del retador se basa en ellos (decisión 70). Un modelo libre puede deducir la época combinando variables permitidas (antigüedad,
  `upb_ratio`, Relief Refinance), así que su ventaja en el test in-time es optimista.
- **SHAP describe la predicción, no el Gini:** diluye las variables que afectan a pocas filas y reparte el mérito entre las
  correlacionadas (`orig_ltv`, `orig_cltv`, `ltv_indexed`).
- **Gini decreciente:** en `current` baja del 62,6 % (fold de 2006) al 44,5 % (2018). La causa es una interpretación, no un
  resultado comprobado (misma sección de la 0002).
- **Historial de git:** el repositorio es público, y los CSV de binning anteriores a la decisión 63 permiten despejar cinco celdas de menos de
  10 préstamos. Se mantiene el historial a sabiendas (§11.11).
- **Restar `main` y `strict`** puede dar diferencias de menos de 10 préstamos en algún trimestre. Ya ocurre con los totales del EDA, y la serie O/E las
  da también por segmento. La supresión actúa dentro de cada variante, no entre las dos. Son recuentos por trimestre, sin atributos.
- **PD de media del ciclo:** no es PiT hasta la Fase 3.
- **Cartera joven al principio** del desarrollo (17 meses de antigüedad media en 2002-03, SPEC §4.7).
- **`is_disaster_delinquency`** no se usa como variable.
- **Puerto Rico y territorios:** sin HPI ni clasificación judicial en la fuente, así que `ltv_indexed` y
  `judicial_state` son nulos (categoría `Missing`) (§2.1, §2.5). En `current`, el 88 % de las filas del `Missing` de
  `ltv_indexed` es de Puerto Rico y el 9,5 %, de Guam: el tramo significa "territorio sin índice", no "dato ausente".
  **Esos préstamos no responden a los escenarios de HPI** de las Fases 3 y 4; en `current`, su PD es constante. Su
  tratamiento se decide allí (§12).
- **Estados judiciales:** la clasificación es la práctica dominante en 2015 (§2.5); algunos estados admiten las dos
  vías y la ley puede haber cambiado después. Es una variable estructural, no un cálculo de plazos.
- **Referencias regulatorias** por contrastar con las fuentes originales (§6.2).

## 10. Parámetros en `configs/phase2.yaml`

El código no contiene estos valores: los lee y los valida al arrancar, con el mismo patrón que
`data/config.py` (claves desconocidas rechazadas; cada mensaje de error nombra la clave que falla).

```yaml
inputs:
  phase1_config: configs/phase1.yaml     # representative_from y rutas de la Fase 1
  variant_for_training: main             # único valor admitido

external:
  hpi_zip3_url: "https://www.fhfa.gov/hpi/download/quarterly_datasets/hpi_at_3zip.xlsx"
  hpi_state_url: "https://www.fhfa.gov/hpi/download/quarterly_datasets/hpi_at_state.csv"
  fred_base_url: "https://api.stlouisfed.org/fred/series/observations"   # sin parámetros: se rechaza un `?`
  fred_series: {term_30: MORTGAGE30US, term_15: MORTGAGE15US}
  fred_api_key_env: FRED_API_KEY         # nombre de la variable, nunca la clave
  short_term_max_months: 180
  timeout_seconds: 120

features:
  origination_lag_months: 2
  hpi_publication_lag_quarters: 1        # solo en la referencia, no en la base (decisión 36)
  judicial_states: [CT, DE, FL, IA, IL, IN, KS, KY, LA, ME, ND, NE, NJ, NM, NY, OH, OK, PA, SC, SD, VT, WI]
  classified_states: [AK, AL, ..., WY]   # las 51 jurisdicciones que clasifica la fuente; fuera de ellas, NULL
  judicial_states_source: "Cordell y Lambie-Hanson (2015), FRB Philadelphia WP 15-14, Figura 1"   # null = aviso
  eltv_check: {from: "2017-06", min_spearman: 0.8, max_median_diff: 10, large_diff: 10}

sampling:
  mode: full                             # full | dev
  n_buckets: 100
  full: {train: [0, 25], calibration: [25, 30], test: [30, 50]}
  dev:  {train: [0, 5],  calibration: [25, 26], test: [30, 34]}

periods:
  development: {from: "2002-03", to: "2018-12"}
  oot_moratorium: {from: "2019-12", to: "2021-03"}
  oot_normal: {from: "2021-06", to: "2025-06"}
  cv_report_years: {from: 2005, to: 2018}
  cv_selection_years: [2006, 2009, 2012, 2015, 2018]

binning:
  max_n_prebins: 20
  max_n_bins: 8
  min_bin_size: 0.05
  min_bin_n_event: 50
  trends:                                # forma de la tasa de default (§4.2): las 13 numéricas
    classic_fico: descending
    orig_ltv: ascending
    # ... (orig_cltv, ltv_indexed, orig_dti, sato, orig_loan_term, mi_pct, delinquency_months,
    #      max_delinquency_12m, months_delinquent_12m, upb_ratio: ascending)
    loan_age_months: peak                # única excepción a la monotonía
  categorical: [num_units_group, occupancy_status, property_type, loan_purpose]
  binary: [num_borrowers_group, first_time_homebuyer, is_relief_refinance, judicial_state, is_modified,
           in_forbearance_model, channel_group]

selection:
  min_iv: 0.02
  max_psi: 0.25
  max_abs_corr: 0.7
  max_vif: 5                             # informativo antes del forward; restricción en el forward (decisión 56)
  min_gini_gain_pp: 0.5                  # parada del forward, en puntos de Gini
  max_variables: 15                      # contando las obligatorias
  forced_variables: [ltv_indexed]
  psi_exempt:                            # exentas de F2, con el motivo (decisión 59); el PSI se publica
    loan_age_months: "composición: cartera inmadura en 2002-2004 ..."
    upb_ratio: "composición: ..."

challenger:                              # §5.2; la rejilla no se amplía tras ver el resultado (decisión 69)
  seed: 42
  num_threads: 6                         # núcleos físicos, no hilos
  learning_rate: 0.05
  trees: [50, 100, 200, 400, 800, 1600]  # se ajusta el máximo una vez y se evalúan los prefijos
  grid:
    current: {num_leaves: [7, 31], min_data_in_leaf: [1000, 5000]}
    delinquent: {num_leaves: [4, 15], min_data_in_leaf: [100, 500]}
  history_variables: [max_delinquency_12m, months_delinquent_12m]   # B menos estas = C (decisión 71)
  shap: {rows: 20000, interaction_rows: 2000, top_pairs: 10}        # submuestra fija del train

scorecard_points: {base_points: 600, base_odds: 50, pdo: 20}

master_scale_upper_pd: [0.0005, 0.001, 0.002, 0.004, 0.008, 0.016, 0.032, 0.064, 0.128, 0.256, 0.512, 1.0]

validation:
  gini_drop_pp: {green: 5, amber: 10}
  oe_abs_dev: {green: 0.20, amber: 0.50}
  psi: {green: 0.10, amber: 0.25}
  min_gini_current: 0.60
  min_defaults_per_grade: 30
  challenger_gap_pp: 5
  bootstrap: {replicates: 1000, seed: 42}   # préstamos remuestreados para el error estándar del Gini (decisión 66)
```

Reglas de validación: los periodos están ordenados y separados al menos 12 meses (desarrollo → OOT); el desarrollo
empieza en o después de `representative_from`; los rangos de buckets son disjuntos y caen en `[0, n_buckets)`; cada
variable numérica candidata tiene una forma en `trends`, y solo `loan_age_months` puede ser `peak`; ninguna variable
está en dos listas de `binning` y ninguna es una columna prohibida (§4.1, §4.2); cada fold de CV tiene train dentro
del desarrollo; los límites de la
escala maestra son crecientes y terminan en 1; las variables obligatorias están entre las candidatas;
`judicial_states` está contenida en `classified_states`; las listas del retador no están vacías ni tienen repetidos, hay una rejilla por
segmento y `history_variables` son candidatas.

## 11. Criterios de aceptación y tests

Un test por regla, **siempre con fixtures sintéticos** (CLAUDE.md). Los que tarden más de ~1 s llevan
`@pytest.mark.slow`. Ficheros previstos: `tests/test_pd_config.py`, `test_pd_external.py`, `test_pd_features.py`,
`test_pd_sampling.py`, `test_pd_binning.py`, `test_pd_selection.py`, `test_pd_models.py`, `test_pd_challenger.py`, `test_pd_validation.py` y
`test_pd_reports.py`. Ningún test descarga nada: las series externas son fixtures.

### 11.1 Configuración (`test_pd_config.py`)

| ID | Caso | Esperado |
|---|---|---|
| C01 | `configs/phase2.yaml` real | Carga sin error |
| C02 | OOT que empieza 9 meses después del fin del desarrollo | Error que nombra `periods` |
| C03 | Desarrollo desde 2001-12 (antes de `representative_from`) | Error |
| C04 | Buckets `train` y `test` solapados | Error que nombra `sampling` |
| C05 | `peak` en una variable que no es `loan_age_months` | Error que nombra `binning.trends` |
| C06 | Escala maestra no creciente o que no termina en 1 | Error |
| C07 | Clave desconocida | Error que nombra la clave |
| C08 | `variant_for_training: strict` | Error |
| C09 | `validation` con un verde mayor que el ámbar, menos de 100 réplicas o un Gini mínimo fuera de (0, 1] | Error que nombra la clave |

### 11.2 Datos externos (`test_pd_external.py`)

| ID | Caso | Esperado |
|---|---|---|
| X01 | Sin `FRED_API_KEY` | Error que nombra la variable; sin descargas |
| X02 | Clave `SECRETO123` y un error HTTP simulado | El mensaje y los logs no contienen `SECRETO123` |
| X03 | Fichero ya descargado, sin `--refresh` | No se descarga de nuevo |
| X04 | Ficheros FHFA sintéticos con zip3 `006` | Se conserva el texto `006` |

### 11.3 Variables derivadas (`test_pd_features.py`)

Préstamo base: `orig_upb` = 200.000, `orig_ltv` = 80 (valor 250.000), primer pago 2005-03 (originación 2005-01,
base = 1T-2005, sin desfase), zip3 publicado, `t` = 2008-03 (`ref` = 4T-2007).

| ID | Caso | Esperado |
|---|---|---|
| H01 | HPI(1T-2005) = 100, HPI(4T-2007) = 80, `current_upb` = 190.000 | `ltv_indexed` = 95,0; `hpi_ratio` = 0,8; `hpi_level` = `zip3` |
| H02 | Cambiar HPI(1T-2008) y posteriores | `ltv_indexed` no cambia (sin fuga) |
| H03 | Primer pago 2005-01 (originación 2004-11) | Base = 4T-2004 |
| H03b | HPI(4T-2004) distinto de HPI(1T-2005) | El cociente usa 1T-2005: la base no lleva desfase |
| H04 | zip3 sin índice en `ref(t)` | Se usa el estado en **los dos** trimestres; `hpi_level` = `state` |
| H05 | zip3 `000` (nulo) | `state` |
| H06 | Sin índice en ningún nivel (también PR) | `ltv_indexed` nulo; `hpi_level` = `none` |
| H07 | `orig_ltv` nulo | `ltv_indexed` nulo |
| H08 | Snapshot en el mismo trimestre de originación | `hpi_ratio` = 1 |
| H08b | Concedido en 1T-2008, `t` = 2008-06 | `hpi_ratio` = 1 (`ref` = 1T-2008 = base) |
| H08c | Concedido en 1T-2008, `t` = 2008-09 | `hpi_ratio` = HPI(2T-2008) / HPI(1T-2008) |
| H08d | `ref` anterior a la base, con índice solo en la base | `hpi_level` = `zip3`, `hpi_ratio` = 1 |
| H09 | Semanas PMMS 6,0 y 6,2 en el mes de originación; tipo 6,6; plazo 360 | `sato` = 0,5 |
| H10 | Plazo 180 | Usa la serie de 15 años |
| H11 | `property_state` = OH, TX, DC, PR, GU, VI y nulo | `judicial_state` verdadero, falso, falso, y nulo en los cuatro últimos |
| H11b | PR añadido a `judicial_states` y a `classified_states` | Verdadero |
| H12 | `in_forbearance` nulo, falso y verdadero | `in_forbearance_model` falso, falso y verdadero |
| H13 | `num_borrowers` 1, 2 y 3 | `1`, `2+`, `2+` |
| H14 | `delinquency_months` 0 y 1 | `segment` `current` y `delinquent` |
| H15 | ELTV sintético igual a `ltv_indexed` + 15 en 2018 | Aviso del contraste; el proceso continúa |
| H16 | Spearman con empates | Igual a la correlación de los rangos medios calculada a mano |
| H17 | Año del contraste con < 10 préstamos | `<10` en `eltv_check.csv`; sin aviso |
| H18 | `judicial_states_source: null` | Aviso con `AVISO` y `judicial_states` en la terminal y en `features_summary_{v}.md` |

### 11.4 Muestreo y particiones (`test_pd_sampling.py`)

| ID | Caso | Esperado |
|---|---|---|
| M01 | El mismo `loan_id` en dos ejecuciones | Mismo `hash_bucket`; valor fijado en el test para un id conocido |
| M02 | 100.000 ids sintéticos | Proporción de cada rol a ±1 pp de su tamaño |
| M03 | Préstamo con 20 snapshots | Todos en el mismo rol |
| M04 | Roles `train`, `calibration` y `test` | Disjuntos por `loan_id` |
| M05 | Snapshots 2019-03, 2019-06 y 2019-09 | Fuera del desarrollo y del OOT |
| M06 | Snapshot 2001-12 | Fuera del desarrollo |
| M07 | Fold 2008 | Train hasta 2007-03; test 2008-03 a 2008-12 |
| M08 | Préstamo del bucket 70 en el OOT | Se evalúa; en el desarrollo no aparece |
| M09 | Modo `dev` | Usa los rangos `dev` |

### 11.5 Binning (`test_pd_binning.py`)

Verifican los **resultados** de `optbinning` con datos sintéticos (decisión 47).

| ID | Caso | Esperado |
|---|---|---|
| B01 | Variable creciente con ruido que rompe la forma | Tasa por tramo no decreciente |
| B02 | Variable decreciente | Tasa no creciente |
| B03 | `loan_age_months` con forma de pico | Tasa sube y después baja, con un solo máximo |
| B04 | Cualquier binning | Cada tramo con ≥ 5 % de las filas, ≥ 50 eventos y ≥ 10 préstamos distintos |
| B05 | WoE recalculado a mano a partir de los recuentos | Coincide con el de `optbinning` (tolerancia 1e-9) |
| B06 | IV recalculado a mano | Coincide con el de `optbinning` |
| B07 | DTI de una Relief Refinance | WoE = 0 al transformar; esas filas no cambian los cortes del DTI |
| B08 | DTI nulo sin Relief Refinance | Categoría propia con WoE distinto de 0 |
| B09 | Categoría con < 50 eventos | Fusionada con el grupo de WoE más cercano; una categoría con < 5 % de las filas pero ≥ 50 eventos conserva su tramo |
| B10 | Binning de un fold | Usa solo el train de ese fold |

Además: signo de `optbinning` invertido (simulado) → se detecta y el WoE publicado no cambia; Missing con pocos
eventos → se fusiona con el tramo más cercano y su WoE sale de los recuentos conjuntos, de modo que el WoE publicado
no añade nada a los recuentos publicados (decisión 63); binaria rara con y sin 50 eventos → dos tramos o uno; categoría o nulo
no vistos → WoE 0; < 10 préstamos en un tramo → error.

### 11.6 Filtros y selección (`test_pd_selection.py`)

| ID | Caso | Esperado |
|---|---|---|
| S01 | Variable con IV = 0,01 | Fuera por F1 |
| S02 | PSI calculado a mano en dos distribuciones conocidas | Coincide |
| S03 | Variable con PSI 0,3 en un año | Fuera por F2 |
| S04 | `ltv_indexed` con PSI 0,4 | Se queda (obligatoria) y su PSI se informa |
| S04b | `orig_ltv` y `ltv_indexed` con WoE correlado 0,9 y más IV en `orig_ltv` | Sale `orig_ltv`; `ltv_indexed` se queda |
| S05 | Dos variables con WoE correlado 0,9 | Se queda la de mayor IV |
| S06 | Candidata que da un coeficiente positivo en el desarrollo completo | Descartada en ese paso; se vuelve a probar |
| S07 | Candidata que lleva un VIF a 6 | Descartada en ese paso |
| S08 | Datos con 3 variables útiles y 5 de ruido | El forward elige las 3 y para por mejora < 0,5 pp |
| S09 | 20 variables útiles | Para en 15 |
| S10 | `vintage`, `snapshot_date`, `default_12m`, `orig_interest_rate` u `orig_upb` entre las candidatas | Error |
| S11 | DTI con las Relief Refinance pasando del 0 % al 30 % y el resto del DTI estable | PSI 0 sin las RR (> 0,25 con ellas) |
| S12 | Variable de `psi_exempt` con PSI 0,3 | No cae por F2; su PSI, el año y el motivo se publican. Con IV bajo cae por F1 |

Además: Spearman con empates calculado a mano; VIF a mano con 3 variables (frente a `1 / (1 − R²)`); PSI con un
tramo vacío (suelo); filtros de punta a punta con el binning real. En el forward: la obligatoria entra en el paso 0
aunque otra tenga más Gini; signo incorrecto solo en un fold → entra y se cuenta (decisión 60); constante en un fold →
el Gini de ese fold es el del modelo sin ella (decisión 61); empates por nombre.

### 11.7 Modelos, calibración y puntos (`test_pd_models.py`)

| ID | Caso | Esperado |
|---|---|---|
| K01 | Logit con intercepto en datos sintéticos | PD media en train = tasa observada (tolerancia 1e-6) |
| K02 | Mismo préstamo repetido 4 veces | Error estándar agrupado > error estándar sin agrupar |
| K03 | PD en los límites de la escala (0,0005; 0,00051; 1,0) | Grados 1, 2 y 12 |
| K04 | Puntos | Odds 50:1 → 600; odds 100:1 → 620 |
| K05 | Suma de los puntos de los tramos | Igual al score de la fórmula |
| K06 | Isotónica | Monótona, en [0, 1] y ajustada solo con `calibration` |
| K07 | LightGBM con una relación en U | La recoge: no hay restricción monótona (decisión 69) |
| K08 | Dos entrenamientos con la misma configuración | Modelos y predicciones idénticos |

Además: los coeficientes de `scikit-learn` con `alpha=0.0` coinciden con los de `statsmodels` (1e-6) y con `alpha=1.0`
no; el error agrupado coincide con el sándwich calculado a mano; p > 0,05 → hallazgo y la variable se queda; signo
incorrecto, VIF ≥ 5 o falta de convergencia → error; una scorecard guardada en `models/` y leída da la misma PD (1e-9), con
Missing fusionado, Relief Refinance y categorías no vistas. K06-K08 están en `test_pd_challenger.py` (§11.7b).

### 11.7b Retador (`test_pd_challenger.py`)

| ID | Caso | Esperado |
|---|---|---|
| L01 | Categóricas, nulos y una categoría no vista | Códigos desde 1; `NaN` en los dos últimos casos |
| L02 | Variables de A, B y C | A incluye `is_relief_refinance`; C no tiene historial y no existe en `delinquent`; una prohibida es un error |
| L03 | Cambiar las filas de calibración, test y OOT | Ni la rejilla ni los árboles cambian; `train_challenger` no lee el test ni el OOT |
| L04 | Cambiar el año de test de un fold | El modelo de ese fold no cambia |
| L05 | Gini por prefijos de árboles | Igual que ajustar un modelo con ese número de árboles |
| L06 | Empate en la rejilla; cada hiperparámetro en cada borde; un valor interior | Gana el modelo más simple; hallazgo en todos los bordes, con su ganancia frente al valor contiguo; ninguno en el interior. Solo los tres límites de capacidad activan la reserva |
| L07 | Default con interacción pura entre dos variables | A supera a la scorecard y SHAP pone ese par el primero |
| L08 | Señal solo en una variable con < 5 % de filas distintas de 0 | Un solo tramo en la scorecard y B − C > 0 |
| L09 | Suma de interacciones, con categóricas y nulos | Igual al SHAP nativo; con el código 0 simulado, error |
| L10 | Un modelo comparado consigo mismo | Diferencia y error estándar 0 |
| L11 | Bootstrap pareado | Error menor que sin parear; `(A − S) + (C − A) + (B − C) = B − S` en cada réplica |
| L12 | Lectura de §7.6 | Los cuatro casos, sus bordes (5 pp exactos: entre medias), la tabla combinada y la reserva: con cada límite de capacidad por separado, y no con los bordes simples |
| L13 | Score a 3 decimales frente al exacto | El Gini cambia < 0,01 pp |
| L14 | Validación con y sin retador | Las filas de la scorecard en `metrics.csv` y `verdict.csv` son idénticas |
| L15 | SHA-256 distinto, o falta un modelo | Código 2 y nada escrito |
| L16 | Tipos de la tabla real (`fixtures/pd_schema.py`) | Los fixtures y el código de las dos fases tienen esos tipos; las 24 candidatas se codifican; los tres comandos y `pd.score` funcionan con ellas |
| L17 | Correspondencia de las binarias | La misma que los tramos de la scorecard y que el código que las deriva |
| L18 | Binaria con un valor no previsto; numérica que llega como texto | Error con la variable, el valor o el tipo |

### 11.8 Métricas y veredicto (`test_pd_validation.py`)

| ID | Caso | Esperado |
|---|---|---|
| V01 | Score que ordena perfectamente; score aleatorio | Gini 1 y ≈ 0 |
| V02 | KS en dos distribuciones conocidas | Valor exacto |
| V03 | O/E | 100 defaults y PD sumada 80 → 1,25 |
| V04 | Semáforo en los bordes (5 / 10 pp; 20 / 50 %; 0,10 / 0,25) | Verde, ámbar y rojo según §7.2 (bordes incluidos en el color mejor) |
| V05 | Jeffreys en un caso conocido | p-valor esperado |
| V06 | Grado con 12 defaults | Sin color |
| V07 | Rojo de calibración en el test in-time | Rechazado (A1), informe publicado y código 0 |
| V08 | Rojo de calibración solo en 2008 y en el OOT moratoria | Aceptado; ambos listados como evidencia |
| V09 | Rojo de PSI en el OOT normal | Rechazado (A2) |
| V10 | Gini 0,58 en `current` (test in-time u OOT normal) | Rechazado (A3), con el intervalo y el plan de análisis; código 0. Con 0,58 solo en la CV, no |
| V11 | Retador 6 pp por encima | El veredicto no cambia; hallazgo |
| V12 | Overlay: 30 defaults y PD sumada 300 en forbearance | 0,1 |
| V13 | Bootstrap con cada préstamo repetido 4 veces | El error por préstamos no cambia; el de remuestrear filas sale cerca de la mitad |
| V14 | Bootstrap con la misma semilla y con otra | Idéntico; distinto |
| V15 | Caída entre dos muestras con los mismos préstamos y scores | Error de la caída, 0 |
| V16 | Modo `dev`, cambiando las filas del test in-time y del OOT | Ninguna salida cambia; "sin veredicto" |
| V17 | Modo `full` con el JSON de `models/` distinto del publicado | Código 2 y nada escrito |

V11 llega con el retador, y V16 y V17 se amplían a sus ficheros.

### 11.9 Informes y PD de toda la tabla (`test_pd_reports.py`, `test_pd_score.py`)

| ID | Caso | Esperado |
|---|---|---|
| R01 | Ejecución completa sintética | Todos los ficheros de §8.2 y §8.3 y el informe |
| R02 | Tramo o celda con 5 préstamos en una tabla | `<10`, y la tasa oculta |
| R03 | Cualquier salida | Ningún `loan_id` en `reports/`, en `models/` ni en la terminal |
| R04 | Dos ejecuciones | Ficheros idénticos |
| R05 | Falta la tabla de variables | Código 2 y nada escrito |
| R06 | `pd.score --variant strict` | Usa los modelos de `main`; no reentrena |
| R07 | Tabla sintética con PD conocidas en dos trimestres | `oe_by_quarter_{v}.csv` con defaults / suma de PD exactos por trimestre y segmento |
| R08 | `pd_scores` | Una fila por cada una de entrada, también antes de 2002-03 y en la separación; PD, puntos y grado iguales a los de la scorecard |
| R09 | `oe_cells` | Suma lo mismo que las PD fila a fila y que el CSV; las cuotas 12 y 13 van a los años 0 y 1; la ayuda nula sigue nula |
| R10 | Serie frente a `strict_vs_main.csv` | Mismas filas, defaults y PD media en cada trimestre del OOT, en las dos variantes |
| R11 | Trimestre con 5 préstamos en mora, con 0 defaults o con casi todos en default | Ocultos los dos segmentos y otro trimestre del año |
| R12 | Cambiar el retador | Cambia `pd_challenger`; la serie, no |
| R13 | Modo `dev`, modelo distinto del publicado, tabla o columna ausente; clave nula o repetida | Código 2; código 1. Nada escrito, y lo anterior intacto |

Además: con `sampling.mode: dev`, todo se escribe en `reports/pd_model/dev/`; falta una columna → código 2 y nada
escrito; el resumen de la terminal cabe en cp1252 (consola de Windows); `--mode` manda sobre el YAML; el JSON publicado
y `binning_{segment}.csv` tienen los mismos tramos, fusiones y supresiones. Mientras `pd.train` se construya por etapas,
R01 comprueba las salidas de las que ya existen.

### 11.10 La Fase 2 está terminada cuando

Revisada el 2026-12-27. Los ocho puntos se cumplen.

- [x] **1.** Pasan todos los tests anteriores y `ruff` no da errores. *758 tests, incluidos los lentos.*
- [x] **2.** Existen las tablas de variables de `main` y `strict`, y el contraste con el ELTV está en el informe. *En
  `features_summary_main.md`, al que remite la sección 3 del informe de validación.*
- [x] **3.** `pd.train` y `pd.validate` terminan con `sampling.mode: full`, y el informe tiene un veredicto. Si es "rechazado",
  se documenta con el plan de análisis de la decisión 64 y se decide en una decisión nueva antes de cerrar la fase.
  ***RECHAZADO (A2, A3)**; plan aplicado con el retador (Mixto) y decisión 73.*
- [x] **4.** El informe incluye la calibración por año (evidencia para la Fase 3), el overlay de la moratoria, la comparación
  con el retador y la sensibilidad `strict`. *Secciones 5, 8 y 9.*
- [x] **5.** Existen las PD de toda la tabla (1999-2025) para las dos variantes. *22.558.342 filas en `main` y 22.392.411 en
  `strict`, en `data/`. La serie O/E cuadra con el EDA y con el informe (0002, "Lectura de la serie O/E").*
- [x] **6.** Las decisiones están en `docs/decisions/0002-modelo-pd.md` y las referencias "por contrastar" se han revisado o
  siguen marcadas. *Decisiones 31 a 73. Sigue marcada una: el suelo de PD de Basilea III (§6.2 y §9).*
- [x] **7.** El repositorio no contiene datos de Freddie Mac, ni series descargadas, ni `models/`. *Comprobado en los ficheros
  actuales y en todo el historial.*
- [x] **8.** El workflow de CI ejecuta la suite completa y `ruff` en cada push. *`.github/workflows/tests.yml`.*

### 11.11 Repositorio público

Esta sección suponía que el repositorio era privado. **Es público** (comprobado el 2026-12-27).

- [x] **Historial de git: se mantiene,** con la limitación documentada. Los CSV de binning de `e75e6ea`, restados de los actuales, permiten
  despejar cinco celdas de menos de 10 préstamos. Son recuentos de "dato no informado", sin identificadores. Reescribir el historial
  rompería la prueba de fecha de los prerregistros (decisión 63, corrección del 2026-12-27).

## 12. Requisito para la Fase 3: el satélite se estima sobre el O/E (decisión 53)

**Problema: contar dos veces el precio de la vivienda.** `ltv_indexed` usa el HPI, así que la PD de la scorecard ya
sube cuando caen los precios: un préstamo con LTV 80 pasa a LTV 100 y su PD aumenta. Si el satélite se estimara sobre
la **tasa de default bruta** con el HPI entre sus variables, su coeficiente recogería otra vez ese mismo efecto, que
ya está en la PD. En un escenario de la Fase 4 con una caída de precios, la PD subiría por dos vías: por el LTV dentro
de la scorecard y por el multiplicador del satélite. La pérdida quedaría sobreestimada.

Lo mismo pasa con la **composición de la cartera**: la tasa bruta cambia si cambia la mezcla de FICO, LTV o el peso
del segmento en mora, y la scorecard ya explica esos cambios. Un satélite sobre la tasa bruta los atribuiría a la
macro.

**Requisito.** La variable dependiente del satélite de la Fase 3 es el **cociente observado/esperado (O/E) por
trimestre**:

```
O/E(t) = defaults observados en t / Σ PD_scorecard de las filas de t
```

con la scorecard congelada (§7.5), por trimestre desde `representative_from` y, si la Fase 3 lo decide, por segmento
o por estado. La Fase 2 entrega esa serie en `reports/pd_model/oe_by_quarter_{v}.csv` y las PD fila a fila en
`data/processed/pd_scores/`. Para controlar la composición están las celdas de `data/processed/oe_cells/`, que añaden la antigüedad, la
ayuda y la falta de HPI, y no se publican.

- El satélite explica solo lo que la PD **no** explica: el ciclo que queda después de las características del préstamo
  y del LTV indexado. Una formulación equivalente es un logit con `logit(PD_scorecard)` como *offset*; la Fase 3 elige
  la forma.
- El HPI puede entrar en el satélite, pero su coeficiente se interpreta como un efecto **adicional** al del LTV (por
  ejemplo, expectativas de precios), no como el efecto total.
- **Antigüedad:** las scorecards no la incluyen (§9). La cartera madura a la vez que avanza el ciclo, así que antes de
  estimar el satélite hay que mirar el O/E por antigüedad, para no atribuir a la macro un efecto de la edad. En `current` hay
  patrón, así que **el satélite controlará la composición por antigüedad** (edad-periodo-cohorte, decisión 67). Edad,
  periodo y cohorte no se pueden estimar libremente a la vez, porque `cohorte = periodo − edad`: la spec de la Fase 3 tiene
  que decir qué restricción impone.
- **Territorios sin HPI** (Puerto Rico, Guam): su `ltv_indexed` es nulo y no se mueve con el escenario (§9). La Fase 3 decide
  su tratamiento antes de estimar.
- **En la Fase 4:** `PD del escenario = PD_scorecard(con el LTV recalculado con el HPI del escenario) × ajuste del
  satélite (macro del escenario)`. El HPI del escenario entra por el LTV, y el satélite solo añade lo residual.
- **Prueba prevista para la Fase 3:** en datos sintéticos donde el default depende solo del LTV indexado, un satélite
  sobre el O/E debe dar un coeficiente del HPI ≈ 0, y uno sobre la tasa bruta, no. Así se demuestra que el doble
  conteo está evitado.
