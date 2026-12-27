# 0002. Modelo de PD a 12 meses: muestra, variables, modelos y validación

- **Estado:** aceptada
- **Fecha:** 2026-12-21 (decisiones 54-56 y forma de la 45, también del 2026-12-21, al implementar §3-§4)
- **Reglas resultantes:** [SPEC_fase2.md](../SPEC_fase2.md)
- **Antecedente:** [0001](0001-definicion-default-y-poblacion.md) (decisiones 1-30). La numeración continúa para que
  "decisión N" sea única en todo el proyecto.

Este registro explica **por qué** se eligió cada opción y qué se descartó. Las decisiones salen de una entrevista en
seis bloques; en cada pregunta se compararon opciones con sus pros, contras y la práctica habitual. Si una decisión
cambia, se actualizan a la vez este documento, SPEC_fase2.md y los tests.

Sobre las fuentes: igual que en la 0001, las referencias a Basilea, EBA, BCE e IFRS 9 resumen la práctica conocida y
**no se han contrastado con el texto original**. Sí están contrastados (2026-12-21) los nombres y el formato de los
ficheros de FHFA (en fhfa.gov, SPEC_fase2 §2.1) y la lista de estados con ejecución judicial (con la fuente citada en
la decisión 42). Toda la evidencia numérica es agregada (consultas del 2026-12-21 sobre la tabla `main`).

## Resumen

| # | Tema | Decisión |
|---|---|---|
| 31 | Muestreo | Hash de `loan_id`, 25 % de préstamos, todos sus snapshots trimestrales |
| 32 | Cortes temporales | Desarrollo 2002-03 → 2018-12; OOT 2019-12 → 2025-06 en dos subperiodos |
| 33 | Validación cruzada | Ventana expansiva por año; 5 folds para seleccionar, 14 para informar |
| 34 | Test in-time | Préstamos no muestreados; un trozo aparte para calibrar el retador |
| 35 | LTV indexado | `current_upb` sobre el valor actualizado con el HPI por zip3 o estado |
| 36 | Desfase del HPI | Trimestre anterior a `t` en la referencia; la base, sin desfase (revisada) |
| 37 | ELTV | Solo como contraste desde 2017 |
| 38 | Serie del HPI | All-transactions en zip3 y estado |
| 39 | Variables de calendario | Prohibidas como predictores |
| 40 | DTI y Relief Refinance | Flag aparte; el DTI de las RR con WoE 0 |
| 41 | Forbearance | Variable con el nulo como "no"; overlay en la moratoria |
| 42 | Variables externas | SATO y estado judicial; sin incentivo de refinanciación |
| 43 | Filtros | IV, PSI, correlación, VIF y signo; `ltv_indexed` obligatoria |
| 44 | Selección final | Forward por Gini medio en los folds temporales |
| 45 | Monotonía | Obligatoria con forma a priori (13 numéricas); pico solo en la antigüedad; 5 numéricas excluidas |
| 46 | Segmentación | Dos scorecards: al corriente y en mora en `t` |
| 47 | Implementación | `optbinning` + `statsmodels`, con tests propios sobre sus resultados |
| 48 | Retador | Un LightGBM único con restricciones monótonas (**sustituida por la 68 y la 69**) |
| 49 | Calibración | Media del ciclo, sin recalibrar, más escala maestra de 12 grados |
| 50 | Aceptación | Bloquea un rojo en el test in-time o en el OOT normal (Gini, PSI) |
| 51 | Variante `strict` | Se puntúa con el modelo de `main`; no se reentrena |
| 52 | Modelo final | Congelado en el desarrollo; reestimación como trabajo futuro |
| 53 | Requisito para la Fase 3 | El satélite se estima sobre el O/E por trimestre, no sobre la tasa bruta |
| 54 | Split al vuelo | `hash_bucket`, `period` y `split` se calculan al leer; no se guardan en la tabla de variables |
| 55 | Tramos no optimizados | Missing, binarias y categóricas: tramo propio con ≥ 50 eventos y ≥ 10 préstamos; si no, se fusionan |
| 56 | VIF antes del forward | Informativo; F4 sigue siendo una restricción del forward |
| 57 | PSI del DTI | Sin las filas de Relief Refinance |
| 58 | Canal | Armonizado en Retail frente a TPO (B, C y T) |
| 59 | PSI de composición | `loan_age_months` y `upb_ratio` exentas de F2, con su PSI publicado |
| 60 | Signo y VIF en el forward | Bloquean en el ajuste con el desarrollo completo; en los folds solo se informan |
| 61 | Tramo único en un fold | La variable es neutra en ese fold |
| 62 | Variable no significativa | Hallazgo del informe; no se quita |
| 63 | Missing sin los mínimos | Se fusiona de verdad con su tramo más cercano, también en el modelo |
| 64 | A3 y veredicto | El 60 % no se baja; un rechazo es un resultado publicado (código 0), con un plan de análisis |
| 65 | Qué abre cada modo | `dev`: solo train y CV. Test in-time y OOT, solo con `full` y el modelo definitivo |
| 66 | Error del Gini y O/E por antigüedad | Informativos; bootstrap de préstamos, 1.000 réplicas |
| 67 | Seasoning | La scorecard no se modifica; se controla en el satélite de la Fase 3 (edad-periodo-cohorte) |
| 68 | Variantes del retador | Por segmento: A (variables de la scorecard), B (las 24 candidatas) y, en `current`, C (B sin historial) |
| 69 | Ajuste del retador | Sin monotonía; rejilla por Gini en CV, con el número de árboles dentro y sin early stopping |
| 70 | Lectura del retador | Prerregistrada: dirime `current` en el OOT normal; 5 pp con el valor puntual, 0 con el intervalo |
| 71 | Historial de mora en `current` | Hallazgo de proceso: IV 0 por el mínimo del 5 % de filas; B − C mide lo que aporta |
| 72 | SHAP y score del retador | Librería `shap` para las interacciones; códigos desde 1; score a 3 decimales; Gini sin calibrar |
| 73 | Cierre de la fase | Sigue la scorecard actual, con su rechazo (A2, A3); mora y ayuda, al overlay de la Fase 3; v2 prerregistrada sin código |

## Muestra y particiones

### 31. Muestreo: hash del préstamo, 25 %, trimestral
**Descartado:** todos los préstamos con un snapshot al año; 50 % con un snapshot al año; case-control con pesos.
- **Evidencia de tamaño:** desde 2002-03 hay 21,8 M filas, 1,26 M préstamos y 204 k defaults (0,93 %). En pandas o
  scikit-learn ocuparían 7-10 GB de un portátil de 15 GB. El 25 % son unos 5,5 M filas y 51 k defaults (3,5 M y
  41 k en el desarrollo).
- **Por préstamo y no por fila:** un default aparece en hasta 4 snapshots. Muestrear filas repartiría un préstamo
  entre entrenamiento y test, y el test mediría memoria, no generalización.
- **Hash determinista (SHA-256) y no aleatorio:** la misma muestra en cualquier máquina y ejecución, sin depender de
  una semilla; `hash()` de Python cambia en cada proceso.
- **Trimestral y no anual:** el snapshot anual evita el solapamiento (método de cohortes), pero pierde la secuencia
  de la mora (0 → 1 → 2 meses), que es de lo más informativo, y no encaja con los escenarios trimestrales.
- **Sin case-control:** con 200 k defaults no hace falta. Exigiría pesos en el WoE, el ajuste y las métricas, y
  corregir el intercepto: un error clásico de calibración.
- **Práctica habitual:** los modelos de PD de comportamiento se construyen sobre snapshots periódicos de la cartera,
  muestreando a nivel de contrato o cliente; el solapamiento se trata agrupando los errores por préstamo.
- **Coste:** se entrena con una cuarta parte de la información. La fracción es un parámetro.

### 32. Cortes: desarrollo 2002-2018, OOT 2019-12 a 2025-06
**Descartado:** desarrollo hasta 2015 con dos OOT (2016-2019 y 2019-2025); desarrollo hasta 2021 con OOT 2022-2025.
- El desarrollo cubre un ciclo completo: burbuja, crisis y recuperación. Basilea pide para la PD una serie larga que
  incluya una recesión.
- El OOT es lo más reciente, como lo reservaría un validador.
- Se informa en dos subperiodos porque no son comparables: la **moratoria** (2019-12 → 2021-03), con la ayuda de la
  COVID en la ventana, y el **OOT normal** (2021-06 → 2025-06).
- **Por qué no hasta 2021:** metería la moratoria en el entrenamiento, donde `in_forbearance` tiene el efecto
  contrario al de 2014-2018, y dejaría un OOT corto y tranquilo.
- **Por qué no hasta 2015:** se pierden 3 años de desarrollo; los dos subperiodos del OOT dan la misma lectura.
- **Separación:** 12 meses entre el último snapshot de desarrollo (2018-12) y el primero de OOT (2019-12), para que
  ninguna etiqueta de entrenamiento vea meses del OOT (SPEC §4.7). Se pierden 3 snapshots de 2019.
- **Coste:** el OOT más largo está distorsionado por la ayuda; por eso el veredicto solo usa el OOT normal (decisión 50).

### 33. Validación cruzada temporal: ventana expansiva
**Descartado:** k-fold aleatorio (decidido ya en el contexto de la fase).
- Fold del año `Y`: entrena con lo anterior a `(Y−1)`-03 y prueba en `Y`. Reproduce lo que pasaría en producción.
- **El binning se reajusta dentro de cada fold:** con los tramos del desarrollo completo, el fold vería el futuro.
- **Cinco folds para seleccionar** (2006, 2009, 2012, 2015, 2018) y **catorce para informar** (2005-2018). Con
  ~30 candidatas, hasta 15 pasos y dos segmentos, el forward con 14 folds supondría miles de ajustes sobre millones
  de filas: muchas horas en un portátil. Cinco folds cubren antes, durante y después de la crisis.
- **Lo que se espera ver:** el modelo entrenado hasta 2006 infraestima 2007-2009. Es la evidencia que justifica el
  satélite de la Fase 3.

### 34. Test in-time con préstamos no muestreados
**Descartado:** partir la muestra en 70/30; no tener test in-time.
- La terna train / test in-time / OOT separa dos problemas: el **sobreajuste** (test in-time) y la **deriva
  temporal** (OOT). Un validador espera las dos.
- Con el muestreo por hash, el test sale de otros buckets: no le quita datos al entrenamiento.
- **Precisión al redactar:** la calibración isotónica del retador (decisión 48) se aprendió inicialmente "sobre el
  test in-time". Eso convertiría sus métricas en métricas dentro de muestra. Se reserva un trozo aparte: buckets
  [25, 30) para calibrar y [30, 50) para el test.

## LTV indexado

### 35. Fórmula y geografía
**Descartado:** cruzar por `msa` (decisión 21).
- El LTV original no ve la caída de precios. El LTV actual sí: un prestatario con patrimonio negativo tiene un
  incentivo para dejar de pagar. Es la variable por la que un escenario de precios de la Fase 4 mueve la PD.
- Numerador `current_upb`: el LTV baja con la amortización.
- **La fecha de originación no existe en el SFLLD:** se aproxima con `first_payment_date − 2 meses`, lo habitual.
- zip3 si está publicado en los dos trimestres del cociente; si no, el estado en los dos. Mezclar niveles en un mismo
  cociente compararía índices con bases distintas.

### 36. Desfase: trimestre anterior a `t` en la referencia; la base, sin desfase
**Descartado:** el trimestre de `t`; los dos con el contemporáneo como sensibilidad; el desfase también en la base
(versión inicial de esta decisión).
- FHFA publica unos 2 meses después del fin del trimestre. En el snapshot de marzo de 2008, el índice del 1T-2008 no
  existía. Usarlo incumpliría la regla anti-fuga de SPEC §3. Es lo que haría un banco en producción.
- **Revisión del 2026-12-21 (pedida por el usuario al aprobar el plan de implementación): la base NO lleva
  desfase.** La versión inicial desfasaba también el trimestre de originación, para que el cociente valiera 1 en el
  trimestre de concesión. Pero el desfase es un problema de *publicación*, y solo afecta a la fecha de referencia:
  - El índice del trimestre de originación ya está publicado en cualquier snapshot posterior.
  - La tasación de origen (y por tanto `orig_ltv`) ya incorpora los precios de ese trimestre.
  - Con el desfase en los dos lados, el cociente mediría la variación desde el trimestre **anterior** a la
    concesión. En 2008, cada préstamo recibiría la caída de precios del trimestre previo a su firma, que ya estaba en su
    tasación: el LTV saldría sistemáticamente sobreestimado al caer los precios (y al revés al subir).
- **Regla resultante:** `base` = trimestre de originación; `ref` = trimestre anterior a `t`; si `ref ≤ base`, el
  cociente vale 1 (aún no se conoce ninguna variación desde la concesión). Ejemplo: concedido en 1T-2008, en 2008-06
  el cociente es 1; en 2008-09, HPI(2T-2008) / HPI(1T-2008). Tests H03, H03b y H08-H08d.
- **Coste:** el LTV va unos 3 meses por detrás de los precios; en la caída rápida de 2008 se nota.

### 37. ELTV: solo contraste
**Descartado:** híbrido (nuestro LTV hasta 2017 y ELTV desde entonces); ignorarlo.
- Una sola definición en todo el periodo. El híbrido crea una ruptura en 2017 que el modelo no distingue de un cambio
  real, y todo el OOT usaría una variable distinta de la del entrenamiento.
- El ELTV, con el AVM de Freddie Mac, es una validación externa gratuita de la variable más importante para la Fase 4.
  Se mide por año y avisa si la correlación o la diferencia se salen de lo razonable.

### 38. Serie: all-transactions en los dos niveles
**Descartado:** purchase-only en el estado; solo estado desde FRED.
- A nivel zip3 solo existe la serie all-transactions. Usar la misma en el fallback de estado mantiene la coherencia:
  el LTV no depende de qué tipo de índice le tocó al préstamo.
- **Coste:** la serie incluye tasaciones de refinanciaciones, algo más ruidosas que las compraventas. Y FHFA revisa
  la historia en cada publicación: se usa la actual (limitación documentada).

## Variables

### 39. Sin variables de calendario
- `snapshot_date`, `vintage` o dummies de año absorberían el ciclo, que es lo que debe explicar el satélite, y no
  tienen valor en un escenario futuro.
- La mala calidad de concesión de 2006-2007 debe entrar por las variables del préstamo (FICO, LTV, DTI, SATO), no por
  una etiqueta de año.
- Fijado como regla, no preguntado: es la práctica estándar en modelos de PD que alimentan un stress test.

### 40. DTI y Relief Refinance: flag aparte y WoE 0
**Descartado:** todo dentro del DTI (sin flag); segmentar por Relief Refinance.
- **Problema:** el 100 % de las Relief Refinance tienen el DTI nulo (decisión 16). La categoría "DTI nulo RR" es
  idéntica a `is_relief_refinance = 1`: con las dos en la regresión hay colinealidad perfecta.
- **Solución:** `is_relief_refinance` lleva el efecto del programa; el binning del DTI se ajusta sin las RR y su
  categoría recibe WoE 0, así que no aporta nada. Cada variable significa una sola cosa.
- El "DTI nulo en un préstamo normal" (1,73 % de default en el EDA, frente al 0,73 % de las RR) sí es informativo y
  tiene su propia categoría.
- **Por qué no segmentar:** el segmento RR es pequeño (unos 4 k defaults en la muestra) y duplicaría el trabajo.

### 41. `in_forbearance`: el nulo como "no", y overlay en la moratoria
**Descartado:** variable sin overlay; sacarla del modelo y tratarla solo con overlay.
- La decisión 4 ya pedía que entrara como variable. Con el desarrollo hasta 2018 solo aprende el forbearance
  individual (2014-2018: entre un 40 % y un 65 % acaba en default; unas 490 filas en la muestra).
- **El nulo anterior a 2014 va con "no".** Como categoría propia, "no informado" equivaldría a "snapshot anterior a
  2014": una dummy de calendario disfrazada (decisión 39).
