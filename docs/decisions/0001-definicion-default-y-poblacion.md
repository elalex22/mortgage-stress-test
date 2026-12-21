# 0001. Definición de default, población y datos de la Fase 1

- **Estado:** aceptada
- **Fecha:** 2026-12-20
- **Reglas resultantes:** [SPEC.md](../SPEC.md)

Este registro explica **por qué** se eligió cada opción y qué se descartó. Si una decisión cambia, se actualizan
a la vez este documento, SPEC.md y los tests.

Sobre las fuentes: lo relativo a los datos se ha contrastado con la guía oficial del SFLLD (Release 48). Las
referencias a Basilea, EBA e IFRS 9 resumen la práctica conocida y **no se han contrastado con el texto
original**; conviene hacerlo antes de citarlas en el informe de la Fase 5.

## Resumen

| # | Tema | Decisión |
|---|---|---|
| 1 | Frecuencia de snapshots | Trimestral; mensual disponible |
| 2 | Default previo | Absorbente; reentrada como trabajo futuro |
| 3 | Prepago en la ventana | Target 0 y columna `prepaid_12m` |
| 4 | Forbearance y desastre | La mora no dispara; variante estricta para comparar |
| 5 | HARP | Incluidos, con flag y parámetro para excluirlos |
| 6 | Modificación sin 90+ días | No es default; flag `is_modified` |
| 7 | Salidas ambiguas | Se excluyen solo las filas afectadas |
| 8 | Entrada en la población | Desde el primer pago exigible |
| 9 | Variables de comportamiento | Conjunto estándar |
| 10 | Vintages | Todos desde 1999; lista `dev` de 7 |
| 11 | LTV actualizado | Al empezar la Fase 2; aquí se guardan las claves |
| 12 | Fallos de calidad | Dos niveles: error y aviso |
| 13 | Meses desconocidos | Se toleran hasta 2 |
| 14 | Guardado de variantes | Una tabla por variante |
| 15 | Filas excluidas | Se eliminan y se cuentan por motivo |
| 16 | DTI nulo en el control W1 | Se excluyen todas las Relief Refinance, no solo las HARP |
| 17 | `XX` antes del primer pago | Nulo estructural: no cuenta en la cobertura real ni en W5 |
| 18 | Umbral de W9 | Relativo: más del 0,05 % del vintage |
| 19 | W10 en indicadores de evento | Basta con que no aparezcan antes de la fecha esperada |
| 20 | `vantage_score` | Nulo estructural en todos los vintages; fuera de la Fase 2 |
| 21 | Cruce con el índice de precios | Por `zip3` o estado, no por `msa` |
| 22 | Ventana de la LGD | Solo años de baja con pérdidas bien informadas |
| 23 | Historial de mora | Solo meses desde el primer pago |
| 24 | `exclude_harp` con `is_harp` nulo | El préstamo se queda |
| 25 | Validación de los parámetros del target | Antes de implementar el target |
| 26 | Ventanas temporales | En meses de calendario (`RANGE`), no en registros (`ROWS`) |
| 27 | Cálculo de los meses desconocidos | Meses por resolver menos meses conocidos |
| 28 | Fechas del embudo | Las que tienen candidatas |
| 29 | `representative_from` | Primera fecha con ≥ 4 vintages de cuota ≥ 5 %: **2002-03** con los datos reales; sensibilidad de la Fase 3 desde **2013-03** |
| 30 | Embudo por año en el EDA | Desde los CSV publicados; lo oculto, como categoría propia |

## Qué cuenta como default

### 2. Default previo: absorbente
**Descartado:** reentrada tras la cura, o implementar ambas ya.
- Cada préstamo tiene un solo evento como máximo, lo que simplifica la lógica y los tests.
- A cambio, no se capturan los re-defaults y la población queda algo más sana que la real.
- **Práctica habitual:** la EBA permite volver a "no default" tras un periodo de prueba mínimo de 3 meses, o de
  1 año si hubo reestructuración forzosa. Modelizar el primer default es común en estudios con estos datos.