- **Overlay:** en el OOT moratoria hay 40.932 filas en forbearance y 2.893 defaults (7,1 %); la scorecard predecirá
  mucho más. Se cuantifica un ajuste post-modelo (O/E de esas filas) y se documenta. En 2020-2021, la EBA, el BCE y los
  auditores aceptaron overlays para las moratorias en lugar de reestimar los modelos.
- **Coste:** el overlay no se aplica a la PD guardada; la Fase 3 decide cómo usarlo.
- **Resultado en modo completo (2026-12-22): la variable no entra en ninguna scorecard.** `in_forbearance_model` cae por
  F1 (IV ≈ 0). El desarrollo acaba en 2018 y el forbearance masivo es de 2020, que está en el OOT:
  - en `delinquent` hay 419 filas en forbearance (0,9 %), con un 47,7 % de default frente al 32,4 % del resto. El
    efecto existe, pero con tan pocas filas el IV es 0,004: el IV mide cuánto separa la variable en el conjunto;
  - en `current`, la categoría no llega a 50 eventos y se queda en un tramo único (decisión 55).
  - **Consecuencia:** el efecto de la moratoria lo recoge solo el overlay, no el modelo.

### 42. SATO y estado judicial; sin incentivo de refinanciación
- **SATO:** el tipo original menos el PMMS del mes de originación. El tipo absoluto depende del año; el diferencial
  muestra el riesgo que vio el prestamista y que no está en FICO, LTV ni DTI. Es de los predictores más potentes en la
  literatura sobre hipotecas y es estático, no macro.
- **Precisión al redactar:** se usa el PMMS a 15 años para plazos de hasta 180 meses y el de 30 años para el resto.
  Comparar un préstamo a 15 años con el tipo a 30 inflaría su SATO negativo.
- **Estado judicial:** rasgo estructural (proceso de ejecución más largo, otro calendario de REO y bajas), no
  cíclico. Es la alternativa a 50 dummies de estado, que absorberían el ciclo regional del satélite por estado.
- **Lista de estados judiciales (contrastada el 2026-12-21).** 22 estados: CT, DE, FL, IA, IL, IN, KS, KY, LA, ME,
  ND, NE, NJ, NM, NY, OH, OK, PA, SC, SD, VT, WI.
  - **Fuente:** Cordell, L. y Lambie-Hanson, L. (2015), *A Cost-Benefit Analysis of Judicial Foreclosure Delay and a
    Preliminary Look at New Mortgage Servicing Rules*, Federal Reserve Bank of Philadelphia, Working Paper 15-14.
    Figura 1, "Dominant State Foreclosure Practices" (p. 18), y el texto de la p. 4: "28 states and the District of
    Columbia are classified as statutory, while 22 states primarily use judicial foreclosure". Usa la clasificación
    de Cordell et al. (2015) y Cutts y Merrill (2008). La Figura 9 del mismo documento confirma los estados pequeños
    del noreste.
  - **Cambios frente a la lista inicial** (escrita de memoria, "por contrastar"): entran **NE** y **SD**; sale **HI**
    (*statutory* en la fuente); sale **PR**, que la fuente no clasifica y que además no tiene HPI.
  - Es la práctica **dominante**: algunos estados admiten las dos vías, y la ley puede haber cambiado desde 2015.
    Para una variable estructural es suficiente.
  - La fuente se guarda en configs/ (`judicial_states_source`). **Si es `null`, `pd.features` avisa** en la terminal
    y en `features_summary_{v}.md` de que la lista no está contrastada (test H18): una lista sin fuente no puede pasar
    desapercibida.
- **Lo que la fuente no clasifica es desconocido, no "extrajudicial"** (pedido por el usuario el 2026-12-21).
  `judicial_state` toma tres valores:
  - `true`: el estado está en `judicial_states`;
  - `false`: la fuente lo clasifica (`classified_states`: los 50 estados y DC) y no como judicial;
  - `NULL`: la fuente no lo clasifica (PR, GU, VI y demás territorios) o `property_state` es nulo.
  - **Por qué:** con un `false`, PR quedaría mezclado con los estados *statutory* y el modelo atribuiría a esos
    préstamos un régimen de ejecución que nadie ha comprobado. El nulo dice la verdad ("no se sabe") y el tratamiento
    de nulos ya previsto lo recoge: categoría `Missing` propia en el binning (SPEC_fase2 §4.3) y nulo nativo en el
    LightGBM. Es el mismo criterio que la Fase 1 con `in_forbearance` antes de 2014, donde un `false` afirmaría que no
    hubo ayuda.
  - `judicial_states` debe estar contenida en `classified_states` (la configuración lo valida). Para clasificar PR
    habría que añadirlo a las dos listas, citando una fuente que lo clasifique (tests H11 y H11b).
  - **Coste:** la variable deja de ser binaria pura; el grupo nulo es muy pequeño, así que en el binning se fusionará
    probablemente con el tramo de WoE más cercano (§4.3), y se documentará.
- **Incentivo de refinanciación (descartado):** el tipo actual menos el de mercado predice bien el default de
  prestatarios atrapados en 2008-2010, pero depende del tipo de mercado, que es macro: se solaparía con el satélite y
  obligaría a proyectar tipos en cada escenario de la Fase 4.

### 43. Filtros: IV, PSI, correlación, VIF y signo
- Paquete estándar (Siddiqi, *Credit Risk Scorecards*): IV ≥ 0,02; PSI por año < 0,25; |ρ| entre WoE ≤ 0,7, con la
  de mayor IV; VIF < 5; coeficientes con el signo esperado.
- **IV alto no es fuga aquí:** las variables de mora tienen IV > 1 de forma legítima.
- **El filtro de PSI cumple su función con los tipos de interés:** el tipo original y el actual siguen el nivel de
  tipos de cada año, y es lógico que caigan; el SATO lleva la parte de riesgo. (Al fijar las formas se decidió
  excluirlos directamente como calendario encubierto: decisión 45.)