- **Puerta abierta:** existe `prior_default_policy`, pero solo acepta `absorbing`. Da error con otro valor para
  no aparentar que la reentrada funciona.

### 4. Forbearance y desastre: la mora no dispara
**Descartado:** contar siempre los 90+ días, o eliminar el periodo COVID.
- En 2020 muchos hogares dejaron de pagar con permiso. Contarlos enseñaría al satélite una relación falsa entre
  paro y default.
- Eliminar el periodo desperdiciaría casi toda la información útil de los vintages 2019-2020.
- La exención se evalúa mes a mes: quien sigue en 90+ al terminar la ayuda sí hace default.
- **Práctica habitual:** en 2020 la EBA aceptó que las moratorias generales no activaran el default de forma automática.
- **Coste:** los campos solo existen desde 01/2014, así que la definición no es del todo homogénea en el tiempo.
  La variante `strict` mide cuánto importa.
- **Evidencia (EDA del 2026-12-21, `reports/eda/forbearance_effect.csv`).** Las filas *solo en `main`* son
  snapshots que `strict` ya no ve, porque daba el préstamo por impagado (mora de 90+ días con ayuda) y el default
  es absorbente. Su tasa de default en `main` dice qué pasa al terminar la ayuda:

  | Años | Filas solo en `main` | % default en `main` | Lectura |
  |---|---|---|---|
  | 1999-2013 | 0 | - | La ayuda no se informa: las variantes coinciden |
  | 2014-2016 | 67 / 142 / 163 | 65,7 / 62,7 / 54,6 | Forbearance individual: la mayoría acaba en default |
  | 2017 | 655 | 40,3 | Huracanes Harvey, Irma y María |
  | 2018-2019 | 1.663 / 1.441 | 14,7 / 11,5 | Transición |
  | 2020-2021 | 27.337 / 38.643 | 6,9 / 9,4 | Moratoria general por la COVID: más del 90 % no impaga |
  | 2022-2025 | 12.298-30.081 | 5,2-5,8 | Cola de la COVID |

  - **La exención está justificada donde más pesa.** En 2019-2020 la tasa anual de `strict` (2,2-2,4 %) es
    5 veces la de `main` (0,38-0,43 %), y de los préstamos que `strict` da por impagados en 2020-2021 solo un
    7-9 % llega a un default real. Contarlos habría enseñado al satélite un pico de default que no existió.
  - **Antes de la COVID la ayuda sí anticipa el default:** un 55-66 % en 2014-2016. Aquí la exención retrasa el
    evento en vez de evitar un falso positivo; el volumen es pequeño (menos de 200 filas al año).
  - **Consecuencia para la Fase 2:** `in_forbearance` debe entrar como variable, y su efecto depende de la época
    (individual frente a general). Un único coeficiente para todo el periodo lo mezclaría.
  - **Control de coherencia:** *solo en `strict`* vale 0 hasta 2018 y como mucho 21 filas desde 2019. Solo
    aparece por R2/R3 (SPEC §4.5), como estaba previsto.

### 6. Modificación: no es default
**Descartado:** contarla como default, o añadir otro parámetro.
- La mayoría de modificaciones llega después de 90+ días y ya está capturada.
- El dato no permite comprobar bien si hubo una pérdida económica relevante.
- **Práctica habitual:** Basilea y la EBA tratan la reestructuración forzosa como indicio de pago improbable.
  Es una desviación consciente, que debe citarse en el informe.

### 3. Prepago: target 0
**Descartado:** excluir la fila, o no guardar la columna auxiliar.
- El préstamo estaba vivo en la foto y no impagó, así que cuenta en el denominador.
- Excluirlo elegiría la población con información futura e inflaría la PD, sobre todo en 2020-2021.
- `prepaid_12m` permite probar riesgos competitivos en la Fase 2, útiles para la PD lifetime de IFRS 9.

## Qué filas entran

### 1. Frecuencia: trimestral
**Descartado:** anual. Mensual queda como opción.
- Los escenarios de la Fed son trimestrales. La serie trimestral da unas 100 fechas; la anual, unas 26.
- El coste es el solapamiento: un default aparece en hasta 4 snapshots. La Fase 2 debe agrupar por préstamo y
  separar 12 meses entrenamiento y validación.

### 7. Salidas ambiguas: excluir solo esas filas
**Descartado:** excluir el préstamo entero, o asignar target 0.
- Target 0 afirmaría algo que no se ha observado.
- Excluir el préstamo entero descartaría snapshots correctos por algo que ocurrió después.
- Freddie Mac indica que el ZBC 16 (venta de préstamos *reperforming*) no es un evento de default.

### 8. Entrada: desde el primer pago exigible
**Descartado:** desde el primer registro, o antigüedad mínima de 6 meses.
- Evita el `00` ambiguo, que antes del primer pago no significa "al corriente".
- Conserva los impagos tempranos, muy informativos en 2006-2007.

### 13. Meses desconocidos: hasta 2
**Descartado:** excluir con uno solo, o ignorarlos siempre.
- Con 3 meses seguidos sin información podría ocultarse un paso completo de 0 a 90 días.
- El 2 es un juicio experto. El informe de calidad mostrará cuántas filas afecta.

### 5. HARP: incluidos con flag
**Descartado:** excluirlos por defecto, o no distinguirlos.
- Aportan LTV altos, útiles para un escenario de caída de la vivienda.
- Tienen otro proceso de concesión y su DTI siempre falta: la Fase 2 debe tratarlo (ver decisión 16).
- Al cargar todos los vintages, afectan a los años 2009-2018 y no solo a 2012, como se comentó en la entrevista.
- La guía aclara que el indicador oficial marca *Relief Refinance*. HARP exige además un LTV mayor del 80 %, así
  que se guardan dos flags.

## Datos y proceso

### 10. Vintages: todos desde 1999
**Descartado:** solo los 7 previstos, o 2005-2020.
- Con huecos entre vintages, la tasa de default cambiaría por la composición de la cartera y el satélite podría
  confundirlo con un efecto macro.
- La lista `dev` permite iterar rápido sin renunciar a los resultados completos.
- Los primeros años solo tienen préstamos jóvenes. `representative_from` se fija con el EDA (decisión 29).

### 9. Variables: conjunto estándar
**Descartado:** básico (sin historial de mora) o ampliado (ventanas de 3 y 6 meses).
- El historial de mora suele ser el predictor más potente a 12 meses.
- Las ventanas adicionales están muy correlacionadas y se pueden añadir en la Fase 2.

### 11. LTV actualizado: en la Fase 2
**Descartado:** calcularlo ya, o usar solo el ELTV.
- La guía confirma que el ELTV solo existe desde 04/2017, así que no cubre la crisis.
- Se guardan estado, MSA, zip3 y fechas para cruzar después con el índice de la FHFA.

### 12. Calidad: dos niveles
**Descartado:** que todo bloquee, o solo informar.
- Los datos reales siempre tienen rarezas, pero una clave duplicada o un código nuevo corrompe el target.
- **Práctica habitual:** controles con umbrales documentados, en línea con BCBS 239.

### 14. Variantes: una tabla por variante
**Descartado:** dos columnas de target en la misma tabla.
- Como el default es absorbente, cambiar la definición cambia también qué filas existen.

### 15. Exclusiones: eliminar y contar
**Descartado:** conservarlas con una columna de motivo.
- La tabla queda lista para modelizar, sin riesgo de olvidar un filtro.
- El embudo por motivo y fecha es lo que pediría un validador.

### 16. W1: el DTI se mide sin ninguna refinanciación de ayuda
**Descartado:** excluir solo las HARP (la regla inicial), o subir el umbral del DTI.
- **Evidencia:** consulta agregada sobre interim, vintages 2009-2018:

  | Grupo | % de DTI nulo, en cada año |
  |---|---|
  | HARP (Relief Refinance con LTV > 80) | 100 % |
  | Relief Refinance con LTV <= 80 | 100 % |
  | Resto de préstamos | 0,0-0,2 % |

- La ausencia depende del programa, no del LTV. La regla inicial contaba como fallo de calidad los nulos de las
  Relief Refinance con LTV <= 80, y W1 medía su peso en el vintage.