- **`ltv_indexed` es obligatoria en los dos segmentos y queda exenta de los filtros de PSI y de correlación**
  (propuesta al redactar, confirmada por el usuario el 2026-12-21).
  - **Exenta del PSI** porque su PSI es alto por diseño: se mueve con el ciclo de precios de la vivienda. Ese
    movimiento no es inestabilidad del modelo, sino la información que se quiere capturar. El PSI se informa.
  - **Exenta de la correlación, y siempre gana:** si `orig_ltv` y `ltv_indexed` son redundantes (|ρ| > 0,7 entre sus
    WoE), **sale `orig_ltv`, nunca la indexada**, aunque `orig_ltv` tenga más IV. La regla general ("se queda la de
    mayor IV") se invierte solo para las variables obligatorias.
  - **Motivo:** el proyecto es un stress test. En la Fase 4, un escenario de caída de precios solo puede mover la PD a
    través de una variable que dependa del precio actual de la vivienda. El LTV original es fijo desde la firma: con
    él en el modelo, una caída del 30 % de los precios dejaría la PD igual. Elegir entre las dos por IV optimizaría la
    discriminación histórica a costa de la capacidad del modelo de responder a escenarios, que es su uso principal.
  - **Coste:** puede perderse algo de discriminación si `orig_ltv` ordenaba un poco mejor en la historia. Si el IV de
    `ltv_indexed` es bajo en un segmento, es un hallazgo del informe, no un motivo para quitarla.
  - **Consecuencia:** como la PD ya lleva el efecto del precio de la vivienda, el satélite de la Fase 3 no puede
    estimarse sobre la tasa de default bruta (decisión 53).
  - Test S04b.

### 44. Selección final: forward por Gini en CV temporal
**Descartado:** stepwise por p-valor o AIC; Lasso sobre los WoE.
- Con 3,5 M de filas, todo es significativo: el stepwise por p-valor lo mete todo.
- El criterio de Gini fuera de tiempo premia lo que generaliza en el tiempo y es fácil de documentar y reproducir.
  Se para con una mejora < 0,5 pp o 15 variables.
- El Lasso elige bien, pero sus coeficientes encogidos tienen sesgo y son poco habituales en una scorecard
  regulatoria.
- Durante la selección se usa `scikit-learn` por velocidad; el modelo final, `statsmodels`.
- **Sin penalización, comprobado en la documentación de la versión instalada (scikit-learn 1.10.0,** docstring de
  `LogisticRegression` en `sklearn/linear_model/_logistic.py`**):**
  - líneas 1152-1154: `alpha : float, default=1.0`; "`alpha = 0` is equivalent to unpenalized logistic regression";
  - líneas 1172-1175: "`C` was deprecated in version 1.10 and will be removed in 1.14. Use `alpha` instead".
  - El valor por defecto (`alpha=1.0`) **sí penaliza**, así que el código escribe siempre `alpha=0.0`. Un test compara los
    coeficientes con los de `statsmodels` y comprueba que con `alpha=1.0` esa comparación falla.

### 45. Monotonía obligatoria con forma a priori
**Descartado:** monotonía preferida con excepciones decididas al ver los datos; binning libre.
- La práctica supervisora (guía TRIM del BCE, directrices de la EBA) pide que los factores de riesgo tengan una
  relación con sentido económico. Los dientes de sierra suelen ser inestables fuera de muestra.
- Las formas se fijan **antes** de mirar los datos: una excepción decidida después es difícil de defender.
- **Única excepción: la antigüedad**, con forma de pico. Las hipotecas impagan sobre todo entre los años 2 y 5;
  forzarla a monótona destruiría la señal.
- **Evidencia sobre el LTV 91-95 %.** En el EDA, el tramo 91-95 (1,32 %) sale por debajo del 81-90 (1,39 %). Por
  periodo:

  | Snapshots | 81-90 | 91-95 | > 95 |
  |---|---|---|---|
  | 2002-2006 | 1,62 | 2,17 | 2,54 |
  | 2007-2010 | 4,11 | 4,31 | 6,32 |
  | 2011-2014 | 1,63 | 1,65 | 1,97 |
  | 2015-2018 | 0,62 | 0,61 | 1,11 |
  | 2019-2025 | 0,63 | 0,84 | 0,99 |

  Dentro de cada periodo la relación es monótona o plana. La irregularidad del agregado es una **paradoja de
  Simpson**: los 91-95 pesan más en los años tranquilos. Forzar la forma creciente es correcto.
- **Las formas (fijadas el 2026-12-21, antes de ver ningún binning con datos reales).** El usuario pidió una
  justificación económica de una línea por variable y excluir las que no la tuvieran, en lugar de elegir la forma
  mirando los datos. La forma es la de la **tasa de default** (`binning.trends` en configs/):

  | Variable | Forma | Justificación |
  |---|---|---|
  | `classic_fico` | decreciente | El FICO está construido para ordenar el riesgo de impago del prestatario |
  | `orig_ltv` | creciente | Menos entrada = menos colchón de patrimonio y más incentivo al impago si caen los precios |
  | `orig_cltv` | creciente | Igual que el LTV, contando también los préstamos secundarios |
  | `ltv_indexed` | creciente | Patrimonio actual: con patrimonio negativo, un choque de renta lleva al impago (doble disparador) |
  | `orig_dti` | creciente | Más carga de deuda sobre la renta = menos margen ante un choque |
  | `sato` | creciente | Un tipo por encima del de mercado es la prima que el prestamista cobra por un riesgo que ve |
  | `orig_loan_term` | creciente | Un plazo largo amortiza más despacio; el de 15 años lo eligen prestatarios más solventes |
  | `mi_pct` | creciente | La cobertura del seguro hipotecario crece con el LTV: marca préstamos con menos entrada |
  | `delinquency_months` | creciente | Las tasas de transición (*roll rates*) suben con cada mes de mora |
  | `max_delinquency_12m` | creciente | Una mora pasada más profunda anticipa más mora |
  | `months_delinquent_12m` | creciente | Más meses en mora en el último año = historial de pago peor |
  | `upb_ratio` | creciente | A igual antigüedad, un ratio bajo es haber amortizado de más; > 1, mora capitalizada |
  | `loan_age_months` | pico | Curva de seasoning: el impago crece en los primeros años y baja después |

  La referencia del pico es la curva SDA (*Standard Default Assumption*) de la PSA: sube hasta el mes 30, es plana
  hasta el 60 y baja después. **Pendiente de contrastar** con el documento original de la PSA.
- **Cinco numéricas excluidas** de las candidatas (confirmado por el usuario el 2026-12-21):
  - **`orig_interest_rate` y `current_interest_rate`: calendario encubierto.** Su nivel sigue sobre todo el nivel de
    tipos del año de concesión. Un 7 % era normal en 2006 y vuelve a serlo en 2023-2025: en el OOT el modelo trataría
    esas hipotecas como las de antes de la crisis. Además, su IV lleva dentro la crisis (los años de tipos altos
    coinciden con las cosechas malas) y podría ganar al SATO por IV en F3. El riesgo de precio ya lo mide `sato` (tipo
    frente al de mercado del mes), el de cuota `orig_dti` y el de las modificaciones `is_modified`. Pasan a
    `FORBIDDEN_PREDICTORS` en el código, junto a las variables de calendario de la decisión 39.
  - **`orig_upb`: calendario encubierto.** El importe nominal crece con los precios de la vivienda, así que mezcla el
    tamaño del préstamo con el año. Su justificación ("los préstamos pequeños impagan más") ya era débil. También en
    `FORBIDDEN_PREDICTORS`.
  - **`months_observed_12m`: sin dirección propia.** Es casi `min(antigüedad, 12)`: el denominador de las variables
    de mora, no un factor de riesgo. En el primer año su dirección es ambigua (los impagos tempranos, *early payment
    defaults*, van en contra de la curva de seasoning), y su contenido ya está en `loan_age_months`.
  - **`remaining_months`: redundante.** Es `plazo − antigüedad + extensión`, una combinación de `orig_loan_term`,
    `loan_age_months` e `is_modified` sin dirección única.

### 46. Dos scorecards por estado de mora
**Descartado:** un modelo con validación por segmento; scorecard más tabla de tasas para la mora (pool approach).
- **Evidencia (desarrollo):** al corriente, 14,2 M filas y 0,72 % de default; en mora, 193 k filas (1,3 %) y 32,3 %
  de default, con el 38 % de los defaults.
- Un logit aditivo con WoE no capta la interacción principal: el FICO discrimina mucho entre préstamos al corriente y
  poco entre los que deben dos meses. Con un solo modelo, la mora domina el score y el segmento en mora sale mal
  calibrado.
- **Práctica habitual:** los modelos de comportamiento hipotecario se segmentan por estado de mora; encaja con IFRS 9,
  donde 30 días de mora es un disparador de Stage 2.
- **El pool approach** es muy transparente, pero ignora el resto de variables en el segmento con más defaults.
- **Coste:** dos binnings, dos selecciones y dos validaciones.

## Modelos y calibración

### 47. `optbinning` + `statsmodels`, con tests propios
**Descartado:** binning propio; binning propio contrastado con `optbinning`.
- `optbinning` es la librería abierta de referencia en consultoría para binning con restricciones de forma, valores
  especiales y nulos.
- **Condición del usuario:** tests propios sobre sus resultados con fixtures sintéticos (forma fijada, mínimo de
  préstamos por tramo, WoE e IV recalculados a mano, DTI nulo RR con WoE 0, DTI nulo normal como categoría), y una
  explicación de cómo elige los cortes ([optbinning_cortes.md](../optbinning_cortes.md)). Se usa la librería, pero
  se comprueba que hace lo que la spec dice.
- `optbinning` no sabe asignar "WoE 0" a una categoría: el DTI se ajusta sin las RR y el 0 se asigna al transformar.
- **Alcance (precisado al implementar, decisión 55):** `optbinning` elige los cortes de las numéricas. Las binarias y
  las categóricas se agrupan en el código con la regla de eventos de la decisión 55, porque la librería les imponía un
  mínimo de filas.
- `statsmodels` da errores estándar agrupados por préstamo, necesarios por el solapamiento de ventanas (SPEC §4.7).
- **Coste:** dependencia pesada (OR-Tools, unos 100 MB).

### 48. Retador: un LightGBM único y monótono
> **Sustituida el 2026-12-22 por las decisiones 68 (modelos por segmento), 69 (sin monotonía) y 72 (librería `shap`).** El
> texto se conserva porque explica qué se perdía con cada opción.

**Descartado:** LightGBM sin restricciones; dos LightGBM (monótono y libre).
- **Único para los dos segmentos:** si iguala a las dos scorecards, la segmentación captó la interacción principal; si
  las supera claramente, queda señal sin usar.
- **Monótono:** con las mismas formas que la scorecard, la comparación es justa y el modelo es defendible. LightGBM no
  admite la forma de pico: la antigüedad queda libre.
- **Práctica habitual:** en banca, el machine learning se usa sobre todo como retador o *benchmark* del modelo
  regulatorio (la EBA lo recoge en su seguimiento del ML en IRB).
- SHAP con las contribuciones nativas de LightGBM, sin añadir la librería `shap`.

### 49. Calibración: media del ciclo y escala maestra
**Descartado:** sin escala maestra; anclar a una tasa de largo plazo definida aparte.
- Un logit con intercepto ya reproduce la tasa media del desarrollo. Esa media mezcla los años tranquilos y la crisis:
  es una PD "de media del ciclo", el punto de partida que el satélite convierte en PiT.
- **Escala maestra de 12 grados con límites fijos** (desde 0,05 %, doblando): permite el informe por grado típico de
  una validación IRB, y no cambia entre ejecuciones porque no se ajusta a los datos.
- **Anclar a una tasa de largo plazo** obligaría a elegir qué años y con qué pesos; en este proyecto esa elección
  corresponde al satélite.
- Puntos: 600 a odds 50:1, PDO 20; solo presentación.
- **Retador:** isotónica sobre un trozo reservado del desarrollo (decisión 34).

### 50. Aceptación: qué bloquea
**Descartado:** que solo bloquee la discriminación; todo descriptivo.
- **Bloquea:** un rojo en el test in-time (cualquier dimensión), un rojo de Gini o PSI en el OOT normal, o Gini < 60 %
  en el segmento al corriente.
- **Se documenta como evidencia, sin bloquear:** los rojos de calibración por año (crisis), los del OOT moratoria y
  los del OOT normal. Una PD de media del ciclo **debe** fallar en calibración por año: si no fallara, no haría falta
  el satélite.
- **Umbrales:** caída de Gini 5 / 10 pp, |O/E − 1| 20 / 50 %, PSI 0,10 / 0,25. Las bandas de PSI son las habituales
  en la industria; las de Gini y O/E son juicio experto, como las de la Fase 1.
- **Jeffreys solo informa:** el BCE lo usa en sus instrucciones de validación IRB, pero con millones de filas rechaza
  desviaciones sin importancia. Hosmer-Lemeshow no se usa por la misma razón.
- **Retador > campeón en más de 5 pp de Gini:** hallazgo que se investiga, no un cambio de campeón.

### 51. `strict`: se puntúa, no se reentrena
**Descartado:** reentrenar con `strict`; ignorarla.
- En el desarrollo, `main` y `strict` coinciden hasta 2013 y casi del todo hasta 2018: un modelo `strict` saldría
  prácticamente igual.
- La diferencia está en 2019-2021, el OOT. Puntuar `strict` con el modelo `main` muestra cómo una definición que cuenta
  la mora con ayuda dispara la tasa observada sin que la PD lo anticipe.

### 52. Modelo final congelado
**Descartado:** reestimar con 2002-2024 como modelo final.
- El OOT sigue describiendo al modelo que se usa, y la moratoria no entra en los coeficientes.
- La Fase 3 verá PD fuera de muestra en 2019-2025.
- **Trabajo futuro (pedido por el usuario):** reestimar con desarrollo + OOT, con las mismas variables y tramos, solo
  para medir la estabilidad de los coeficientes en el informe.

## Requisitos para fases siguientes

### 53. El satélite de la Fase 3 se estima sobre el O/E por trimestre
**Descartado:** estimarlo sobre la tasa de default bruta por trimestre.
- **Origen:** pedido por el usuario al confirmar la decisión 43.
- **El problema es el doble conteo.** `ltv_indexed` usa el HPI, así que la PD de la scorecard ya sube cuando caen los
  precios. Un satélite sobre la tasa bruta con el HPI como variable volvería a atribuir al HPI ese mismo efecto. En un
  escenario de la Fase 4, la caída de precios subiría la PD dos veces: por el LTV dentro de la scorecard y por el
  multiplicador del satélite. Las pérdidas del stress test quedarían sobreestimadas.
- **También evita confundir composición con ciclo.** La tasa bruta cambia si cambia la mezcla de la cartera (más FICO
  bajo, más préstamos en mora), y eso ya lo explica la scorecard.
- **Qué significa en la práctica:** `O/E(t) = defaults observados / Σ PD_scorecard` en cada trimestre, con la
  scorecard congelada (decisión 52). El satélite explica solo el ciclo que la PD no explica; el HPI puede entrar, pero
  como efecto adicional al del LTV. Un logit con `logit(PD_scorecard)` como *offset* es una forma equivalente.
- **Práctica habitual:** en los modelos satélite de stress test y de IFRS 9 es común modelizar el desplazamiento de
  la PD respecto a la del modelo de rating (en escala logit o como cociente), no la tasa bruta, precisamente para no
  repetir los efectos que ya llevan los factores de riesgo del modelo.
- **Lo que entrega la Fase 2:** `reports/pd_model/oe_by_quarter_{v}.csv` (agregado, con `disclosure`) y las PD fila a
  fila en `data/processed/pd_scores/` (SPEC_fase2 §8.2 y §12; test R07).
- **Comprobación prevista para la Fase 3:** con datos sintéticos donde el default depende solo del LTV indexado, el
  satélite sobre el O/E debe dar un coeficiente del HPI ≈ 0, y uno sobre la tasa bruta, no.
- **Coste:** el satélite depende de la scorecard congelada. Si la scorecard cambia, hay que volver a estimarlo.

## Decisiones al implementar el muestreo y el binning (§3-§4)

Tomadas con el usuario el 2026-12-21, al planificar la implementación.

### 54. `hash_bucket`, `period` y `split` se calculan al vuelo
**Descartado:** guardarlos como columnas de `data/processed/features/` (lo que decía SPEC_fase2 §2.6).
- Son una función determinista de `loan_id`, `snapshot_date` y configs/: guardarlos no ahorra nada y obliga a
  rehacer la tabla de variables (la etapa más cara) al cambiar de `sampling.mode` o de rangos.
- Con el cálculo al vuelo, `split` siempre corresponde a la configuración con la que se ejecuta. Si estuviera
  guardado, una tabla escrita en `dev` y un entrenamiento en `full` mezclarían muestras sin avisar.
- `pd/sampling.py` lo hace en SQL al leer, con el SHA-256 de DuckDB (test M01: igual que `hashlib`, también con
  caracteres no ASCII). `num_units_group` (1, 2, 3-4) se deriva igual.
- Sí se guardarán en `pd_scores` (§8.2), donde hacen falta para filtrar las métricas por muestra.

### 55. Mínimos de los tramos que no optimiza `optbinning`
**Descartado:** aplicarles el 5 % de las filas; no exigirles nada.
- El Missing y las categorías de las binarias no salen de la optimización, así que la librería no les aplica sus
  mínimos. Un tramo con 3 defaults tendría un WoE muy inestable.
- **Regla:** tramo propio si tiene ≥ `min_bin_n_event` (50) eventos y ≥ 10 préstamos distintos (la regla de las
  celdas pequeñas, para poder publicarlo). Al implementar se añadió ≥ 50 **no eventos**: el WoE es un cociente y los
  dos lados necesitan recuentos (en la práctica no limita nada).
- Si no los cumple: el **Missing** se une al tramo regular con el WoE más cercano al suyo (calculado con +0,5 en los
  recuentos solo para elegirlo) y el informe lo anota (al principio solo tomaba prestado su WoE; desde la decisión 63
  se fusiona y el WoE se recalcula); una **binaria** fusiona sus dos categorías (un tramo, IV 0,
  cae en F1).
- **Por qué no el 5 %:** lo que estabiliza un WoE son los eventos, no la fracción de filas. Con el 5 %, flags raros
  pero muy informativos (el forbearance) desaparecerían aunque tuvieran miles de eventos.
- **Ampliación a las categóricas (2026-12-22, propuesta del usuario).** La primera ejecución con datos reales en modo
  `dev` falló con `num_units_group, tramo 2, 3-4: menos del 5% de las filas`. Las viviendas de 2 a 4 unidades son
  menos del 5 % incluso juntas, pero suelen ser de inversión y pueden ser informativas. Con `optbinning`, la regla
  del 5 % actuaba tres veces sobre las categóricas: `cat_cutoff` (que juntó 2 y 3-4 en un grupo "others"), el
  prebinning (`min_prebin_size`, 5 % por defecto) y `min_bin_size`.
  - **Regla:** las categóricas ya no pasan por `optbinning`. Se parte de un grupo por categoría; mientras algún grupo
    no tenga los mínimos de arriba, el de menos eventos (desempate alfabético) se fusiona con el grupo de WoE más
    cercano (con +0,5 en los recuentos, solo para comparar). Si quedan más de `max_n_bins` grupos, se fusionan los
    dos de WoE más cercano. `binning_summary.md` anota las variables con categorías fusionadas.
  - **Por qué no basta con quitar `cat_cutoff`:** el prebinning de `optbinning` seguiría fusionando las categorías de
    menos del 5 %. Escribir la regla en el código es más corto que neutralizar tres parámetros, y cada fusión se
    puede explicar y probar.
  - **Qué se pierde:** nada relevante. Sin forma a priori, la optimización de `optbinning` solo fusiona categorías
    cuando una restricción lo obliga (fusionar nunca sube el IV), que es justo lo que hace la regla.
  - `cat_cutoff` desaparece de configs/; `min_bin_size` queda solo para los cortes de las numéricas.
  - **Las demás categóricas tenían el mismo riesgo:** `occupancy_status` (segunda residencia, unos pocos %),
    `property_type` (viviendas prefabricadas y cooperativas, ~1 % entre las dos) y `channel` (`T`, sin especificar,
    pocas filas). `loan_purpose` (compra, refinanciación con y sin cash-out) no debería tenerlo. Son proporciones
    aproximadas del SFLLD, por confirmar con un recuento agregado del train; con la regla nueva ninguna falla por
    tamaño, solo se fusionan si no llegan a los eventos. En el segmento en mora (1,3 % de las filas) las fusiones
    serán más frecuentes.
  - Tests: B09 (categoría con pocos eventos, fusionada con el WoE más cercano), categoría con < 5 % de las filas y
    eventos suficientes (conserva su tramo), orden de las fusiones y `max_n_bins`.

### 56. VIF informativo antes del forward
**Descartado:** eliminar variables por VIF antes del forward.
- El VIF depende del conjunto de variables. Antes del forward se calcula sobre todas las supervivientes de F1-F3,
  muchas de las cuales no entrarán en el modelo: eliminar por ese VIF quitaría variables por colinealidad con otras
  que luego no se eligen.
- Se publica el VIF de las supervivientes, como diagnóstico. **F4 sigue siendo una restricción**: en el forward se
  descarta la candidata que lleve algún VIF del modelo a ≥ 5 (decisión 44).

## Ajustes tras la primera ejecución en `dev` (2026-12-22)

El usuario revisó `filters_*.csv` de la primera ejecución con datos reales (modo `dev`) y vio que F2 eliminaba
variables por causas distintas. **Regla común: un PSI alto se trata según su causa, no según el IV de la variable.**
Ninguno de los tres ajustes se decidió mirando el IV; dos de las variables afectadas tenían IV alto y una lo tenía
moderado, y la regla habría sido la misma con cualquier IV. Las cifras son agregados de esa ejecución.

### 57. El PSI del DTI se calcula sin las filas de Relief Refinance
**Descartado:** dejar el tramo RR dentro del PSI; eximir al DTI de F2.
- **Causa del PSI (0,79):** el tramo de Relief Refinance pesa 0 antes de 2009 y ~30 % en 2010. Ese cambio es del
  programa (HARP y Relief Refinance empezaron en 2009), no del DTI: el DTI de las RR es nulo por construcción.
- **Coherente con la decisión 40:** esas filas ya se excluyen del ajuste de los cortes y reciben WoE 0; el efecto del
  programa lo lleva `is_relief_refinance`. Medir su peso como inestabilidad del DTI sería atribuirle algo que no mide.
- **Por qué no eximirlo:** el resto de la distribución del DTI sí debe vigilarse; si cambiara, F2 debe verlo.
- **Implementación:** `filters.psi_by_year` quita las filas de `neutral_flag` antes de calcular el PSI. Se aplica a
  cualquier variable con una regla neutra; hoy solo el DTI. Test S11.

### 58. `channel` se armoniza en Retail frente a TPO
**Descartado:** eximir al canal de F2; eliminarlo.
- **Causa del PSI (1,42 en 2007; IV 0,22):** la categoría T. Según la General User Guide del SFLLD (Release 48,
  octubre de 2026, p. 6), T es "Third Party Origination - Not Specified": el préstamo viene de terceros, pero el
  vendedor no dijo si fue Broker o Correspondent. También se usa cuando no consta ni Retail ni terceros. Las notas
  de versión solo registran que la definición se reescribió en la Release 19 (marzo de 2018, "alinear con las
  directrices del Single Security"). Ni la guía ni las notas dicen en qué años se usa T.
- **Evidencia (recuento agregado por cosecha y canal en la tabla interim, ejecutado por el usuario el 2026-12-22).**
  Solo se documentan rangos y proporciones; el recuento completo no está en el repositorio, porque tiene celdas con
  menos de 10 préstamos (B y C en 2001-2002):

  | Cosechas | T | B y C | Terceros (B + C + T) |
  |---|---|---|---|
  | 1999-2007 | 21.349-29.538 préstamos por cosecha | Casi nulos | 43-59 % (1999-2008) |
  | 2008 | Transición: conviven T, B y C | | |
  | 2009-2018 | 0 | B 3.713-8.022; C 12.357-18.649 por cosecha (2009-2025) | 33-43 % |
  | 2019-2025 | 0 | (igual) | 42-53 % |

  **T se usa hasta 2008 y desaparece desde 2009:** hasta 2008 los vendedores informaban "terceros" sin desglosar, y
  desde 2009 desglosan Broker y Correspondent. Es un cambio en cómo se informa el canal, no en cómo se originan los
  préstamos.
- **Por qué no `channel` sin agrupar:** su categoría T sería una variable de calendario encubierta (T = "originado
  antes de 2009"), que la decisión 39 prohíbe; de ahí su PSI. Con `channel_group`, la proporción de terceros varía de
  forma moderada y creíble (43-59 %, 33-43 % y 42-53 % por periodo), como cambia de verdad la mezcla de canales.
  `channel` pasa a `FORBIDDEN_PREDICTORS` (calendario encubierto), como los tipos y el importe (decisión 45).
- **Armonización:** `channel_group` = `retail` (R) o `tpo` (B, C y T); el código 9 sigue nulo (Missing). La
  distinción entre Broker y Correspondent depende de cómo informe cada vendedor, y T existe justo porque a veces no
  se informa; la de Retail frente a terceros sí es estable. Se deriva al leer, como `num_units_group` (decisión 54),
  y entra como binaria (decisión 55).
- **Coste:** se pierde la diferencia entre Broker y Correspondent, que la literatura suele ver como relevante (el
  Broker tiene menos incentivos a la calidad); antes de 2009 no se puede recuperar.
- **Limitación:** según la guía, T también se usa cuando no consta ningún canal. Algunos préstamos T anteriores a 2009
  podrían ser Retail sin informar y quedan en `tpo`; los datos no permiten separarlos.
- **Efecto sobre el IV (segmento `current`):** `channel` sin agrupar tenía un IV de 0,22 en `dev`; `channel_group` tiene
  0,04 en `dev` (la misma muestra) y 0,05 en el modo completo. **La mayor parte del poder de `channel` era el efecto
  cosecha:** T equivalía a "originado antes de 2009", las cosechas que vivieron la crisis. Era un IV alto por la razón
  equivocada: en el OOT no hay T nuevas y ese poder habría desaparecido.
  - **Matiz:** la caída incluye también lo que se pierde al no separar Broker de Correspondent. No se ha medido aparte.
- Tests: derivación en `test_pd_sampling.py`; `channel` como candidata da error en la configuración (S10).

### 59. `loan_age_months` y `upb_ratio`, exentas de F2 por composición
**Descartado:** eliminarlas por F2; redefinirlas.
- **Causa del PSI (1,72 y 0,56, los dos con el máximo en 2002):** la cartera de 2002-2004 es inmadura (antigüedad
  media de 17 meses en 2002-03, SPEC §4.7, frente a ~48 desde 2013). La definición de las variables es la misma todos
  los años: lo que cambia es cuántos préstamos hay en cada tramo. `upb_ratio` hereda el cambio porque el saldo
  amortizado sigue a la antigüedad.
- **Por qué no se armoniza ni se corrige la medida:** no hay nada que armonizar; la distribución realmente cambió.
  F2 está para detectar variables cuyo significado o relación con el riesgo cambia, y aquí no es el caso: la curva de
  seasoning es la misma.
- **Igual que `ltv_indexed`, pero sin ser obligatorias:** quedan exentas solo de F2, con el motivo escrito en configs/
  (`selection.psi_exempt`). Siguen sujetas a F1 y F3, su PSI se publica en `filters_*.csv` y `psi_by_year_*.csv` con
  la columna `f2_exempt` y un hallazgo en `binning_summary.md`, y el forward decide si entran.
- **Riesgo:** una variable de composición inestable puede ordenar distinto en el OOT si la cartera envejece; el PSI
  del score y el Gini por año (§7) lo vigilan.
- Test S12; la configuración exige un motivo no vacío para cada exención.

### Comprobación en modo completo: `orig_cltv` en `delinquent`
No es una decisión nueva, sino una prueba de que la regla común funciona.
- **En `dev`** (5 % de los préstamos), `orig_cltv` caía por F2 en el segmento en mora: PSI máximo de 0,31, en 2004.
- **En el modo completo** (25 %) pasa: 0,16 en 2004 y un máximo de 0,18, en 2002, por debajo de 0,25.
- **Causa: ruido muestral.** Con pocos préstamos en mora por año, la distribución por tramos de un año se aleja de la
  media por puro azar, y el PSI siempre suma esas diferencias, nunca las compensa. Queda algo de movimiento real (0,18 no
  es 0), pero lo que superaba el límite era ruido.
- **No se eximió, y eso confirma la regla.** En `dev` no había ninguna causa que justificara tratarla de otra forma: ni
  una medida contaminada (57), ni un cambio de definición (58), ni un cambio de composición identificado (59). Eximirla
  "porque su IV es aceptable" habría sido decidir mirando el IV, y además innecesario.
- **Consecuencia práctica:** `dev` sirve para comprobar que el código funciona. Qué variables pasan los filtros se
  decide con `full`.

## Decisiones al implementar el forward y las scorecards (§4.5 y §5.1)

Tomadas con el usuario el 2026-12-22, al planificar la implementación.

### 60. El signo y el VIF bloquean en el ajuste con el desarrollo completo
**Descartado:** bloquear también si fallan en la mayoría de los folds; bloquear si fallan en cualquier fold.
- **La duda:** §4.5 descartaba una candidata si "algún coeficiente" salía con el signo incorrecto o "algún VIF" llegaba
  a 5, sin decir en qué ajuste. En cada paso hay seis: uno por fold, con sus propios tramos, y el del desarrollo completo.
- **Por qué el completo:** es el modelo que se va a usar, con sus tramos definitivos. Los folds tempranos del segmento en
  mora tienen pocas filas, y un signo cambiado allí puede ser solo ruido.
- **La inestabilidad no queda sin vigilar:** `variable_selection_{segment}.csv` publica en cuántos folds sale algún signo
  incorrecto, y una variable que cambia de signo empeora el Gini fuera de tiempo, que es el criterio de entrada.
- **Coste:** un sexto ajuste por candidata, y puede entrar una variable inestable en algún periodo (visible en el CSV).

### 61. Una variable con un solo tramo en un fold es neutra en ese fold
**Descartado:** descartar la candidata si es constante en algún fold.
- **Cuándo pasa:** con pocos datos (fold de 2006) o si la relación va al revés que la forma obligatoria, `optbinning`
  fusiona todos los tramos. El WoE es constante y su coeficiente no se puede estimar.
- **Regla:** no entra en el logit de ese fold. Equivale a un coeficiente 0: el Gini de ese fold es el del modelo sin ella
  y no cuenta como signo incorrecto. Es lo que habría pasado en producción en esa fecha.
- **No es un regalo:** no mejorar en ese fold ya baja su Gini medio.
- El número de folds constantes se publica. **Coste:** puede entrar una variable apoyada solo en los folds tardíos.

### 62. Una variable no significativa es un hallazgo, no un motivo para quitarla
**Descartado:** quitar la de mayor p-valor y reajustar; parar con error.
- El modelo final publica el error estándar agrupado por préstamo, z, p-valor e intervalo al 95 %. Si p > 0,05, el
  informe lo señala y la variable se queda.
- **Por qué:** quitarla metería por detrás el criterio de p-valores que descartó la decisión 44 y cambiaría el modelo que
  eligió la validación cruzada.
- **Los p-valores posteriores a una selección son optimistas:** se calculan como si las variables se hubieran elegido
  antes de ver los datos. Sirven para describir la precisión del coeficiente, no como prueba estricta.
- **Coste:** un validador preguntará por esa variable; el hallazgo y el recorrido del forward son la respuesta.

### 63. El Missing sin los mínimos se fusiona con su tramo, también en el modelo
**Descartado:** que solo tome prestado el WoE (lo que hacía la decisión 55); fusionar solo en los ficheros publicados;
ocultar los tramos afectados en la scorecard publicada. Modifica la decisión 55 y el detalle 17.
- **Problema:** el Missing con pocos eventos compartía WoE con otro tramo, pero se publicaba aparte. Esa fila de menos de
  10 préstamos obligaba a ocultar también otro tramo entero para que no se pudiera despejar (`loan_purpose` C,
  `channel_group` tpo, `num_borrowers_group` 2+), con su WoE y sus puntos. La scorecard publicada quedaba incompleta.
- **Regla (propuesta del usuario):** se fusiona con el tramo cuyo WoE usaba. Comparten WoE y puntos, así que la tabla
  sigue siendo fiel al modelo, y la celda pequeña desaparece. La etiqueta lo dice: `retail, incluye Missing`.
- **Por qué hay que fusionar también en el modelo.** Si el WoE se calculara sin el Missing y se publicara junto a los
  recuentos fusionados, la celda se podría despejar: basta buscar qué recuentos sin nulos dan ese WoE. Con cifras
  inventadas (6 nulos y 0 defaults en un tramo de 1,7 millones de filas), un WoE con 6 decimales deja una única
  solución, 6 y 0. Calculado con los recuentos conjuntos, el WoE no dice nada que no esté ya en ellos.
- **Es la misma regla que las categóricas** (decisión 55), que ya recalculaban el WoE del grupo fusionado.
- **Detalles:** el tramo se elige como antes (WoE más cercano, con +0,5). Los cortes, la comparación con `optbinning` y la
  forma obligatoria se comprueban antes de fusionar; si la fusión rompiera la forma, se anota como hallazgo.
- **La supresión sigue detrás:** si después de fusionar queda una celda de menos de 10 préstamos, se aplica `mask_row`.
- **Dos ficheros por scorecard:** `reports/pd_model/scorecard_{segment}.json` (publicado, con la supresión que haga falta)
  y `models/scorecard_{segment}.json` (completo, fuera del repositorio), que leerá `pd.score`.
- **Efecto:** cambios muy pequeños en WoE, IV y PSI al volver a ejecutar.
- **Limitación: el historial de git.** El commit `e75e6ea` contiene los CSV anteriores a la fusión. Restando sus recuentos
  de los nuevos se despejarían cinco celdas: el Missing de `num_units_group` y de `num_borrowers_group` en los dos
  segmentos y el de `channel_group` en `current`. **El repositorio es privado, así que hoy no están expuestas: el riesgo
  existiría solo si se hiciera público con el historial actual.** Son recuentos de "dato no informado", sin
  identificadores ni atributos del préstamo. Antes de publicarlo hay que decidir entre mantener el historial, con esta
  limitación documentada, o publicarlo con el historial aplastado (SPEC_fase2 §11.11).
  - **Corrección (2026-12-27): el repositorio es público.** Se comprobó en GitHub al preparar el cierre de la fase; lo escrito arriba
    era falso. **Las cinco celdas se pueden despejar hoy** con el historial. Se decide **mantenerlo**, con esta limitación:
    - Son recuentos de "dato no informado", sin identificadores ni atributos de los préstamos.
    - Reescribirlo cambiaría los hashes y rompería la prueba de fecha de los prerregistros (por ejemplo, `f70e748`). Tampoco garantiza
      que GitHub deje de servir los commits antiguos.
    - Coste: se incumple en esas cinco celdas la regla de supresión del propio proyecto (SPEC §5.3).

## Lectura de los resultados en modo completo (2026-12-22)

No son decisiones nuevas ni cambian el modelo: registran qué enseñan los resultados del forward y qué consecuencias
tienen. Cifras de `reports/pd_model/scorecard_summary.md` y `variable_selection_{segment}.csv`; las de `dev`, de la
misma ejecución con `--mode dev` (carpeta local, no publicada). "pp" son puntos de Gini medio en los cinco folds.

### `dev` frente a `full`: el forward elige de más con muestras pequeñas

| Segmento | `dev` (5 % de los préstamos) | `full` (25 %) |
|---|---|---|
| `current` | 6: `ltv_indexed`, `classic_fico`, `num_borrowers_group`, `orig_dti`, `sato`, `orig_loan_term` | 4: las cuatro primeras, en el mismo orden |
| `delinquent` | 4: `ltv_indexed`, `delinquency_months`, `loan_age_months`, `months_delinquent_12m` | 3: `ltv_indexed`, `delinquency_months`, `orig_dti` |

- **Qué pasa: sesgo de selección.** En cada paso gana la candidata con la mayor mejora **medida**, que es la mejora real más
  un ruido. Al quedarse con el máximo entre unas diez candidatas se tiende a elegir la que tuvo suerte (*winner's curse*), y
  su mejora sale inflada. Cuanto menor es la muestra, mayor es el ruido y más variables superan los 0,5 pp por azar.
- **Las mejoras que no se sostienen:**

  | Variable | Segmento | Mejora en `dev` | Mejora en `full` |
  |---|---|---|---|
  | `sato` | `current` | 0,80 (entra) | 0,34 |
  | `orig_loan_term` | `current` | 0,51 (entra) | 0,12 |
  | `loan_age_months` | `delinquent` | 2,23 (entra) | 0,10 en el último paso; 0,50 en el mismo paso que en `dev` |
  | `months_delinquent_12m` | `delinquent` | 0,50 (entra) | −0,91 |

  `sato` se comparó en los dos modos con las mismas cuatro variables ya dentro. `loan_age_months`, no: en `full` entró antes
  `orig_dti`. En el paso comparable (con `ltv_indexed` y `delinquency_months` dentro) pasa de 2,23 a 0,50.
- **`months_delinquent_12m` entraba en `dev` solo por el fold de 2006.** Allí `delinquency_months` tenía un único tramo y era
  neutra (decisión 61), y `months_delinquent_12m` ocupó su lugar: +9,6 pp en 2006 y peor en los otros cuatro folds (−5,6 en
  2009). La media quedó en 0,501, justo por encima del límite. En `full` hay datos para partir `delinquency_months` también
  en 2006, y `months_delinquent_12m` no entra **sin haber cambiado ninguna regla**. Es el coste que ya preveía la decisión
  61, y lo resolvió la muestra, no una excepción.
- **El ruido actúa en los dos sentidos:** en `delinquent`, `orig_dti` restaba 0,99 pp en `dev` y en `full` entra con 0,65.
  Una muestra pequeña también esconde variables útiles.
- **`full` reduce el ruido, no lo elimina.** `orig_dti` (0,65) entró en `delinquent` por delante de `loan_age_months`
  (0,50) por solo 0,14 pp. Es la elección menos firme de las dos scorecards.
- **Conclusión: las decisiones se toman con `full`.** `dev` sirve para comprobar que el código funciona, igual que se vio con
  `orig_cltv` en los filtros.

### Ninguna scorecard incluye la antigüedad

- **Hecho:** `loan_age_months` pasó los filtros en los dos segmentos (IV 0,05), pero no entró en ninguna. En `current`
  empeora el Gini medio en todos los pasos (entre −0,57 y −1,04 pp); en `delinquent` aporta 0,10 pp en el último. No aporta
  orden fuera de tiempo por encima de las demás; eso no significa que el seasoning no exista (`reports/eda/seasoning_curves`).
- **Consecuencia:** en `current`, FICO, DTI y número de prestatarios son fijos desde la firma. Lo único que cambia con el
  tiempo es `ltv_indexed`, por la amortización y por el precio de la vivienda. **El envejecimiento solo actúa a través de
  `ltv_indexed`:** con precios constantes, la PD de un préstamo al corriente solo puede bajar, sin la subida de los
  primeros años. En `delinquent` también cambia `delinquency_months`, pero mide la mora, no la edad.
- **Para la Fase 3:** el O/E por trimestre puede recoger seasoning. La cartera madura a la vez que avanza el ciclo (17 meses
  de antigüedad media en 2002-03, unos 48 desde 2013), así que el satélite podría atribuir a la macro lo que es edad. Hay
  que mirar el O/E por antigüedad antes de estimarlo y, si hay patrón, controlarlo. En `dev` lo hay: decisión 67.
- **Para la Fase 4:** en una proyección a varios años, la curva de PD de un préstamo no tendrá forma de pico. Con una
  cartera cerrada el efecto es menor cuanto más madura sea; con originación nueva simulada, el nivel de los primeros años
  sería poco fiable.

### El Gini baja con los años: impagos sistemáticos frente a idiosincráticos

| Gini por fold (%) | 2006 | 2009 | 2012 | 2015 | 2018 |
|---|---|---|---|---|---|
| Scorecard `current` | 62,6 | 56,9 | 56,6 | 49,5 | 44,5 |
| Scorecard `delinquent` | 45,1 | 44,2 | 43,3 | 37,9 | 35,3 |
| Solo `ltv_indexed`, `current` | 36,0 | 45,7 | 40,8 | 25,5 | 13,3 |
| Solo `ltv_indexed`, `delinquent` | 14,7 | 23,5 | 18,0 | 5,7 | 4,7 |

- **No es falta de datos:** la ventana es expansiva, así que el fold de 2018 es el que más datos de entrenamiento tiene y el
  de 2006 el que menos. El Gini baja a pesar de ello.
- **Interpretación.** En la crisis los impagos fueron en buena parte **sistemáticos**: una causa común (caída de precios y
  desempleo) golpeó más a perfiles reconocibles, con LTV alto y FICO bajo, y eso es lo que la scorecard sabe ordenar. En una
  economía en expansión pesan más los **idiosincráticos** (enfermedad, divorcio, un despido concreto), que las
  características del préstamo no anticipan. Quedan menos defaults y se parecen más a la cartera sana.
- **`ltv_indexed` pierde fuerza:** en `current`, su Gini en solitario cae de 45,7 en 2009 a 13,3 en 2018.
  **Causa posible, NO comprobada:** al recuperarse los precios quedaron pocos préstamos con LTV alto, y una variable casi
  igual para todos no puede ordenar. Se comprobaría con la distribución y la tasa por tramo de `ltv_indexed` y año.
- **Lo que tampoco está separado:** el endurecimiento de la concesión tras 2008 (una cartera más homogénea se ordena peor) y
  el FICO de origen, que envejece. Son explicaciones compatibles con la anterior.
- **Consecuencia para la validación:** el OOT se parece más a 2018 que a la media, así que cabe esperar un Gini más cercano a
  44 % que a 54 %. La condición A3 (Gini ≥ 60 % en `current`, decisión 50) está por encima de todos los folds menos el de
  2006. Es un aviso, no un incumplimiento: A3 se mide en el test in-time y en el OOT normal, no en la CV (decisión 64).
- **Consecuencia para la Fase 4:** que `ltv_indexed` ordene poco en 2018 no significa que su efecto haya desaparecido. Si un
  escenario baja los precios, los préstamos vuelven a los tramos altos, donde su coeficiente se estimó con la crisis.

### El `Missing` de `ltv_indexed` es, en la práctica, "territorio sin índice"

Consulta agregada `scripts/ltv_missing_by_state.py`, sobre el train de `current` en `full`. Aquí solo se copian las
proporciones: la tabla tiene celdas pequeñas.

- **Quiénes son:** el **88 %** de las filas es de Puerto Rico y el **9,5 %**, de Guam. El resto son casos sueltos, de menos de
  10 préstamos cada uno. En total, el 0,37 % de las filas del segmento.
- **Qué significa:** el tramo no recoge "dato ausente", sino "territorio sin índice en los ficheros de FHFA que usa el
  proyecto" (SPEC_fase2 §2.3). El nulo es estructural y tiene una causa conocida, como el DTI de las Relief Refinance.
- **Tasa:** 1,16 % frente al 0,71 % del segmento. El WoE del tramo (−0,49) mide el riesgo medio de esos territorios en
  2002-2018, **no un efecto del LTV**: no se puede leer como si tuvieran un LTV alto.
- **Consecuencia: no responden a los escenarios de precios.** Aunque el HPI caiga, siguen en `Missing`, con los mismos
  puntos. En `current` es más grave, porque las otras tres variables son fijas desde la firma: su PD es **constante** en el
  tiempo y en cualquier escenario. En `delinquent` solo la mueve `delinquency_months`.
- **Para las Fases 3 y 4:** hay que decidir su tratamiento allí (`docs/contexto_fase3.md`). Pesan poco en el total, pero en
  un satélite por estado Puerto Rico sería una serie propia, y en la Fase 4 su pérdida saldría infraestimada en un
  escenario de caída de precios.
- **Límite:** la composición por territorio se ha mirado en `current`. En `delinquent` la causa del nulo es la misma, pero sus
  proporciones no se registran aquí.

## Decisiones al implementar la validación (§6 y §7)

Tomadas con el usuario el 2026-12-22, **antes de abrir el test in-time y el OOT**.

### 64. A3 se mantiene en el 60 %, y un rechazo es un resultado
**Descartado:** bajar el umbral al ver la CV; devolver un código de error cuando el modelo se rechaza.
- **Dónde se mide A3:** Gini de `current` en el **test in-time** y en el **OOT normal**. Basta fallar en uno. La CV no
  cuenta para el veredicto: su 54,0 % de media es un aviso.
- **Por qué no se baja:** el 60 % se fijó antes de ver resultados (decisión 50). Bajarlo ahora sería ajustar el criterio al
  resultado, y un criterio que siempre se cumple no valida nada.
- **Código 0 para cualquier rechazo (A1, A2 o A3), siempre que se publique el informe.** El programa ha hecho su trabajo:
  medir. Un código distinto de 0 significa "no hay resultado" y pararía cualquier proceso que encadene comandos. Antes la
  spec devolvía 3. El veredicto va en `validation_report.md`, en `verdict.csv` y en la terminal.
- **Junto a A3 se publica el Gini con su intervalo al 95 %**, para ver si la distancia al 60 % es clara. Decide el valor
  puntual: usar el intervalo en la regla sería otra forma de mover el umbral.
- **Plan de análisis si falla A3, escrito antes de ver el resultado.** El LightGBM se compara con la scorecard en las
  mismas muestras, con el bootstrap de la diferencia:
  - la supera en más de 5 pp (umbral de §7.3): el límite está en la **forma del modelo** (interacciones, tramos,
    segmentación); se investiga con SHAP;
  - la diferencia no se distingue de 0: apunta a la **información disponible** en el SFLLD; otro modelo con los mismos datos
    no lo arreglaría;
  - entre medias: las dos cosas en parte, y se informa sin forzar una conclusión.
- **Coste:** la Fase 2 puede cerrarse con un modelo rechazado y documentado (SPEC_fase2 §11.10).

### 65. El modo `dev` no abre el test in-time ni el OOT
**Descartado:** que `dev` calcule todo con menos préstamos.
- **Por qué:** los buckets de test de `dev` son parte de los de `full`, y el OOT es el mismo. Mirarlos mientras se depura
  permite, sin querer, ajustar el código o el modelo a su resultado. Una prueba solo es limpia la primera vez.
- **`dev`:** train y los 14 folds de la CV, con las scorecards de `models/dev/`. El informe dice "sin veredicto".
- **`full`:** además, test in-time, OOT, overlay y `strict`. Exige el **modelo definitivo**: el JSON completo de `models/`
  tiene que ser el mismo que el publicado en `reports/pd_model/`. Si no, código 2 y no se abre nada.
- **Coste:** la parte del test y del OOT solo se ha probado con datos sintéticos antes de la ejecución buena.

### 66. Error estándar del Gini por préstamos y O/E por antigüedad
**Descartado:** remuestrear filas; jackknife por `hash_bucket`; que el error influya en el veredicto.
- **Bootstrap agrupado por préstamo:** cada réplica extrae préstamos con reemplazo, y cada uno entra con todas sus filas. Es
  coherente con los errores agrupados de la scorecard (decisión 47). Remuestrear filas trataría como independientes los
  snapshots de un mismo préstamo y daría un error demasiado pequeño.
- **1.000 réplicas, semilla 42.** El intervalo al 95 % son los percentiles 2,5 y 97,5: con 200 réplicas cada cola se
  apoyaría en unas 5; con 1.000, en unas 25.
- **La misma extracción vale para todas las muestras.** Un préstamo puede estar en el train y en el OOT, así que sus Gini
  no son independientes. Con pesos comunes, el error de la **caída** frente al train ya tiene en cuenta esa relación.
- **Qué no mide:** el modelo está fijo. No incluye la incertidumbre de haber elegido y estimado las variables.
- **O/E por año de antigüedad:** ninguna scorecard incluye la edad del préstamo. Si el O/E cambia con ella, el satélite de
  la Fase 3 podría atribuir a la macro lo que es seasoning. **Límite:** edad y calendario van juntos (una edad pesa más en
  unos años que en otros), así que un patrón es un indicio, no una prueba.

### 67. El seasoning se trata en el satélite, no en la scorecard
**Descartado:** añadir `loan_age_months` a la scorecard de `current`; un factor de ajuste por edad sobre la PD de la Fase 2.

Decidido con el usuario el 2026-12-22, tras ver el informe de `dev` y **antes de abrir el test in-time y el OOT**.

- **Hallazgo** (`calibration_by_age.csv` de `dev`, train; carpeta local, no publicada):

  | Año de antigüedad | 0 | 1 | 2 y siguientes |
  |---|---|---|---|
  | O/E `current` | 0,55 | 0,96 | 1,15-1,35 |
  | O/E `delinquent` | 0,93 | 1,05 | 0,96-1,06 (1,15 en 10+, con 140 defaults) |

- **Lectura:** en `current`, la PD casi duplica la tasa observada en el primer año y se queda corta desde el tercero. En
  `delinquent` es plano: una vez en mora, lo que cuenta es la mora, no la edad.
- **Por qué no lo corrige el total:** un logit con constante hace que el O/E del train sea 1 en conjunto. Lo que sobra en el
  primer año se compensa con lo que falta después, y el O/E global no lo enseña.
- **Orden y nivel son cosas distintas.** La antigüedad no mejora el orden: en `current`, añadirla baja el Gini medio de la CV
  en todos los pasos del forward. Pero sí sesga el nivel. El forward elige por Gini, así que no podía detectarlo.
- **Por qué no se toca la scorecard:** el proceso de selección se fijó antes de ver los resultados (decisiones 43, 44 y 60).
  Meter ahora una variable que ese proceso rechazó sería elegir el modelo mirando el resultado.
- **Qué se hará:** controlar la **composición por antigüedad** en el satélite de la Fase 3, con un planteamiento
  edad-periodo-cohorte (SPEC_fase2 §12). Así, el cambio de O/E por una cartera que madura no se atribuye a la macro.
- **Límites:**
  - Las cifras son de la scorecard de `dev`, que tiene seis variables y no las cuatro de la definitiva. **Confirmado después con
    `full`** (0,57 en el train y 0,61 en el test in-time, año 0): "Lectura de la validación en modo completo".
  - Edad, periodo y cosecha van juntos: parte del 0,55 puede venir de qué años y cosechas aportan préstamos jóvenes. Es un
    indicio de seasoning, no su medida.
- **Coste:** hasta la Fase 3, la PD de un préstamo al corriente no es fiable **por edad**. Le sobra a una cartera recién
  originada y le falta a una madura.

### Detalles fijados al programar la validación
- **Los folds no llevan PSI.** Cada fold tiene otros tramos y coeficientes; comparar sus grados con los del train final
  mezclaría el cambio de cartera con el cambio de modelo. Con datos sintéticos salían PSI de más de 7 sin que la cartera
  hubiera cambiado.
- **El veredicto oculta el O/E de los grados con celdas pequeñas** y publica solo si cumplen: con las filas y la PD media, el
  O/E permitiría despejar los defaults ocultos.

## Lectura de la validación en modo completo (2026-12-22)

**Veredicto: RECHAZADO (A2 y A3); A1 cumple.** Se ejecutó una vez, con el modelo publicado. Esta sección interpreta el
resultado; **no cambia el veredicto, la ventana del OOT ni ningún umbral**. Cifras de `reports/pd_model/` (`metrics.csv`,
`verdict.csv`, `csi.csv`, `overlay.csv`, `calibration_by_age.csv`, `strict_vs_main.csv`).

### A1 cumple con claridad: no hay sobreajuste

- Las 34 comprobaciones salen bien. En `current`, el Gini es del 61,6 % en el test in-time y del 62,1 % en el train; en
  `delinquent`, 45,0 % y 43,3 %. El O/E es 1,01 y 0,98, y el PSI, prácticamente 0.
- **Qué demuestra:** el modelo vale igual para préstamos que no vio. Lo que falla después no es memorización, es la época.
- **Qué no demuestra:** el test in-time comparte los años 2002-2018 con el train. No dice nada sobre el futuro; para eso está
  el OOT.

### A3 falla de forma robusta: `current` ordena peor en años tranquilos

| Gini de `current` (%) | Valor |
|---|---|
| Test in-time | 61,6 [60,7, 62,6] |
| OOT normal | 52,4 [51,0, 53,8] |
| OOT, por año: 2021 / 2022 / 2023 / 2024 / 2025 | 41,1 / 46,6 / 53,2 / 54,2 / 55,9 |
| CV, 2013-2018 | entre 44,5 y 51,7 |

- **No depende de la cola de la moratoria:** 2023-2025 tampoco llega. El extremo superior del intervalo de 2025, el mejor año,
  es 58,2 %. (El dato de 2021 incluye 2021-03, que es de la moratoria.)
- **Encaja con los años tranquilos de la CV,** e incluso los mejora algo. Es coherente con la interpretación ya registrada:
  en periodos benignos pesan más los impagos **idiosincráticos**, que las características del préstamo no anticipan.
- **Por qué el test in-time sí llega:** mezcla crisis y calma, y ordenar entre años distintos es más fácil que dentro de uno.
- **Qué lo dirime:** el LightGBM, con el plan de la decisión 64, escrito antes de ver esto. **Límite:** separa si falta forma
  del modelo o información. No prueba que los impagos sean idiosincráticos: una cartera más homogénea, por la concesión más
  estricta desde 2008, daría el mismo resultado.

### A2 falla por el PSI de `delinquent`, sobre todo por 2021-2022

| `delinquent` | 2021 (*) | 2022 | 2023 | 2024 | 2025 | OOT normal |
|---|---|---|---|---|---|---|
| PSI | 1,507 | 0,611 | 0,249 | 0,118 | 0,083 | 0,356 |
| PD media (%) | 50,4 | 35,7 | 31,3 | 29,9 | 30,1 | 35,9 |
| Gini (%) | 18,0 | 33,4 | 46,7 | 45,8 | 43,6 | 35,7 |

(*) Año natural completo: incluye 2021-03, que pertenece al OOT moratoria. El OOT normal empieza en 2021-06.

- **Lectura:** el PSI baja cada año, y desde 2023 ninguno es rojo (2023 se queda justo en el límite). El Gini vuelve al nivel
  del train. 2021 (desde junio) y 2022 suman el 44 % de las filas en mora del OOT normal. Coincide con la cola de las
  moratorias.
- **Hipótesis (confirmada después, con matices: ver "Resultado de la consulta"):** el PSI rojo viene de préstamos que pasaron por una ayuda. Con ella pueden acumular meses de
  mora sin contar como default en `main`, y eso los lleva a grados peores.
  - **A favor:** en 2021 la PD media es más alta que en el train (50,4 % frente al 32,6 %), que es la dirección esperada. En
    2021-06, la PD media de toda la cartera es del 1,63 % en `main` y del 0,58 % en `strict`, que excluye esos préstamos.
  - **En contra de la versión simple:** el forbearance activo no basta en 2022. Toda la cartera tiene ese año 2.768 filas en
    forbearance (`reports/eda/forbearance_effect.csv`) y hay 11.426 en mora: **como mucho** un 24 %. Para que la hipótesis se
    sostenga tienen que pesar también los préstamos que **ya salieron** de la ayuda.
  - **Explicación rival:** la variable con más CSI en el OOT normal es `ltv_indexed` (0,759), por delante de `orig_dti` (0,390)
    y `delinquency_months` (0,180). La subida de los precios de la vivienda también movió la distribución, en sentido
    contrario: hacia grados mejores.
- **Consulta:** `scripts/forbearance_in_delinquent_oot.py` (agregada y con supresión). Da, por año del OOT normal, el
  porcentaje en ayuda, eximido antes o resto, y cuántos tienen 2 o más meses de mora (19,0 % en el train).
- **Cómo se leerá, fijado antes de ejecutarla:**
  - *la apoya:* ayuda y eximidos pesan mucho en 2021-2022 y bajan a la vez que el PSI; la mora de 2+ meses se concentra en
    ellos, y el resto se parece al train;
  - *la debilita:* pesan poco, o el resto también se aleja del train en 2021-2022.
- **En los dos casos el veredicto es el mismo.** Una causa conocida explica el fallo, no lo borra: el modelo se encontró con
  una cartera que no sabe tratar.

#### Resultado de la consulta (2026-12-22): hipótesis confirmada, con un alcance limitado

Ejecutada por el usuario. Las filas de cada año coinciden con las publicadas. **No cambia el veredicto.**

| `delinquent`, OOT normal | 2021 (desde junio) | 2022 | 2023 | 2024 | 2025 | Train |
|---|---|---|---|---|---|---|
| Filas con ayuda, activa o pasada (%) | 72 | 44 | 28 | 20 | 19 | |
| Filas con mora 2+ (%) | 67,8 | 40,0 | 27,0 | 21,9 | 21,8 | 19,0 |
| PSI publicado | 1,507 (*) | 0,611 | 0,249 | 0,118 | 0,083 | |

(*) Incluye 2021-03, que es de la moratoria.

- **Se cumple el criterio fijado antes:** las ayudas pesan mucho en 2021-2022 y bajan a la vez que el PSI. En las filas en ayuda, el
  82-92 % figura con mora 2+; en el resto, entre el 10,7 % y el 14,3 %.
- **Mecanismo:** durante el forbearance el contador de mora sigue subiendo. Eso infla `delinquency_months`, la variable con más
  recorrido de la scorecard (54 puntos entre 1 y 2+ meses, frente a 38 de `ltv_indexed`). Todas las filas con mora 2+ caen en el
  grado 12: son el 37,9 % del OOT normal, frente al 19,0 % del train.
- **Por qué sobreestima:** la ayuda protege del default, pero la PD solo ve la mora. En el grado 12, el O/E del OOT normal es 0,61. La
  protección se midió en el OOT moratoria (O/E de 0,14 en ayuda); la consulta no mide defaults por grupo en el OOT normal.
- **Es concept drift:** la variable cambia de significado. Con ayuda, "2 meses de mora" ya no indica el mismo riesgo. A la vez cambia
  la composición de la cartera, que es lo que mide el PSI.

**Cuánto del PSI explica.** El PSI se separa de forma exacta en dos partes: el cambio entre mora 1 y mora 2+, y el cambio de grado
dentro de cada grupo. Calculado con `calibration_by_grade.csv` y los porcentajes de la tabla:

| | OOT normal | 2022 | 2023 |
|---|---|---|---|
| Mora 1 frente a 2+ (la vía de las ayudas) | 0,180 | 0,22 | 0,04 |
| Resto: préstamos con 1 mes de mora que cambian de grado | 0,176 | 0,39 | 0,21 |
| PSI | 0,356 | 0,611 | 0,249 |

- **Las ayudas explican la mitad del PSI del OOT normal.** Ninguna de las dos partes llega por sí sola al rojo (0,25); juntas, sí.
- **La otra mitad va en sentido contrario:** el grado 11 pasa del 25,4 % al 7,3 % de las filas, porque los préstamos con un mes de
  mora bajan al grado 10. Encaja con la explicación rival, la subida de los precios de la vivienda (`ltv_indexed`, CSI de 0,759).
  Que sea el LTV y no el DTI es una inferencia: no se ha separado.
- **Consecuencia:** corregir solo la lectura de la mora no habría bastado para dejar el PSI en verde.

**Matices**
- En 2024-2025 sigue habiendo un 19-20 % de filas con ayuda: programas posteriores a la COVID y desastres. No es solo una cola que
  se agota.
- En el resto, la mora 2+ es **menor** que en el train, no parecida. **Hipótesis, NO comprobada:** selección; quien empeora entra en un
  programa de ayuda y sale de ese grupo.

**Para la decisión de cierre:** `delinquency_months` debería leerse junto con el estado de ayuda. En la Fase 3, ver
`docs/contexto_fase3.md`, entrada 3.

### Overlay: el forbearance actúa en sentidos opuestos

| O/E del OOT moratoria | En forbearance | Sin forbearance |
|---|---|---|
| `current` | 1,77 (88 defaults) | 0,39 |
| `delinquent` | 0,14 (2.805 defaults) | 0,42 |

- **En `delinquent` protege:** la mora está pactada y el mes no cuenta como default. La PD, que solo ve la mora, sobra.
- **En `current` avisa:** pedir ayuda estando al corriente indica dificultades que FICO, DTI y LTV no recogen. Son solo 88
  defaults en 6.903 filas, así que el 1,77 es una cifra imprecisa.
- **Un overlay único se equivocaría:** el del total (0,15) es casi todo `delinquent` y bajaría la PD de los que están al
  corriente, justo al revés. Tiene que ir por segmento.
- **El 0,39-0,42 sin forbearance es el efecto del periodo,** parecido en los dos segmentos. No es solo macro: incluye a los
  préstamos que entraron en una ayuda **después** del snapshot, cuya mora tampoco cuenta como default en `main`.
- **Para la Fase 3, no contar el periodo dos veces:** el O/E en forbearance ya lo lleva dentro. Lo propio del forbearance es
  el cociente entre las dos columnas: 4,5 en `current` y 0,34 en `delinquent`.

### El seasoning se confirma con el modelo definitivo

| O/E de `current` por año de antigüedad | 0 | 1 | 2-9 | 10+ |
|---|---|---|---|---|
| Train | 0,57 | 0,94 | 1,14-1,30 | 1,54 |
| Test in-time | 0,61 | 0,97 | 1,16-1,34 | 1,35 |
| OOT normal | 0,50 | 0,71 | 0,71-0,93 | 1,10 |

- **Confirmado:** el patrón de `dev` aparece con las cuatro variables definitivas y en préstamos no vistos. La decisión 67
  sigue igual: se trata en el satélite.
- **En el OOT normal todo el nivel es más bajo** (O/E total de 0,71), y la subida con la edad llega más tarde: los años 1 a 3
  están en 0,71-0,74. Son cosechas de 2017 a 2024, así que edad, periodo y cosecha vuelven a estar mezclados.
- **En `delinquent` es casi plano en el desarrollo** (0,88-1,09 en el train), pero no en el OOT normal: baja de 0,76 en el año 0
  a cerca de 0,60 desde el 3. La Fase 3 no debe dar por hecho que este segmento no necesita control.

### Qué queda pendiente

1. ~~Ejecutar la consulta de 2021-2022 y anotar el resultado aquí.~~ Hecho: "Resultado de la consulta".
2. ~~El LightGBM, con el plan de la decisión 64, concretado en las decisiones 68-72.~~ Hecho: "Lectura del retador en modo completo".
3. ~~Con los dos resultados, una **decisión nueva** (incluido cómo leer la mora junto con el estado de ayuda) sobre qué hacer con el modelo
   rechazado antes de cerrar la fase (SPEC_fase2 §11.10).~~ Hecho: decisión 73.

## Prerregistro del retador LightGBM (§5.2 y §7.6)

Decisiones tomadas con el usuario el 2026-12-22, **antes de instalar LightGBM, de escribir su código y de entrenar nada**. El
commit de esta sección lo acredita.

**Qué se sabía al escribirlo.** El test in-time y el OOT ya se abrieron para las scorecards, y sus resultados están en la sección
anterior. No son muestras vírgenes. Lo que se garantiza es otra cosa: **ninguna elección del retador (variables, rejilla, número
de árboles, calibración) se basa en ellas**, y la regla de lectura se fija aquí. El resultado de la consulta sobre las ayudas en
`delinquent` llegó con esta sección ya escrita y antes de su commit; no ha cambiado nada en ella.

### 68. Variantes del retador, por segmento
**Descartado:** un LightGBM único para los dos segmentos (decisión 48); quitar el historial de mora también de B.

| Variante | Segmentos | Variables | Pregunta |
|---|---|---|---|
| A | los dos | Las de la scorecard (4 y 3) | ¿Gana otra forma con la misma información? |
| C | `current` | Las 24 candidatas menos `max_delinquency_12m` y `months_delinquent_12m` | ¿Cuánto aporta el resto de variables? |
| B | los dos | Las 24 candidatas de SPEC_fase2 §4.2 | ¿Cuánto da toda la información admisible? |

- **Por qué por segmento:** A3 falla en `current`. Con un modelo por segmento, el retador y la scorecard se ajustan y se miden con
  las mismas filas. **Coste:** ya no se prueba si la segmentación era acertada, que era el motivo del modelo único.
- **Reparto de la ventaja de B** (S es la scorecard). En `current`:

  ```
  B − S  =  (A − S)  +  (C − A)                  +  (B − C)
            forma       selección sin historial     historial de mora
  ```

  En `delinquent`: `(A − S) + (B − A)`. La suma es exacta, pero cada sumando depende del orden en que se añaden las variables: es
  "lo que aporta por encima de lo anterior", no un efecto aislado.
- **A recibe también `is_relief_refinance`.** La scorecard distingue el DTI nulo de una Relief Refinance (WoE 0, decisión 40) del
  DTI nulo normal (`Missing`). En bruto, los dos son un nulo. Sin el indicador, A tendría menos información que la scorecard y la
  comparación no sería limpia. La scorecard ya lo usa como regla, no como variable con coeficiente propio.
- **B no usa F1-F3** (la spec lo limitaba a las que pasan F1-F2): esos filtros son parte de lo que se quiere medir. Sí respeta
  `FORBIDDEN_PREDICTORS`.

### 69. Sin monotonía, rejilla por Gini en CV y sin early stopping
**Descartado:** restricciones monótonas (decisión 48); los dos modelos, libre y monótono; early stopping con el test de los folds.
- **Sin restricciones monótonas.** Es la prueba más exigente de la forma: si ni un modelo libre gana, la forma no es el límite. Con
  restricciones, un empate dejaría la duda de si limitaba la propia monotonía. **Coste:** puede aprender ruido o patrones sin
  sentido económico y empeorar en el OOT. No importa que sea poco defendible: es un diagnóstico y no va a sustituir al campeón.
- **Rejilla**, elegida por el Gini medio en los 5 `cv_selection_years`, el mismo criterio que el forward:

  | | `current` | `delinquent` |
  |---|---|---|
  | `num_leaves` | 7, 31 | 4, 15 |
  | `min_data_in_leaf` | 1.000, 5.000 | 100, 500 |
  | Árboles | 50, 100, 200, 400, 800, 1.600 | igual |

- **Distinta por segmento:** hojas de 1.000-5.000 filas no sirven en `delinquent`, cuyo train completo tiene 48.293 filas y el del
  fold de 2006, unos pocos miles.
- **El número de árboles es un hiperparámetro más.** Cada combinación se ajusta una vez con 1.600 árboles y se puntúa con los
  primeros 50, 100, etc. El early stopping obligaría a separar otro trozo del train, también con 12 meses de margen, y usar el test
  del fold lo contaminaría.
- **Hasta 1.600 árboles** (pedido por el usuario): un retador corto de capacidad sesgaría la lectura hacia "información".
- **`learning_rate` fijo en 0,05:** se compensa con el número de árboles, así que variarlo casi repetiría combinaciones.
- **Empates:** el modelo más simple (menos hojas, más filas por hoja, menos árboles).
- **Extremos de la rejilla.** Todo hiperparámetro que gane en un borde de su rango, por arriba o por abajo, se anota como hallazgo. La
  rejilla **no se amplía** después de ver el resultado.
  - Con solo dos valores, `num_leaves` y `min_data_in_leaf` caen siempre en un borde. Por eso se publica también cuánto Gini medio de
    CV gana el valor elegido al contiguo, con los otros dos hiperparámetros fijos: 0,02 pp y 1 pp no significan lo mismo.
  - **Límites de capacidad:** 1.600 árboles, el mayor `num_leaves` (31 y 15) y el menor `min_data_in_leaf` (1.000 y 100). Son los que
    cuentan para la reserva de la decisión 70.
- **Calibración isotónica** por variante y segmento, solo con los buckets [25, 30) (decisión 34). Los folds van sin calibrar.

### 70. Cómo se lee la comparación
Concreta el plan de la decisión 64, que daba los umbrales pero no la muestra ni si se leen con el valor puntual o el intervalo.

**Dirime `current` en el OOT normal**, donde falla A3. Las dos diferencias, A − S y B − S, se leen por separado, con bootstrap
**pareado** agrupado por préstamo (la misma extracción para los dos modelos). La regla se aplica en este orden:

| Diferencia de Gini | A − S | B − S |
|---|---|---|
| 1. El intervalo al 95 % contiene el 0 | La forma no limita con esas variables | No hay más señal en las candidatas admisibles |
| 2. Todo el intervalo por debajo de 0 | Retador peor: sobreajuste o deriva. No prueba nada sobre la información | Igual |
| 3. Valor puntual > 5 pp | Límite en la forma | Límite en la forma, la selección o las dos |
| 4. Resto | Las dos cosas en parte | Las dos cosas en parte |

- **Puntual para los 5 pp,** como en A3: exigir que todo el intervalo los supere endurecería un umbral ya escrito.
- **Reserva por capacidad:** si la variante eligió **algún** límite de capacidad (decisión 69), el caso 1 se publica con el aviso de que
  el retador pudo quedarse corto y el empate no basta para concluir. La hereda la conclusión combinada que se apoye en ese empate.
  - **Saldrá a menudo,** porque dos de los tres hiperparámetros solo tienen dos valores. La ganancia de CV publicada ayuda a juzgar si
    importa. Es informativa: no se le pone umbral.
  - **Con un borde simple no hay reserva:** al modelo no le faltó capacidad. Podría necesitar algo aún más simple, pero es poco
    probable con 50 árboles y 4-7 hojas, y el hallazgo ya lo deja anotado.
  - **Descartado:** aplicarla solo con 1.600 árboles. Un modelo con 31 hojas y 400 árboles también pudo quedarse corto.

**Cómo se combinan las dos lecturas:**

| A − S | B − S | Conclusión |
|---|---|---|
| ≈ 0 | ≈ 0 | **Información:** otro modelo con estos datos no lo arregla |
| ≈ 0 | > 5 pp | **Proceso de tramos y selección:** el SFLLD tenía señal que la scorecard dejó fuera; B − C dice cuánta es historial |
| > 5 pp | > 5 pp | **Forma,** y B − A dice si además falló la selección |
| > 5 pp | ≈ 0 o peor | Forma según A; B se sobreajustó y no se interpreta |
| Cualquier otra | | Mixto: se informa el reparto, sin forzar una conclusión |

- **Un empate de A no prueba que falte información en el SFLLD:** solo que, con *esas* variables, la forma no limita. Para eso
  tiene que empatar también B.
- **"Información" es la admisible:** excluye las variables prohibidas y lo que el SFLLD no tiene (empleo, renta actual).
- **Ganar no es aprobar.** Con +5 pp, el Gini sería del 57,4 %, por debajo del 60 % de A3. El informe dirá si B llega.
- **Lo demás es apoyo y no dirime:** test in-time, `delinquent`, total, años sueltos y CV. Si el retador gana en el test in-time y no
  en el OOT, se lee como una forma que no se mantiene en el tiempo.
- **El campeón no cambia** (SPEC_fase2 §7.3), ni el veredicto, ni ningún umbral.

**Qué se espera ver.** Son juicios anteriores a la ejecución, no resultados. En puntos de Gini:

| Contraste | Test in-time | OOT normal | Por qué |
|---|---|---|---|
| A − S, `current` | +1 a +2 | 0 a +1,5 | 8 tramos ya recogen bien las curvas; queda la interacción FICO × LTV |
| C − A, `current` | +1 a +3 | 0 a +2 | El forward descartó `sato`, la mejor del último paso, por aportar solo 0,34 pp |
| B − C, `current` | +2 a +5 | +2 a +5 | Una mora reciente ya curada suele anticipar otra |
| B − S, `current` | +4 a +9 | +2 a +7 | Suma aproximada de lo anterior |
| A − S, `delinquent` | +1 a +3 | −1 a +2 | La scorecard solo separa la mora en 1 y 2 o más meses |

- **Lectura esperada:** A, indistinguible de 0 o entre medias; B, entre medias o más de 5 pp por el historial. B no llega al 60 %.
- **Menos ventaja en el OOT que en el test in-time.** Un modelo libre puede deducir la época combinando `loan_age_months`,
  `upb_ratio` e `is_relief_refinance` (que no existe antes de 2009). Eso ayuda a ordenar entre años, no dentro de uno.
- **No arreglará** el PSI de `delinquent`, que viene de la cartera, ni el O/E del OOT, que es el nivel del ciclo.
- **SHAP:** en A de `current` dominarán FICO y LTV, y su par será el primero. En B, el historial puede salir **bajo** en |SHAP| medio
  aunque aporte Gini: afecta a pocas filas y la media lo diluye. Por eso manda B − C.
- **Contradiría lo esperado:** A − S > 5 pp, B − C ≈ 0 o B ≥ 60 %.

**Disciplina.** `dev` usa solo train, CV y calibración. Después de `dev` solo se corrigen errores de código: ni rejilla, ni
variables, ni reglas. `full` se ejecuta una vez, con el código commiteado. Si falla sin publicar nada (código distinto de 0), se
corrige, se repite y se anota aquí.

### 71. El historial de mora no pudo competir en `current`
**Hallazgo de proceso, conocido antes de entrenar el retador.** No cambia la scorecard.
- **Hecho:** en `current`, `max_delinquency_12m` y `months_delinquent_12m` salieron con un solo tramo, `(-inf, inf)`, e IV 0
  (`binning_current.csv`). Cayeron por F1.
- **Causa probable, NO comprobada:** casi todos los préstamos al corriente tienen un 0 en las dos, y el resto no llega al 5 % de las
  filas que exige el binning numérico (`min_bin_size`). Sin un segundo tramo posible, el IV es 0 aunque haya señal.
- **La decisión 55 ya corrigió esto** para las binarias y las categóricas: lo que estabiliza un WoE son los eventos, no la fracción de
  filas. Tratadas como indicador binario ("alguna mora en 12 meses"), con 50 eventos y 10 préstamos como mínimo, probablemente
  habrían tenido tramos propios. La regla no se extendió a las numéricas con una masa de ceros, y nadie lo vio en los filtros.
- **Qué préstamos son:** los **curados**, al corriente en `t` pero con mora en los 12 meses anteriores.
- **Consecuencia:** si B gana a A en `current`, una parte puede venir de ahí y no de la forma. **LGBM-C** la separa: B − C, con el
  mismo bootstrap pareado, mide en puntos de Gini lo que aporta el historial.
- **Por qué no se arregla ahora la scorecard:** ya se conoce su resultado en el OOT. Cambiarla en este momento sería elegir el modelo
  mirando el test. Se decide después, junto con el resto (SPEC_fase2 §11.10).

### 72. SHAP, códigos de las categóricas y score del retador
**Descartado:** solo las contribuciones nativas de LightGBM (decisión 48); medir el Gini con la PD calibrada.
- **Librería `shap`,** porque hacen falta interacciones y LightGBM no las calcula: su documentación (`docs/Parameters.rst`, etiqueta
  v4.7.0, `predict_contrib`) remite a ese paquete. La importancia por variable sigue saliendo de `pred_contrib`. `shap` 0.54.1 ya no
  depende de `numba`.
- **Las categóricas se codifican desde 1.** `shap` 0.54.1 decide un corte categórico con `1 << (código − 1)`
  (`shap/cext/tree_shap.h`, líneas 155-158). El código 0 daría un desplazamiento negativo e interacciones erróneas sin avisar.
- **Comprobación en cada ejecución:** las interacciones de cada variable tienen que sumar su SHAP nativo. Si no, error.
- **Submuestra fija del train:** 20.000 filas para la importancia y 2.000 para las interacciones, más costosas. Con el train no se lee
  el test.
- **Gini y KS, con el score sin calibrar.** La isotónica es una escalera: crea empates y restaría Gini al retador por un motivo ajeno
  a cómo ordena. El O/E, el Brier, los grados y el PSI usan la PD calibrada.
- **Score redondeado a 3 decimales de log-odds.** La scorecard toma pocos valores y LightGBM, casi uno por fila (unos 17 millones):
  cada bloque del bootstrap ocuparía más de 4 GB. Un test exige que el Gini no cambie más de 0,01 pp.
- **Límite de LightGBM con los nulos:** si una columna no tenía nulos al ajustar, un nulo al puntuar se trata como un 0. Se cuentan
  las filas afectadas y se publican como hallazgo.
- **Las versiones** citadas se han consultado en la documentación y el código publicados, sin instalar los paquetes. Al instalarlos
  se repite la comprobación y se citan fichero y línea.

### Detalles fijados al programar el retador (2026-12-22)

Escritos después del prerregistro (commit `f70e748`) y antes de entrenar con datos reales. Ninguno cambia las variantes, la rejilla,
la regla de lectura ni las expectativas.

- **Versiones instaladas:** lightgbm 4.7.0 y shap 0.54.1, las previstas. La comprobación, repetida con ellas:

  | Qué | Dónde o cómo |
  |---|---|
  | Las interacciones son cosa de `shap` | `lightgbm/basic.py`, líneas 4864-4867 |
  | Las categóricas negativas cuentan como nulo | `lightgbm/basic.py`, línea 4999 |
  | Un corte categórico se guarda como `2 ** (cat - 1)` | `shap/explainers/_tree.py`, línea 2024 |
  | `deterministic` con `force_row_wise` | Dos ajustes dan el mismo modelo, byte a byte (test K08) |
  | `feature_pre_filter = false` | Reutiliza los datos con otro `min_data_in_leaf` |
  | Los primeros N árboles son el modelo de N árboles | Predicciones iguales (test L05) |
  | Una categoría no vista equivale a un nulo | Predicciones iguales |
  | Las interacciones suman el SHAP nativo | Error de 3·10⁻¹⁵; con el código 0, de 0,15 (test L09) |

- **Nulos que LightGBM trata como 0.** El tipo de nulo se lee del propio modelo, no del train. LightGBM lo decide con una muestra
  de 200.000 filas: si una variable tiene muy pocos nulos, puede no verlos.
- **La PD se guarda por celda, no por score.** En el total de la cartera, dos filas de segmentos distintos pueden empatar en score y
  tener distinta PD calibrada. En la scorecard no pasa, y sus filas de `metrics.csv` no cambian (test L14).
- **C − S se publica y se dibuja,** porque la figura compara cada variante con la scorecard. Es `(A − S) + (C − A)` y no
  interviene en la lectura.
- **`challenger_models.json` guarda la configuración con la que se ajustó.** `pd.validate` la compara con la actual, salvo
  `num_threads`: con `deterministic` no cambia el resultado.
- **Primeros folds de `delinquent`.** Pueden no tener filas para ninguna división. El modelo es entonces constante y su Gini, 0. No es
  un error: penaliza a esa combinación en la rejilla.

### Error de código detectado en `dev`: binarias de texto (2026-12-22)

**Qué pasó.** La primera ejecución de `train_challenger --mode dev` falló al convertir `num_borrowers_group` (`1`, `2+`) en número.
No llegó a producir ningún resultado. El prerregistro no cambia: ni variantes, ni rejilla, ni lectura, ni expectativas.

**Causa.** El código suponía que toda binaria es booleana o 0/1. En la tabla real, tres son texto: `num_borrowers_group`,
`first_time_homebuyer` y `channel_group`. `num_borrowers_group` está en la scorecard de `current`, así que fallaba ya en LGBM-A; las
otras dos habrían fallado en B y C.

**Por qué no lo vieron los tests.** La única binaria de los fixtures era booleana. Además, FICO, DTI y el default tenían otros tipos
que en la tabla real.

**Corrección.**

- **Correspondencia declarada** en `BINARY_VALUES`, que se publica con cada modelo en `challenger_models.json`. La scorecard no usa
  0/1, sino un WoE por valor; lo que comparten es el texto de cada valor y el orden de los tramos (test L17). A los árboles les da
  igual cuál sea el 0: el orden solo cuenta para poder leer los resultados.
- **Un valor no previsto es un error,** también una numérica que llegue como texto. Se comprueba nada más leer las filas de train y de
  calibración, antes de la rejilla.
- **Tipos reales en los tests** (`tests/fixtures/pd_schema.py`, solo nombres y tipos). Se comparan con ellos las tablas sintéticas y
  lo que escribe el código de las dos fases. Otro test ejecuta los tres comandos con las 24 candidatas (L16).

## Lectura del retador en modo completo (2026-12-27)

`train_challenger` y `validate` se ejecutaron en `full` con las reglas de la decisión 70. **No cambian el veredicto, el campeón ni
ninguna regla.** Las filas de la scorecard en `metrics.csv` son idénticas a las de antes. Cifras de `reports/pd_model/`
(`metrics.csv`, `model_comparison.csv`, `challenger_grid.csv`, `challenger_shap.csv`).

### Conclusión formal: Mixto

| `current`, OOT normal | Diferencia de Gini (pp) | Lectura |
|---|---|---|
| A − S | +1,6 [+1,3, +1,9] | Entre medias |
| B − S | +13,3 [+12,4, +14,2] | Supera el umbral de 5 |

La combinación no está en la tabla de la decisión 70, así que es **Mixto**: se informa el reparto, sin forzar una causa única.

| Reparto de B − S | pp | Qué es |
|---|---|---|
| Forma (A − S) | +1,6 | Las mismas variables, con curvas e interacciones |
| Selección sin historial (C − A) | +3,0 | Las demás candidatas que la scorecard no usa |
| Historial de mora (B − C) | +8,7 | `max_delinquency_12m` y `months_delinquent_12m` (decisión 71) |

- **La forma limita poco:** +1,6 de 13,3 puntos. Con sus variables, la scorecard está cerca de lo que consigue un modelo libre.
- **Casi todo viene de variables que la scorecard no usa,** y la mayor parte, del historial. Cada parte es lo que se añade a la
  anterior: con otro orden, el reparto cambiaría.
- **B llega al 65,7 % [64,7, 66,9],** por encima del 60 % de A3. El SFLLD admisible **sí** tiene información para llegar en el OOT
  normal. Eso no aprueba a la scorecard, ni convierte a B en campeón.
- **En la moratoria, B se queda en el 50,4 %.** Allí tampoco basta.

### Lo esperado y lo observado: 3 de 10

- **Dentro del rango:** A − S de `current` y B − C, los dos en el test in-time, y A − S de `delinquent` en el OOT normal.
- **Contradicho: "B no llega al 60 %".** Era una de las tres señales fijadas como contrarias a lo esperado. Las otras dos, A − S > 5 pp
  y B − C ≈ 0, no se dieron.
- **Contradicho en B: "menos ventaja en el OOT que en el test in-time".** B − S pasa de +12,3 a +13,3. En C − A sí se cumple: de
  +6,3 a +3,0.
- **El error fue casi siempre de magnitud:** se esperaba menos de la selección y del historial. En `delinquent` fue al revés: la forma
  no aporta nada (0,0 y −0,1).
- **Acertado, SHAP:** en A dominan FICO y LTV, y su par es el primero. En B, el historial es solo el 3,8 % del |SHAP| total aunque
  aporte 8,7 puntos de Gini.

### Matiz: C sobreajusta, así que B − C puede sobrestimar el historial

| `current`, Gini (%) | Train | Test in-time | Caída |
|---|---|---|---|
| Scorecard | 62,1 | 61,6 | 0,5 |
| LGBM-A (7 hojas, 200 árboles) | 64,8 | 63,4 | 1,4 |
| LGBM-B (7 hojas, 400 árboles) | 75,7 | 74,0 | 1,7 |
| LGBM-C (31 hojas, 200 árboles) | 76,8 | 69,7 | 7,1 |

- **Es sobreajuste y no época:** el train y el test in-time cubren los mismos años, con préstamos distintos.
- **Por qué afecta al reparto:** B y C no se diferencian solo en el historial, también en la complejidad. Si un C más sencillo ordenara
  mejor los préstamos nuevos, B − C bajaría y C − A subiría lo mismo. A − S y B − S no cambiarían.
- **La rejilla casi no distinguía:** un C de 7 hojas (400 árboles, 5.000 filas por hoja) quedó a 0,09 puntos en la CV, 60,35 % frente a
  60,44 %. Además, los folds separan años, no préstamos: el mismo préstamo puede estar en el train y en el test de un fold.
- **No se ha medido cuánto.** Haría falta puntuar ese C en el test, y la rejilla se eligió con la regla prerregistrada: no se cambia.

### El valor del historial en el tiempo

B − C en `current`: −1,0 en el train, +4,3 en el test in-time, +8,2 en el OOT moratoria y +8,7 en el OOT normal.

**Las dos primeras cifras no son una evolución.** El train y el test in-time son el mismo periodo (2002-2018): pasar de −1,0 a +4,3
es el sobreajuste de C. Además, esas muestras mezclan 17 años. La evolución se ve por año (`scripts/history_value_by_year.py`):

| Años | B − C (pp) | Modelo |
|---|---|---|
| 2005-2006 | 8,9 y 8,9 | Reajustado con el pasado |
| 2007-2010 | de 3,6 a 5,3 | Reajustado |
| 2011-2018 | de 5,3 a 7,0 | Reajustado |
| 2019 (solo diciembre) / 2020 / 2021 | 6,1 / 8,0 / 10,7 | Definitivo |
| 2022 / 2023 / 2024 / 2025 | 9,9 / 7,9 / 8,6 / 9,6 | Definitivo |

- **Desde 2008 sí sube:** de 3,6 puntos a entre 8 y 11 desde 2020. En 2005-2006 ya valía 8,9, con pocos defaults y un train corto.
- **Hipótesis, NO comprobada:** parte de la subida son préstamos **curados tras las moratorias**, que vuelven a estar al corriente con
  una mora reciente en su historial.
  - **A favor:** el máximo es 2021-2022, los años con más peso de las ayudas en `delinquent` ("Resultado de la consulta").
  - **En contra de que lo explique todo:** en 2011-2018, antes de la COVID, ya valía entre 5 y 7 puntos. Y en 2024-2025 sigue en
    8,6-9,6, con las moratorias lejos.
  - **Límites:** los intervalos anuales se solapan (2018: [4,3, 9,9]; 2021: [8,7, 12,8]), y en 2019 cambia también el modelo.
- **Qué la comprobaría:** medir B − C con y sin los préstamos que pasaron por una ayuda. Con los ficheros publicados no se puede.

### Qué muestras quedan sin abrir

Comprobado en el código y en su historial, no en los datos. Los rangos de `full` no han cambiado desde el primer commit.

| Periodo | Buckets que leen los modelos y la validación (`full`) | Buckets sin leer |
|---|---|---|
| Desarrollo (2002-03 a 2018-12) | [0, 25) train; [25, 30) calibración; [30, 50) test in-time | **[50, 100)** |
| Separación (2019-03 a 2019-09) | Ninguno | Todos |
| OOT moratoria y OOT normal | **Los 100** | Ninguno |

- **En el OOT no queda ninguna muestra sin mirar:** se evalúa con todos los préstamos (`split_sql` en `pd/sampling.py`; SPEC §3.2).
- **[50, 100) del desarrollo** no lo ha usado ningún modelo, filtro ni métrica. No está intacto del todo: el EDA de la Fase 1 publicó
  tasas de default agregadas de todos los préstamos, sin filtrar por bucket, y `pd.features` contó sus filas y sus nulos.
- **Qué permite:** contrastar un modelo nuevo con préstamos nuevos, pero **de la misma época**. No sustituye a un OOT virgen, y A3 falla
  justo por la época.

## Decisión de cierre de la fase (2026-12-27)

### 73. Se cierra la Fase 2 con la scorecard rechazada como campeona; la v2 queda prerregistrada
**Descartado:** sustituir la scorecard por LGBM-B; diseñar y adoptar ya una scorecard v2; bajar los umbrales de A2 o A3.

Es la decisión que pedían la 64 y SPEC_fase2 §11.10. La toma el usuario, con el informe completo y el diagnóstico del retador a la vista.

- **Qué se decide:** la scorecard de la Fase 2 sigue como campeona, congelada (decisión 52), y es la que usan las Fases 3 y 4. Es lo
  prerregistrado: "el campeón no cambia" (decisión 70). **El veredicto sigue siendo RECHAZADO (A2 y A3)** y acompaña al modelo en las
  fases siguientes. Cerrar la fase no lo aprueba.
- **Diagnóstico con el que se cierra:** Mixto. De los 13,3 puntos de ventaja de LGBM-B en `current` (OOT normal), la forma explica +1,6, la
  selección sin historial +3,0 y el historial de los préstamos curados +8,7. LGBM-B llega al 65,7 %, así que la información para superar el
  60 % **estaba en el SFLLD** y el proceso de la scorecard la dejó fuera.
- **Por qué se sigue adelante:**
  - En el stress test pesan más el **nivel** de la PD y su respuesta a la macro que el Gini. La pérdida de la cartera depende sobre todo de
    cuántos préstamos impagan, y ese nivel lo ajusta el satélite sobre el O/E.
  - **No queda un OOT sin mirar.** Una v2 diseñada ahora partiría de lo visto en él y no podría demostrar que corrige el fallo. Solo
    parecería mejor.
- **Por qué no LGBM-B:** se entrenó como diagnóstico, sin restricciones de forma, y puede deducir la época a partir de otras variables.
  Cambiar de campeón después de ver el resultado es lo que el prerregistro quería impedir.
- **Coste, sin maquillar:**
  - **El satélite corrige el nivel, no el orden.** Entre los préstamos al corriente, la PD seguirá separando peor de lo exigido. El reparto de
    la pérdida entre grados, estados o cosechas es menos fiable que su total.
  - Los curados recientes tienen una PD demasiado baja, porque la scorecard no ve su historial.
  - En una entidad, un modelo con este veredicto no se usaría para decidir sobre clientes sin un plan de corrección y unos límites de uso.

**Cómo se lee la mora junto con el estado de ayuda.** Era lo que faltaba por decidir ("Qué queda pendiente", punto 3).
- **Lo trata la Fase 3 con el overlay por segmento** (SPEC_fase2 §6.4). Ni la v1 ni la v2 llevan una regla para ello.
- **Descartado:** contar la mora 2+ como mora 1 si hay ayuda activa; un segmento aparte para los préstamos en ayuda.
- **Por qué:** el desarrollo acaba en 2018 y su train solo tiene 419 filas de `delinquent` en forbearance, con un 47,7 % de default frente al
  32,4 % del resto. En la COVID ocurrió lo contrario. Una regla que sirviera para 2020 no se podría estimar con el desarrollo: habría que
  copiarla del OOT.
- **Consecuencia:** en otra moratoria masiva, el PSI de `delinquent` volvería al rojo y la PD sobraría. Hay que decirlo en cualquier escenario
  con ayudas.

**La v2 es trabajo futuro, sin código.** Sus variables, reglas y examen están en
[scorecard_v2_prerregistro.md](../scorecard_v2_prerregistro.md):
- **Variables nuevas, solo en `current`:** préstamo curado (`recently_cured`), cociente entre los dos LTV (`ltv_vs_origin`) y primer año
  (`first_year`).
- **`first_year` es obligatoria por calibración, no por orden** (propuesta del usuario). Se descartó forzar toda la curva de antigüedad: los
  años 2 a 6 se confunden con la crisis, y su efecto se contaría en la PD y en el satélite. Complementa la decisión 67, que sigue vigente
  para la v1.
- **Examen:** el sobreajuste, con los buckets [50, 100) del desarrollo. El decisivo, con snapshots **desde 2026-06**: los tres anteriores
  comparten entre 3 y 9 meses de impagos con el OOT ya visto.

**Nota del 2026-12-27, posterior al prerregistro: la justificación sobre los años 2 a 6 era errónea.**
- **Qué falla:** se dijo que se confundían con la crisis y que su efecto se contaría dos veces. Al ajustar por trimestre, la subida no cambia
  ("Antigüedad por épocas: resultado"). No están confundidos con el **periodo**, sino posiblemente con la **cosecha** o la **selección**.
- **Qué se mantiene:** lo prerregistrado, sin tocar el documento. Solo el año 0 es obligatorio, y `loan_age_months` continua sigue como candidata.
- **La razón que queda es más débil.** No se sabe si el efecto es de la edad, de la cosecha o de la selección, y fijarlo en la PD supondría que se repetirá.
  Además, cambiar el diseño después de ver un resultado anularía el prerregistro.
- **Consecuencia para E0:** el cociente del año 0 va de 0,40 a 0,68 según la época. Una sola corrección, la que pide el train (0,50), lo dejaría entre 0,80 y
  1,36, en una cuenta aproximada. `first_year` puede fallar E0 por exceso, como ya se preveía, y quedarse en el límite por defecto. El ±0,20 no cambia.

## Lectura de la serie O/E (2026-12-27)

`pd.score` se ejecutó con datos reales en las dos variantes: 22.558.342 filas en `main` y 22.392.411 en `strict`. La serie tiene 94 trimestres, de
2002-03 a 2025-06, sin celdas ocultas. Es posterior al prerregistro de la v2 (`2896880`), que no cambia.

### Cuadra con lo ya publicado

| Comparación | Diferencia |
|---|---|
| Con el EDA: 94 trimestres, `main` y `strict` | 0 filas y 0 defaults |
| Con `strict_vs_main.csv`: 23 trimestres del OOT, `main` y `strict` | 0 filas y 0 defaults; la PD media, solo por redondeo |
| Con `metrics.csv` (`main`): OOT moratoria, OOT normal y 2022 a 2025, por segmento y en total | 0 filas y 0 defaults; el mismo O/E |

### Qué dice `main`

| Años | O/E `current` | O/E `delinquent` |
|---|---|---|
| 2002-2006 | 0,56-0,67 | 0,82-0,88 |
| 2007 | 1,03 | 0,99 |
| 2008 / 2009 | 2,21 / 2,21 | 1,39 / 1,32 |
| 2010 / 2011 | 1,43 / 1,20 | 1,07 / 1,01 |
| 2012-2018 | de 0,89 a 0,46 | de 0,92 a 0,73 |
| 2020 / 2021 | 0,37 / 0,43 | 0,16 / 0,37 |
| 2022-2025 | de 0,62 a 0,82 | de 0,59 a 0,91 |

- **La PD capta solo una parte de la crisis.** De 2007 a 2009, la PD media de `current` sube del 0,70 % al 0,91 %, y la tasa observada, del 0,72 % al
  2,01 %. La caída de precios ya está en la PD vía `ltv_indexed`; el resto es lo que tendrá que explicar el satélite.
- **`current` oscila más que `delinquent` en la crisis,** y los dos se mueven a la vez (correlación de 0,83 entre trimestres). El mínimo de los dos es 2020-06,
  y el máximo, 2009-03.
- **Desde 2021 el O/E sube en los dos segmentos.** En 2025 (dos trimestres) está en 0,82 y 0,91: la PD sigue sobrando, pero cada vez menos.
- **El O/E de 1,01 en `current` y 1,00 en `delinquent` en todo el desarrollo** casi viene dado por el ajuste: un logit iguala observados y esperados en su
  train. No es una prueba de calidad.
- **`strict` no sirve tal cual para medir la macro en 2019-2020.** En `current`, el O/E es de 4,32 y 3,29, con un máximo de 7,74 en 2020-03, porque cuenta como
  default a quien llegó a 90 días de mora con una ayuda.

### Antigüedad por épocas: reglas escritas antes de mirar

Las dos hipótesis de la decisión 73 se contrastan con `scripts/oe_by_age_and_epoch.py`, sobre las celdas agregadas de `current`. Al escribir esto no se ha
ejecutado con datos reales.

- **Año 0.** Se mide el cociente entre su O/E y el del resto de `current`, en seis épocas (la misma medida que E0 en la v2).
  - **Apoyada** si es menor que 0,80 en todas; **en parte** si solo falla en alguna posterior a 2018; **no apoyada** si falla en alguna del desarrollo.
- **Años 2 a 6.** Se compara la subida del O/E desde el año 1 sin ajustar y ajustada por trimestre, que enfrenta edades distintas dentro de un mismo trimestre.
  - **Apoyada** si el ajuste quita al menos la mitad de la subida; **en parte** si quita entre un cuarto y la mitad; **no apoyada** si quita menos.
- **Una época con menos de 30 defaults** en el año 0 no decide.
- **Límite:** en un mismo trimestre, edad y cosecha son lo mismo. Lo que quede tras ajustar puede ser de cualquiera de las dos.
- **El agregado ya se conoce** (`calibration_by_age.csv`): el cociente del año 0 es 0,50 en el train, 0,53 en el test in-time y 0,62 en el OOT normal. Lo que no
  se ha visto es su reparto por épocas dentro del desarrollo, ni la curva ajustada.

### Antigüedad por épocas: resultado

El usuario ejecutó la consulta con datos reales después de publicar las reglas (`e81ecb5`). Aquí solo se copian agregados de `current`, variante `main`.

| | Antes (2002-2006) | Crisis (2007-2011) | Después (2012-2018) | Separación (2019) | OOT moratoria | OOT normal |
|---|---|---|---|---|---|---|
| O/E del año 0 / O/E del resto | 0,52 | 0,68 | 0,40 | 0,53 | 0,45 | 0,62 |

| O/E respecto al del año 1 (desarrollo) | Sin ajustar | Ajustado por trimestre |
|---|---|---|
| Año 0 | 0,62 | 0,70 |
| Años 2 a 6 | 1,26 | 1,26 |
| Años 7 y siguientes | 1,39 | 2,10 |

**Lectura con las reglas: año 0, APOYADA; años 2 a 6, NO APOYADA.** La segunda hipótesis era la que justificaba parte del diseño de la v2, y era errónea: ver
la nota de la decisión 73.

- **El año 0 se comporta como seasoning.** El cociente está por debajo de 0,80 en las seis épocas, con cosechas distintas en cada una. No es constante: va de 0,40
  a 0,68.
  - **El máximo es la crisis.** Dos hipótesis, NO comprobadas: impagos tempranos de las cosechas de 2006-2007, o una crisis que golpea a todas las edades
    y acerca el año 0 al resto. La consulta no separa cosechas.
- **El periodo no explica los años 2 a 6.** Al comparar préstamos del mismo trimestre, la subida desde el año 1 sigue siendo del 26 %. Quedan dos
  explicaciones que esta consulta no separa: **seasoning real y efecto cosecha,** porque dentro de un trimestre cada edad es una cosecha distinta.
- **Los veteranos impagan mucho más de lo que predice la PD, en comparación con los demás.** Al ajustar, los años 7 y siguientes pasan de 1,39 a 2,10 veces el
  año 1. Pesan más en trimestres con O/E bajo, y eso tapaba su exceso.
  - **Hipótesis, NO comprobada: selección adversa** (*burnout*). Los solventes refinancian y se van; quedan los que no pudieron.
  - **Qué la comprobaría:** comparar, a igual edad, cosechas con mucho y con poco prepago.
- **Relativo no es absoluto.** En el OOT normal, el O/E de los años 7 y siguientes es de 0,99, frente a 0,71 en todo `current` (`calibration_by_age.csv`). La PD
  acierta en ellos y sobra en los demás. Se quedaría corta si el satélite bajase el nivel de todos por igual.

## Detalles fijados al redactar

No se preguntaron en la entrevista; se comunicaron al usuario y se pueden cambiar.

1. **Folds:** 5 para seleccionar (2006, 2009, 2012, 2015, 2018) y 14 para informar (2005-2018), por coste (decisión 33).
2. **El OOT se evalúa con todos los préstamos**, no solo con la muestra: es fuera de tiempo, no fuera de muestra.
3. **Puntos:** 600 a odds 50:1, PDO 20.
4. **Overlay:** O/E de las filas en forbearance del OOT moratoria, por segmento; documentado, no aplicado.
5. **Salidas:** la scorecard en JSON en `reports/pd_model/` (agregados); el LightGBM en `models/`, fuera del repo.
6. **Dependencias nuevas:** optbinning, statsmodels, scikit-learn y lightgbm. Descargas con `urllib`.
7. **Hash SHA-256** y no `hash()` de Python ni de DuckDB (decisión 31).
8. **Isotónica en buckets reservados**, no en el test in-time (decisión 34).
9. **PMMS a 15 años** para plazos de hasta 180 meses (decisión 42).
10. **`ltv_indexed` obligatoria** y exenta de PSI y correlación (decisión 43). Confirmado por el usuario.
11. **`is_disaster_delinquency` fuera de las candidatas:** muy pocos casos fuera de 2017; trabajo futuro.
12. **Binning:** 20 pretramos, 8 tramos como máximo, 5 % de las filas y 50 eventos por tramo como mínimo.

Fijados al implementar §2 (2026-12-21):

13. **Formato de FHFA:** el HPI zip3 solo existe en Excel, con el zip3 como número (se rellena a 3 cifras); `openpyxl`
    pasa a ser dependencia principal. Los zip3 que FHFA sustituye por el índice de su MSA o del resto del estado
    cuentan como `zip3` (el tipo no cambia dentro de un zip3). PR y territorios no tienen índice: `ltv_indexed` nulo.
14. **Contraste con el ELTV:** además de la mediana se da la diferencia media (pedida por el usuario); el aviso sigue
    siendo sobre la mediana. Solo se evalúan y publican los años con al menos 10 préstamos.
15. **Sin pyarrow:** las tablas de polars pasan a DuckDB a través de un Parquet temporal, para no añadir una
    dependencia pesada solo para eso.

Fijados al implementar §3-§4 (2026-12-21 y 2026-12-22):

16. **Suelo del PSI:** proporción mínima de 0,0001 en cada tramo, para que un tramo vacío en un año no dé ln(0).
17. **Missing pequeño:** el tramo con el que se fusiona se elige con +0,5 en sus recuentos; el WoE que se aplica es el
    de los recuentos conjuntos, sin suavizar (decisiones 55 y 63).
18. **Lo no visto al ajustar** (una categoría nueva, o un nulo si en el ajuste no había) recibe WoE 0: neutro, sin
    imputar.
19. **Salidas de `dev`** en `reports/pd_model/dev/`, fuera del repositorio (`.gitignore`): los resultados se publican
    con `full`.
20. **Solver `cp`** de `optbinning`, con su semilla y un hilo por defecto (deterministas). Si alcanza su límite de
    tiempo, devuelve una solución válida pero quizá no óptima: el estado se publica en `binning_summary.md`.
21. **Asignación propia de tramos:** `OptimalBinning.transform(metric="indices")` manda los nulos al primer tramo
    (comprobado en la 1.1.0). Los tramos se asignan con los cortes (`searchsorted`, tramos `[a, b)`) y, tras cada
    ajuste, los recuentos y el WoE propios se comparan con la tabla de `optbinning`; si no coinciden, error.
22. **`optbinning` 1.1.0** contrastado: usa la convención `WoE = ln(%no eventos / %eventos)` de la spec (B05 lo
    fija con un caso a mano y con el ajuste directo).
23. **Defaults publicados:** la columna de defaults de `binning_{segment}.csv` se enmascara con los préstamos
    distintos con default del tramo, no con las filas: 40 filas con default pueden ser 10 préstamos.
24. **F3, recorrido voraz:** obligatorias en el orden de configs/ y después por IV descendente (el nombre desempata);
    para cada variable se publica la mayor |ρ| con las aceptadas antes que ella y cuál es.
25. **Spearman** como Pearson de los rangos medios (los WoE tienen muchos empates).

Fijados al implementar §4.5 y §5.1 (2026-12-22):

26. **`--mode {dev,full}`** en `pd.train` sustituye a `sampling.mode` en esa ejecución (pedido por el usuario), para no
    editar el YAML, que se queda en `full`.
27. **Gini de un fold:** el score se redondea a 10 decimales antes de ordenar. Dos filas con los mismos WoE deben empatar,
    y el ruido de coma flotante rompería el empate.
28. **Descartes con Gini:** una candidata descartada por signo o VIF se evalúa igualmente en los folds, para saber qué
    cuesta la regla. Con VIF infinito no se puede ajustar y queda en blanco.
29. **Empates** en el Gini medio: decide el orden alfabético.
30. **Puntos sin redondear** en los JSON: así suman exactamente el score (K05). El resumen los muestra redondeados.

Fijados al implementar `pd.score` (2026-12-27):

31. **Se puntúa toda la tabla, desde 1999.** §2.1 pedía puntuar también lo anterior al desarrollo y §8.1 decía 2002-2025: se sigue la primera. La serie
    O/E sí empieza en `representative_from`.
32. **Por año y segmento, con DuckDB limitado a 1 GB.** Por defecto podría ocupar el 80 % de la RAM. En memoria solo hay una parte cada vez.
    Medido con una tabla inventada de 22,56 M de filas y los modelos definitivos: 1,8 GB de pico de RAM (3,2 GB reservados) y 190 s.
    Con los datos reales: 3 min 42 s en `main` y 4 min 10 s en `strict`.
33. **`pd_scores` va ordenado por año, segmento y préstamo,** no por préstamo y fecha. Ordenar toda la tabla costaría memoria y tiempo, y la Fase 3
    cruza por clave.
34. **Celdas ocultas en la serie O/E:** el total de cada trimestre ya es público, así que ocultar un solo segmento permitiría despejarlo. Se ocultan los
    dos, y al menos dos trimestres del mismo año. El CSV no lleva fila de total.
35. **`pd_challenger` es LGBM-B calibrada** (elección del usuario): la que ve todas las candidatas. No interviene en el O/E ni en el satélite.