- Subir el umbral habría ocultado también un fallo real en los préstamos normales, donde casi no hay nulos.
- **Coste:** W1 ya no vigila el DTI de este grupo. Si una release futura empezara a informarlo, no avisaría.
- **Consecuencia para la Fase 2:** es un nulo estructural y necesita un tratamiento explícito. Imputar la mediana
  inventaría un dato, y eliminar las filas quitaría el grupo entero. Opciones por evaluar: categoría "sin DTI" en un
  scorecard con WoE, indicador `is_relief_refinance` junto al valor imputado, o un modelo que admita nulos.

## Revisión tras la primera carga real (2026-12-21)

Decisiones tomadas al leer el informe de calidad (`reports/quality/`) con los vintages 1999-2025. Toda la evidencia es
agregada.

### 17. XX antes del primer pago: nulo estructural
**Descartado:** contarlo como estado desconocido.
- **Evidencia:** consulta agregada sobre interim, vintages 2024 y 2025. Los 13.530 meses `XX` caen todos antes del
  primer pago, uno por préstamo.
- Es el mes previo al primer pago. Hasta 09/2025 se informaba como `00`; tras el cambio de ciclo de 10/2025 llega como
  `XX`. El préstamo todavía no debía nada: no falta ningún dato.
- Contarlo inflaba W5 en 2025 y 2026, que avisaba por un cambio de formato y no por calidad.
- **Regla:** `XX` con `period < first_payment_date` es estructural, en cualquier fecha. W5 y las tablas de meses
  desconocidos cuentan solo los posteriores al primer pago.
- **Sin efecto en el target:** P2 ya excluye los snapshots anteriores al primer pago, y la ventana empieza en `t+1`.

### 18. W9: umbral relativo
**Descartado:** mantener "> 0".
- **Anomalía observada:** en el vintage 2008 hay menos de 10 préstamos cuyo año de `loan_id` no coincide con el del
  fichero. No se ha investigado más: son menos del 0,02 % del vintage y no afectan a ningún cálculo.
- Con "> 0", ese aviso aparecería en cada ejecución. Un aviso permanente enseña a ignorar los avisos (fatiga de
  alarmas). Con un umbral de 0,05 % (25 préstamos de 50.000) se sigue detectando un fallo sistemático, como
  un fichero cambiado de nombre.

### 19. W10: los indicadores de evento no tienen que empezar en la fecha esperada
**Descartado:** exigir el mes exacto también al forbearance y al desastre.
- El primer `disaster_flag = 'Y'` es de 2014-06 porque no hubo antes un desastre con préstamos de la muestra, no
  porque falte cobertura. Un indicador de evento solo aparece cuando ocurre el evento.
- Lo que sí sería un fallo es verlo **antes** de 01/2014, cuando el campo no existía. Esa es la regla.
- El forbearance sigue la misma regla por coherencia, aunque su primer caso coincida con la fecha esperada.
- El ELTV se calcula para todos los préstamos, así que debe empezar justo en 04/2017.

### 20. vantage_score: nulo estructural en todos los vintages
- **Evidencia:** el informe muestra un 0 % informado en cada vintage de 1999 a 2025. La hipótesis inicial, que solo se
  informara en los vintages recientes, no se cumple.
- Se declara estructural hasta el vintage 2025 (`VANTAGE_LAST_EMPTY_VINTAGE` en `quality_report.py`). Si una release
  futura lo informa en vintages nuevos, su cobertura se medirá con normalidad.
- **Pendiente:** el informe no distingue un campo vacío de un `9999`, porque ambos son nulos en interim. Conviene
  confirmarlo una vez con un recuento sobre raw.
- **Consecuencia para la Fase 2:** no es un predictor disponible. La puntuación de crédito es `classic_fico`.

### 21. Cruce con el índice de precios de la vivienda: zip3 o estado
**Descartado:** cruzar por `msa`.
- **Evidencia:** la cobertura de `msa` va del 44 % (vintage 2003) al 92 % según el vintage. Un nulo puede ser un
  préstamo fuera de un área metropolitana o un dato no disponible, y no se pueden separar.
- Cruzar por `msa` dejaría sin LTV actualizado a más de la mitad de algunos vintages, y no al azar: sobre todo a los
  préstamos rurales.
- **Consecuencia para la Fase 2:** el LTV actualizado usará el índice por `zip3` y, si falta, por `property_state`.

### 22. LGD de la Fase 4: ventana con pérdidas bien informadas
- **Evidencia:** la proporción de bajas con pérdidas (ZBC 02, 03, 09 o 15) que tienen `actual_loss` nulo, por año de
  baja: del 20 % al 30 % entre 2001 y 2004; del 5 % al 14 % entre 2008 y 2014; menos del 2 % desde 2015. En
  2026 son el 62 %, porque las bajas recientes aún no se han liquidado.
- Estimar la LGD con todas las bajas mezclaría pérdidas informadas con huecos que no son aleatorios: dependen del
  año y de si la liquidación ha terminado.
- **Consecuencia para la Fase 4:** fijar una ventana de años de baja con pérdidas bien informadas y excluir las
  bajas recientes que aún no se han liquidado. El corte exacto se decide con estos datos al empezar la fase.

## Precisiones al escribir los tests del target (2026-12-21)

Huecos de la SPEC encontrados al traducir §7 a tests, antes de implementar nada.

### 23. Historial de mora: solo desde el primer pago
**Descartado:** contar todo registro con estado conocido.
- Las variables `max_delinquency_12m`, `months_delinquent_12m` y `months_observed_12m` miran de `t-11` a `t`. Un
  préstamo con registros antes del primer pago tendría ahí meses con `00` (o `XX` desde 10/2025) que no describen
  ningún pago: todavía no se debía nada.
- Contarlos inflaría `months_observed_12m` con meses sin información y diría "al corriente" donde no había nada que pagar.
- Es coherente con P2 (decisión 8) y con la decisión 17: el mes previo al primer pago es estructural.
- **Consecuencia:** `months_observed_12m <= loan_age_months`. Caso V11.

### 24. `exclude_harp` con `is_harp` nulo: el préstamo se queda
**Descartado:** excluirlo por precaución.
- `is_harp` es nulo en una Relief Refinance sin LTV: no se puede saber si supera el 80 %.
- Excluir solo los HARP confirmados no descarta préstamos por un dato que falta. El caso afecta a pocos préstamos, y
  el parámetro está desactivado por defecto.
- **Coste:** con `exclude_harp: true` puede quedar dentro algún HARP real sin LTV. Caso P11.

### 25. Los parámetros del target se validan antes de implementar el target
**Descartado:** dejar la validación pendiente junto con el resto del target.
- Los bloques nuevos de `configs/phase1.yaml` no pueden añadirse sin el código que los lee: `load_config` rechaza las
  claves desconocidas, que suelen ser erratas.
- S05 y S06 son errores de configuración, no del cálculo del target. Por eso están en `test_config.py` y ya pasan.
- Cada mensaje de error nombra la clave que falla. Así, el test comprueba que se rechaza por el motivo que prueba
  el caso y no por otro.

## Precisiones al implementar el target (2026-12-21)

Decisiones de implementación de `data/target.py`. No cambian la definición de SPEC §4: dicen cómo se calcula.

### 26. Ventanas medidas en meses de calendario (`RANGE`), no en registros (`ROWS`)
**Descartado:** `ROWS BETWEEN 1 FOLLOWING AND 12 FOLLOWING` y `ROWS 11 PRECEDING`.
- `ROWS` cuenta registros. Con un hueco en los datos, los 12 registros siguientes llegan más allá de t+12, y los 12
  anteriores, más atrás de t-11. Un default en t+13 contaría como uno en la ventana.
- `RANGE BETWEEN INTERVAL 1 MONTH FOLLOWING AND INTERVAL 12 MONTH FOLLOWING`, sobre `period` con día 1, mide meses
  exactos aunque falten registros.
- La regla absorbente (P4) sí usa `ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`: es un acumulado de todo el
  pasado, así que los huecos no cambian el resultado.
- **Cómo se protege:** si se cambia a `ROWS`, fallan A12 y A13 (ventana futura) y
  `test_past_window_is_measured_in_months_not_records` (ventana pasada; ningún caso de §7 tiene huecos en el pasado).

### 27. Meses desconocidos = meses por resolver − meses con estado conocido
**Descartado:** generar un calendario completo por préstamo y cruzarlo con los registros.
- Meses por resolver: de t+1 a t+12, o hasta el mes anterior a la baja si la hay. Los meses de esa resolución que
  no tienen un registro con estado conocido son `XX` o huecos: R3 los cuenta juntos con una sola resta.
- Las desapariciones no llegan a esta resta, porque R2 va antes.
- Evita multiplicar las filas: con 76 M de registros, un calendario por préstamo sería mucho más grande que los datos.

### 28. El embudo lista las fechas con candidatas
- `funnel_{v}.csv` tiene una fila por `snapshot_date` con al menos una candidata. Una fecha válida sin ningún préstamo
  vivo no aparece: no tiene nada que contar.
- El calendario empieza en el primer periodo de los vintages cargados, así que en la práctica coinciden.

## EDA (2026-12-21)

Decisiones de `data/eda.py` (SPEC §8). El EDA no cambia el target: decide cómo leerlo.

### 29. `representative_from`: primera fecha con al menos 4 vintages que pesan un 5 % o más
**Descartado:** una fecha elegida a ojo; o una regla de madurez (≥ 25 % de la cartera con más de 36 meses).
- SPEC §2.1 dice "cuando ya haya varios vintages anteriores cargados". La regla lo traduce a algo medible sobre la
  **cartera viva** (interim: registro en `t` y sin baja), no sobre las filas de la tabla, que ya han pasado los filtros.
- **Por qué 4 y 5 %:** con menos de 4 vintages con peso, la tasa de una fecha es la de una o dos cohortes muy
  jóvenes, que casi no impagan. Un 5 % evita que cuenten vintages residuales; con 27 vintages, un reparto uniforme
  daría un 3,7 % a cada uno, así que el umbral exige un peso real.
- **Por qué no la regla de madurez:** las olas de refinanciación (2001-2003, 2012, 2020-2021) rejuvenecen la cartera
  de golpe. Una regla de antigüedad podría no cumplirse hasta muy tarde o dejar de cumplirse después, y
  `representative_from` es un corte único.
- La regla es una constante del EDA (`MIN_VINTAGES`, `MIN_SHARE`) y no un parámetro: describe cómo se mira la tabla.
  El valor que resulta sí va a `configs/phase1.yaml`, porque lo usarán las fases siguientes.
- **Proceso en dos pasos:** el script sugiere el valor; se fija en configs/ tras revisar la figura d con los datos
  reales.
- **Valor fijado: `2002-03`** (EDA del 2026-12-21, vintages 1999-2025, `reports/eda/portfolio_composition.csv`):

  | Snapshot | Préstamos vivos | Vintages | Vintages ≥ 5 % | Cuota máx. (%) | Antigüedad media (meses) |
  |---|---|---|---|---|---|
  | 2001-09 | 106.328 | 3 | 3 | 37,51 | 15,4 |
  | 2001-12 | 106.015 | 4 | 3 | 39,43 | 16,5 |
  | **2002-03** | **111.180** | **4** | **4** | **41,40** | **17,1** |
  | 2002-06 | 118.053 | 4 | 4 | 38,29 | 18,1 |

  En 2001-12 ya aparece un cuarto vintage, pero aún pesa menos del 5 %; en 2002-03 lo supera. **Estable:** desde
  entonces la regla se cumple en todas las fechas hasta 2025-06: 4 vintages con peso durante 2002 y nunca menos de 5
  desde 2003-03 (mínimos en 2013-12 y 2024-09 a 2025-03). El corte único no depende de una fecha frontera.
- **Qué implica:** quedan fuera de la interpretación las 12 fechas de 1999-2001, con una cartera de 1 a 3 cohortes
  con peso, muy jóvenes (antigüedad media de 1 a 16,5 meses). La crisis de 2008-2009 y la COVID quedan dentro.
- **Límite conocido: en 2002-03 la antigüedad media es de 17 meses,** muy por debajo de una cartera madura (unos
  48 meses en 2012-2015 y entre 47 y 63 desde entonces), y la cuota máxima sigue en el 41 %. Los préstamos
  hipotecarios impagan sobre todo entre el segundo y el quinto año, así que las tasas de 2002-2005 salen de una
  cartera que aún no ha llegado a su edad de más riesgo. La regla quita lo claramente no representativo, pero no
  iguala la madurez.
- **Sensibilidad prevista para la Fase 3: inicio en `2013-03`** (`snapshots.sensitivity_from`). Es la primera
  fecha en la que **la antigüedad media varía menos de 1 mes respecto a la del mismo trimestre del año anterior**:

  | Snapshot | 2009-03 | 2010-03 | 2011-03 | 2012-03 | 2012-12 | **2013-03** | 2014-03 |
  |---|---|---|---|---|---|---|---|
  | Antigüedad media (meses) | 39,0 | 42,6 | 45,2 | 47,6 | 48,3 | **48,3** | 47,6 |
  | Cambio en un año | +4,6 | +3,6 | +2,6 | +2,4 | +1,3 | **+0,7** | −0,7 |

  Después sigue moviéndose, pero dentro de una banda (47-63 meses) y por las olas de prepago, no por la entrada de
  cohortes nuevas. Como `representative_from`, es un corte único: la primera vez que se cumple.
  - **Cómo se usará:** el satélite se estima con `representative_from` y se vuelve a estimar desde
    `sensitivity_from`. Si los coeficientes macro cambian mucho, la inmadurez de 2002-2012 pesa en el resultado.
  - **Cuidado al leerla:** desde 2013-03 queda fuera la crisis de 2008-2009, el único episodio de estrés sin
    moratorias. La muestra corta solo tiene la COVID, distorsionada por la ayuda (decisión 4). Por eso es una
    prueba de robustez y no la estimación principal.
- **Coste:** las filas anteriores siguen en la tabla (SPEC §2.1). Excluirlas del entrenamiento es una decisión de la
  Fase 2.

### 30. Embudo por año desde los CSV publicados
**Descartado:** repetir la clasificación del target en el EDA, o añadir otra salida al target.
- Los CSV del embudo están enmascarados, pero cada fecha publica sus candidatas: `candidatas − celdas visibles` es
  exactamente lo oculto. Se acumula en una categoría *ocultas* y no se descubre nada que no se pueda calcular con
  el CSV.
- Al sumar fechas, un préstamo puede aparecer en varias (hasta 4 por año con snapshots trimestrales). Para volver a
  proteger cada celda anual se usa la cota inferior de préstamos, `filas / fechas`: es la suposición prudente.
- Evita repetir la parte más lenta del proceso y no cambia las salidas del target (SPEC §4.6).

## Detalles fijados al redactar

Completan las decisiones anteriores. Los cuatro primeros se comunicaron en la entrevista.

1. **Fecha:** último mes de cada trimestre; la ventana empieza en `t+1`.
2. **Prioridad:** un default observado gana a una salida en el mismo mes y a los meses desconocidos.
3. **Tras una baja con código,** los meses siguientes no son desconocidos.
4. **Hueco o desaparición:** si el préstamo reaparece, son meses desconocidos; si no, es una salida ambigua.
   Sin esta distinción, las decisiones 7 y 13 se contradirían.
5. **Fechas con día 1,** para sumar meses sin problemas de fin de mes.
6. **Mora en dos columnas** (código y meses), para no mezclar `RA` con números ni perder `09` y `99`.
7. **Antigüedad desde el primer pago,** porque el campo oficial se reinicia al modificar el préstamo.
8. **`in_forbearance` nulo antes de 2014:** un 0 afirmaría que no había ayuda, cuando no se sabe.
9. **`is_disaster_delinquency` separado de `in_forbearance`,** porque la exención tiene dos causas distintas.
10. **Solo se admite un horizonte de 12 meses,** para que `default_12m` no guarde otra cosa.
