# Prueba de resistencia (*stress test*) de una cartera hipotecaria con datos de Freddie Mac

[![tests](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml/badge.svg)](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml)

> **In English.** An end-to-end credit-risk stress test of a US mortgage portfolio built on the Freddie Mac
> Single-Family Loan-Level Dataset (Release 48, 1999-2025 vintages). Three of five phases are finished.
> **Phase 1** turns the raw loan-level files into a typed, quality-checked modelling table with a 12-month default
> target, with explicit, tested rules for forbearance, absorbing default and right-censoring. **Phase 2** builds a
> 12-month PD model: two WoE logistic scorecards (loans up to date and loans in arrears), validated in time and out of
> time against thresholds fixed beforehand. **The validation verdict is REJECTED, and it is reported as such:** the
> model does not overfit (Gini 61.6 % on unseen loans from the same years), but out of time it ranks up-to-date loans
> below the required minimum (52.4 % against 60 %), and the score distribution of loans in arrears shifts too much
> (PSI 0.36 against 0.25). A LightGBM challenger shows why: the scorecard left out past-delinquency information that
> was in the data. The scorecard is kept as champion with its limits documented, and its successor is pre-registered.
> **Phase 3** builds a macro satellite model that should turn unemployment and house prices into defaults. **It is also
> REJECTED, in both segments:** for loans up to date the unemployment effect cannot be told apart from zero and the model
> predicts unseen periods worse than the historical mean; both segments give a severe scenario milder than the baseline
> at some point. The pre-registered fallback is used instead: the path observed in 2007-2011. So scenario unemployment
> plays no role, and the Fed's severe scenario and the 2007-2011 replay differ only through house prices. One change was
> made after seeing the results (the fallback now starts at today's level), and both versions are published. Next: Monte
> Carlo losses (Vasicek) and a final report. Only code, synthetic fixtures and small-cell-suppressed aggregates are
> published, never loan-level data. The documentation is in Spanish.

## En resumen

- **La pregunta:** si la economía empeora, ¿cuánto pierde una cartera hipotecaria? Van tres fases de cinco: los datos,
  el modelo que estima la probabilidad de impago de cada hipoteca y el que debía ligarla a la economía. Las pérdidas se
  calcularán en la Fase 4.
- **El modelo de la Fase 2 no supera su propia validación.** Con hipotecas nuevas de los mismos años funciona igual de
  bien; en los años siguientes ordena peor el riesgo de lo exigido. Se sabe en buena parte por qué: faltaba información
  que sí estaba en los datos, sobre todo si el cliente se retrasó hace poco.
- **El modelo de la Fase 3 tampoco supera sus pruebas,** en ninguno de los dos grupos de hipotecas. En las que van al
  corriente no se ha podido medir de forma fiable cuántos impagos añade el paro, y en los dos grupos el modelo llega a
  dar menos impagos en la recesión severa que en el caso normal. En su lugar se usa lo que pasó en la crisis de 2007 a
  2011, que era el plan de reserva escrito de antemano.
- **Un cambio se hizo después de ver los resultados,** y se dice: el plan de reserva, tal como estaba escrito, daba al
  principio menos impagos en la crisis que en el caso normal.
- **Los listones no se han movido.** Las reglas de aceptación se fijaron antes de ver cada resultado, y los dos
  rechazos se publican con todo su detalle.

## Términos que conviene conocer

| Término | Qué significa en este proyecto |
|---|---|
| **Impago** (*default*) | Una hipoteca impaga cuando acumula tres cuotas sin pagar (90 días o más de retraso), cuando el banco se queda con la vivienda o cuando la hipoteca se cierra con pérdidas. |
| **Tasa de impago a 12 meses** | De las hipotecas que siguen vivas en una fecha y no han impagado antes, el porcentaje que impaga durante los 12 meses siguientes. |
| **Fecha de observación** (*snapshot*) | El momento en que se "fotografía" la cartera. Se usa el último mes de cada trimestre: marzo, junio, septiembre y diciembre. |
| **Cosecha** (*vintage*) | El año en que se concedió la hipoteca. |
| **Cartera viva** | Las hipotecas que, en una fecha dada, todavía no se han devuelto ni cerrado. |
| **Antigüedad** | Los meses transcurridos desde la primera cuota de la hipoteca. |
| **Moratoria** (*forbearance*) | Un acuerdo por el que el banco permite al cliente dejar de pagar durante un tiempo sin tratarlo como impago. En 2020 se concedieron de forma masiva por la COVID. |
| **Definición principal y definición estricta** (`main` y `strict`) | La principal **no** cuenta como impago el retraso acumulado durante una moratoria o tras un desastre natural; la estricta cuenta cualquier retraso de 90 días o más. Se calculan las dos para medir cuánto cambia el resultado. |
| **Puntos porcentuales** (pp) | La diferencia entre dos porcentajes. Pasar del 1 % al 3 % es una subida de 2 puntos porcentuales. |

Otros términos técnicos que aparecen más abajo:

| Término | Qué significa |
|---|---|
| **Freddie Mac** | Agencia hipotecaria de Estados Unidos, bajo control público, que compra hipotecas a los bancos. Publica el historial mensual de una muestra de ellas. |
| **Probabilidad de impago** (PD, *probability of default*) | La probabilidad de que una hipoteca impague en un plazo dado. Es lo que estima un modelo de riesgo de crédito. |
| **Prueba de resistencia** (*stress test*) | Cálculo de cuánto perdería una cartera si la economía empeorase según un escenario adverso fijado de antemano. |
| **Modelo satélite** | Modelo que relaciona la probabilidad de impago con variables de la economía (paro, tipos de interés, precio de la vivienda). |
| **Variable objetivo** (*target*) | Lo que el modelo aprende a predecir. Aquí es `default_12m`: 1 si la hipoteca impaga en los 12 meses siguientes y 0 si no. |
| **Tabla de modelización** | La tabla con una fila por hipoteca y fecha de observación, sus características en esa fecha y la variable objetivo. |
| **LTV, DTI y FICO** | Relación entre el préstamo y el valor de la vivienda (*loan-to-value*), entre las deudas y los ingresos del cliente (*debt-to-income*) y puntuación de solvencia del cliente. |
| **Análisis exploratorio** (EDA, *exploratory data analysis*) | Tablas y gráficos agregados para entender los datos antes de modelizar. |
| **Supresión de celdas pequeñas** | Ocultar cualquier recuento de menos de 10 hipotecas, para que nadie pueda identificar préstamos concretos. |

Y los de la Fase 2, para leer los resultados del modelo:

| Término | Qué significa |
|---|---|
| **Scorecard** (tarjeta de puntuación) | Un modelo que da puntos por cada característica de la hipoteca y los suma. Más puntos, menos riesgo. Se puede leer y discutir línea a línea, y por eso la usan los bancos. |
| **Al corriente y en mora** (`current` y `delinquent`) | Hipotecas sin cuotas atrasadas y con una o dos. Cada grupo tiene su propia scorecard. |
| **Gini** | Mide si el modelo **ordena** bien: si da más riesgo a las que luego impagan. 0 % es ordenar al azar y 100 %, acertar siempre. |
| **O/E** (observado entre esperado) | Mide si el modelo acierta el **nivel**: impagos reales entre impagos previstos. 1 es acertar en media; 2, que hubo el doble de los previstos; 0,5, la mitad. |
| **PSI** | Mide cuánto ha cambiado el reparto de la cartera entre los grados de riesgo desde que se construyó el modelo. Por debajo de 0,1 es estable; por encima de 0,25, el cambio es grande. |
| **Dentro y fuera de tiempo** (*in-time* y *out-of-time*, OOT) | Dentro: hipotecas que el modelo no ha visto, de los mismos años con los que se construyó. Fuera: años posteriores. Lo segundo es más difícil y se parece más al uso real. |
| **Modelo retador** | Un segundo modelo, más flexible y menos interpretable, que se compara con el principal para saber qué le falta. |
| **Préstamo curado** | Una hipoteca que tuvo cuotas atrasadas y se ha puesto al día. |
| **Prerregistro** | Escribir y fechar qué se va a probar y qué contará como éxito **antes** de ver el resultado, para no acomodar la regla a lo que salga. |

Y los de la Fase 3:

| Término | Qué significa |
|---|---|
| **Índice del ciclo** | Cuánto más (por encima de 0) o menos (por debajo) se impagó en cada trimestre de lo que preveía la scorecard, una vez descontadas la antigüedad de las hipotecas y su año de concesión. |
| **Escenario base y adverso** | Dos futuros de paro y precios de la vivienda que publica la Reserva Federal para sus pruebas de resistencia: el previsto y una recesión severa. |
| **Repliegue** | Lo que se hace si el modelo no pasa sus pruebas, escrito antes de verlas: usar lo que pasó en la crisis de 2007 a 2011. |

## Objetivo

Responder a la pregunta que se hace cualquier banco o supervisor: **si la economía empeora, ¿cuánto pierde una
cartera hipotecaria?** El proyecto reproduce, a escala de proyecto de portfolio, la cadena de modelos que usan los
equipos de riesgo de crédito de los bancos y las consultoras que los revisan:

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Carga de los datos, controles de calidad y tabla de modelización con la variable objetivo `default_12m` | **Terminada** |
| 2 | Modelo de probabilidad de impago a 12 meses, con LTV actualizado con un índice de precios de la vivienda (FHFA), validación fuera de tiempo y modelo retador | **Terminada**, con el modelo **rechazado** en su validación |
| 3 | Modelo satélite: cómo se desvían los impagos de lo previsto por el modelo según el paro y el precio de la vivienda (los tipos de interés, como prueba de sensibilidad) | **Terminada**, con el modelo **rechazado**: se usa el repliegue |
| 4 | Escenarios base y adverso, y simulación de pérdidas (Monte Carlo con el modelo de Vasicek): pérdida esperada, VaR al 99,9 % y *expected shortfall* | |
| 5 | Informe final | |

**Por qué interesa en consultoría de riesgos:**
- **NIIF 9** (*IFRS 9*), la norma contable de provisiones, obliga a los bancos a estimar la probabilidad de impago
  a 12 meses (préstamos sin problemas, *stage 1*) y durante toda la vida del préstamo (préstamos con más riesgo,
  *stages 2* y *3*), teniendo en cuenta cómo puede evolucionar la economía. La tabla de la Fase 1 sirve para la
  primera y, gracias a las fechas de observación trimestrales, también para la segunda.
- **Pruebas de resistencia de los supervisores** (la Autoridad Bancaria Europea, EBA, y la Reserva Federal con
  CCAR/DFAST): el modelo satélite traduce un escenario económico a probabilidades de impago estresadas.
- **Validación de modelos:** cada regla de la variable objetivo está escrita, justificada y comprobada con una
  prueba automática. El modelo se examina con condiciones fijadas de antemano, y el resultado se publica aunque sea un
  rechazo.

## Fase 3: el modelo satélite

> Cifras de la muestra, con la definición principal de impago. Salen de [reports/satellite/](reports/satellite/); el
> informe completo es [satellite_report.md](reports/satellite/satellite_report.md), las reglas están en
> [SPEC_fase3.md](docs/SPEC_fase3.md) y la lectura de los resultados, en la
> [decisión 0003](docs/decisions/0003-modelo-satelite.md).

La scorecard de la Fase 2 ordena hipotecas, pero su nivel no se mueve con la economía. El modelo satélite tenía que decir
**cuántos impagos más o menos de lo previsto habrá según el paro y el precio de la vivienda.** Se hizo en dos pasos:
primero, el índice del ciclo de cada trimestre de 2002 a 2025; después, una regresión de ese índice sobre el paro (su
nivel y cuánto cambia) y la subida de los precios, con 86 trimestres (los de la COVID, aparte). Antes de estimar se
escribieron las pruebas que tenía que pasar.

### El veredicto: RECHAZADO en los dos grupos

| Prueba, fijada antes de ver los resultados | Al corriente | En mora |
|---|---|---|
| Más paro significa más impagos, con suficiente certeza estadística | **No cumple** | Cumple |
| El precio de la vivienda no empuja al revés de lo esperado | Cumple | Cumple |
| Predice periodos que no ha visto mejor que suponer "lo de siempre" | **No cumple** | Cumple |
| Sin haber visto 2007-2011, predice que los impagos suben en la crisis | **No cumple** | Cumple |
| Recoge al menos dos tercios de la subida de la crisis | Cumple | Cumple |
| El escenario adverso nunca da menos impagos que el base | **No cumple** | **No cumple** |

- **En las hipotecas al corriente,** que son casi toda la cartera, el fallo es de fondo. Desde 2021 se ha impagado cada
  vez más respecto a lo que preveía la scorecard, con el paro bajo y los precios altos, y el modelo no lo explica.
- **En las que ya deben cuotas** falla solo la última prueba, al final del horizonte: en el escenario de la Reserva
  Federal el paro ya está bajando y los precios recuperándose más deprisa que en el base.
- **Ojo con un supuesto.** Si no se distingue entre años de concesión, el efecto del paro sí pasaría la primera prueba en
  las hipotecas al corriente. Los datos no permiten saber qué supuesto es el correcto, y el elegido se fijó de antemano.

### Qué se usa en su lugar

**Lo que pasó en 2007-2011.** En el adverso, el índice repite la senda de aquella crisis, empezando desde el nivel de hoy.
En el base, pasa del nivel de hoy a la media histórica. En las hipotecas al corriente, en su peor momento (la observación
de marzo de 2028) el adverso da unas **dos veces y media** los impagos del base, sin contar todavía el efecto de los
precios. El primer año se separan poco.

Esto tiene una consecuencia importante: **el paro de cada escenario ya no interviene.**

- El adverso de la Reserva Federal y la repetición de 2007-2011 usan **el mismo índice**. Un adverso con el doble de paro
  daría el mismo.
- En la probabilidad de impago solo se diferenciarán por **el precio de la vivienda**, que entra en la scorecard a través
  del LTV: el adverso de la Reserva Federal baja los precios hasta un 30 % y la repetición, un 14 %.
- Sirve para estimar qué pasaría en una crisis **como la de 2007**, no para comparar escenarios de paro distintos.

![Índice del ciclo observado y por escenario, al corriente y en mora](reports/satellite/scenario_index.png)

*Índice observado y, desde finales de 2025, lo que aplica cada escenario. El adverso de la Reserva Federal no se ve porque
coincide exactamente con la línea de la repetición. En punteado, el adverso tal como se fijó antes de ver los resultados.*

**Lo que la Fase 3 sí aporta.** Lo rechazado es la segunda etapa, la que liga el índice con la economía. La Fase 4
recibe además:

- **El efecto de la antigüedad.** En las hipotecas al corriente el riesgo sube con los años: a igual perfil y momento,
  una de diez años o más impaga casi el doble que una en su primer año. En las que ya deben cuotas apenas cambia. Durante
  el escenario, las hipotecas envejecen trimestre a trimestre.
- **El efecto del año de concesión:** las concedidas hasta 2008 impagan más que la media y las posteriores, menos.
- **El ajuste de las ayudas,** calculado aparte: con pagos aplazados, las que estaban al corriente impagan bastante más
  que el resto, y las que ya debían cuotas, bastante menos.

Con dos cautelas. El tamaño de los dos primeros depende del supuesto sobre los años de concesión, y ninguno pasó por
pruebas de aceptación como las de la segunda etapa. El ajuste de las ayudas sale de un solo episodio y, en las hipotecas
al corriente, de 88 impagos.

### Un cambio hecho después de ver los resultados

El repliegue escrito de antemano copiaba el índice de 2007-2011 tal cual. Esa crisis empezó desde un nivel muy bajo y hoy
está bastante más alto, así que **el escenario adverso arrancaba por debajo del base**: daba menos impagos en una recesión
severa que en el caso normal. Fue un error al planificar.

Se corrigió **después de ver los resultados**: ahora arranca en el nivel de hoy y se acerca a la senda de la crisis en unos
dos años, con la misma regla que ya se usaba para el resto. No cambia el veredicto, ningún criterio ni ningún
coeficiente. Las dos versiones están publicadas, las salidas originales quedaron antes en el repositorio (commit
`9223b47`) y las opciones descartadas, en la [decisión 0003](docs/decisions/0003-modelo-satelite.md).

### Comparando estados

Como casi todo lo que se sabe del efecto de la economía sale de una sola crisis, se repitió la regresión comparando estados
entre sí. **La dirección es la esperada:** más paro, más impagos; más subida de precios, menos. Pero al quitar lo que pasó
a la vez en todo el país, **el efecto de que el paro suba se reduce mucho,** así que parte de la relación nacional puede
venir de otras cosas que ocurrieron al mismo tiempo. No es una prueba independiente (son las mismas hipotecas) y no decide nada.

### Lo que no se puede concluir

- **Por qué se impaga más que antes** respecto a lo que prevé la scorecard. Puede ser el efecto bloqueo tras la subida de
  tipos de 2022, la inflación o el fin de las ayudas; no se ha comprobado ninguna, y parte de la subida depende de cómo se
  reparte entre año de concesión y momento.
- **Cuánto evitaron las ayudas de la COVID.** Entre mediados de 2019 y de 2020 el índice quedó muy por debajo de la
  relación histórica, pero la comparación no sirve para medir su efecto.
- **Que el paro pese sin la crisis de 2008.** Usando solo datos desde 2013, su efecto no se distingue de cero en ningún
  grupo.

El modelo tiene un examen pendiente, escrito de antemano, con datos desde mediados de 2026. Aprobarlo no revierte el
rechazo.

## Fase 2: el modelo de probabilidad de impago

> Cifras de la muestra, con la definición principal de impago. Todas salen de
> [reports/pd_model/](reports/pd_model/); el informe completo es
> [validation_report.md](reports/pd_model/validation_report.md), y
> [validacion_pd.md](docs/validacion_pd.md) explica cómo leer cada medida.

### Qué mira el modelo

Son dos scorecards, porque una hipoteca que ya debe una cuota es un caso muy distinto de otra al corriente: en los datos
con los que se construyó el modelo impagan a 12 meses el 33 % de las primeras y el 0,7 % de las segundas.

| Grupo | Características que usa |
|---|---|
| Al corriente | LTV actualizado, FICO, número de titulares (uno, o dos o más) y DTI |
| En mora | LTV actualizado, meses de atraso y DTI |

Se construyó con los años 2002 a 2018 y el 25 % de las hipotecas. Las demás características candidatas se quedaron
fuera por reglas escritas antes de empezar: separaban poco, repetían información o casi no mejoraban el orden.

### El veredicto: RECHAZADO

| Condición, fijada antes de ver los resultados | Resultado |
|---|---|
| **A1.** Funcionar igual con hipotecas no vistas de los mismos años | **Cumple** las 34 comprobaciones |
| **A2.** Mantener el orden y la estabilidad en los años posteriores | **No cumple:** el PSI de las hipotecas en mora es 0,36 y el máximo es 0,25 |
| **A3.** Gini de al menos el 60 % en las hipotecas al corriente, dentro y fuera de tiempo | **No cumple:** 61,6 % dentro de tiempo, pero **52,4 %** fuera |

| Gini | Construcción (2002-2018) | Hipotecas no vistas (2002-2018) | Moratoria (2019-12 a 2021-03) | Años posteriores (2021-06 a 2025-06) |
|---|---|---|---|---|
| Al corriente | 62,1 % | 61,6 % | 35,5 % | **52,4 %** |
| En mora | 43,3 % | 45,0 % | 9,8 % | 35,7 % |
| Toda la cartera | 75,5 % | 74,9 % | 71,0 % | 74,9 % |

- **No es un modelo que haya memorizado los datos:** acierta igual con hipotecas que nunca vio. Lo que cambia es la
  época.
- **El 74,9 % de toda la cartera no debe tranquilizar.** Es alto porque distinguir a quien ya debe cuotas de quien no
  es fácil. El fallo está dentro del grupo al corriente, que es casi toda la cartera.
- **En la moratoria, la mora dejó de significar lo mismo.** Muchos clientes dejaron de pagar con permiso y después no
  impagaron, así que "deber cuotas" ya casi no separaba. Eso desordena al grupo en mora en 2020 y 2021. Su PSI baja
  después: 0,12 en 2024 y 0,08 en 2025.

![Gini por año de las hipotecas al corriente y en mora, con el mínimo exigido del 60 %](reports/pd_model/gini_by_year.png)

### El nivel: acierta en media, no año a año

El modelo se construyó con años tranquilos y una crisis a la vez, así que su nivel es el de la media de todos. La figura
enseña qué habría pasado de verdad: hasta 2018, cada año se predice con un modelo que solo conoce los anteriores.

En 2009, la predicción para las hipotecas al corriente era del 0,6 %, y la realidad fue más del triple. En los años
tranquilos ocurre lo contrario: de mediados de 2021 a mediados de 2025 hubo unos 7 impagos por cada 10 previstos.

**Era lo esperado, y fue el punto de partida de la Fase 3.** El modelo ya tiene en cuenta el precio de la vivienda a
través del LTV, pero eso solo recoge una parte de la crisis. El modelo satélite intentó explicar el resto a partir del O/E
de cada trimestre ([la serie](reports/pd_model/oe_by_quarter_main.csv)), que en las hipotecas al corriente va de 0,28 en
junio de 2020 a 2,60 en marzo de 2009. No superó sus pruebas ([arriba](#fase-3-el-modelo-satélite)).

![Probabilidad de impago media prevista y tasa real por año](reports/pd_model/calibration_by_year.png)

### Por qué falla: el diagnóstico del retador

Para saber qué le falta a la scorecard se entrenó un modelo más flexible (LightGBM), con la forma de interpretar el
resultado escrita de antemano. Con toda la información candidata llega al 65,7 % de Gini en los años posteriores, 13,3
puntos más que la scorecard:

| De dónde sale la ventaja (al corriente, 2021-06 a 2025-06) | Puntos de Gini |
|---|---|
| Combinar mejor las mismas características | +1,6 |
| Usar más características, sin el historial de atrasos | +3,0 |
| Añadir el historial de atrasos de los últimos 12 meses | +8,7 |

**Conclusión: Mixto**, el nombre que la regla daba a los casos sin una sola causa. Lo que más pesa es el historial: la
scorecard no ve que un cliente al corriente se retrasó hace pocos meses, y les da a esos préstamos curados una
probabilidad demasiado baja. **La información estaba en los datos y el proceso de selección la dejó fuera.** El reparto
depende del orden en que se añade cada parte.

El retador no sustituye a la scorecard. Se entrenó para diagnosticar, puede deducir la época a partir de otras
características, y cambiar de modelo después de ver quién gana es justo lo que el prerregistro quería evitar.

![Diferencia de Gini entre cada retador y la scorecard, por muestra y por año](reports/pd_model/challenger_gap.png)

### Qué se hace con un modelo rechazado

**Se mantiene, con sus límites por escrito** ([decisión 73](docs/decisions/0002-modelo-pd.md)). Los umbrales no se
bajan y el rechazo lo acompaña en las fases siguientes.

- **Para qué sirve:** en una prueba de resistencia importa sobre todo **cuántas** hipotecas impagan en total, y ese
  nivel lo ajusta la Fase 3 (con el repliegue, porque su modelo tampoco pasó sus pruebas).
- **Para qué no sirve:** para decidir sobre clientes concretos, ni para repartir la pérdida con detalle entre grados,
  estados o cosechas. En un banco necesitaría un plan de corrección y límites de uso.
- **Por qué no se arregla ya:** los años que sirven de examen ya se han mirado. Un modelo corregido ahora parecería
  mejor sin poder demostrarlo. Su sucesor está
  [prerregistrado](docs/scorecard_v2_prerregistro.md), con las variables que añadirá y el examen que tendrá que pasar
  con datos que aún no existen.

### Una hipótesis propia que los datos no apoyaron

En los años de construcción, las hipotecas en su primer año impagan mucho menos de lo que predice el modelo, y las de
más edad, más. Se había escrito que lo segundo se debía a la crisis: las hipotecas de 2005 a 2007 tenían esa edad cuando
llegó. Se fijó la regla para comprobarlo, se publicó y después se hizo la consulta. **Los datos no apoyan esa
explicación:** al comparar hipotecas del mismo trimestre, el O/E de las que están en sus años 2 a 6 sigue siendo un 26 %
mayor que el de las que están en el año 1. Lo del primer año sí se repite en todas las épocas. Por eso la Fase 3
controla la edad y la cosecha ([lectura completa](docs/decisions/0002-modelo-pd.md)).

## Fase 1: tres hallazgos sobre los datos

> Cifras del análisis exploratorio ([reports/eda/](reports/eda/)) con todos los datos: cosechas de 1999 a 2025,
> historial hasta junio de 2026 y fechas de observación trimestrales desde marzo de 1999 hasta junio de 2025. Son
> tasas de la **muestra**, que no tiene en cuenta cuántas hipotecas se concedieron cada año (ver
> [Datos y licencia](#datos-y-licencia)).

1. **La forma de definir el impago cambia qué crisis parece peor.** Con la definición
   estricta, el máximo de la serie (4,09 % en marzo de 2020) supera al de la crisis
   financiera (3,39 % en marzo de 2009, con la definición principal). Cuando se excluyen
   los retrasos acumulados durante una moratoria, la COVID queda muy por debajo de 2008.

2. **Los retrasos durante las moratorias de la COVID no eran impagos reales.** De los
   préstamos que la definición estricta da por impagados en 2020 y 2021, solo entre un
   7 % y un 9 % acaban impagando de verdad. En las moratorias de 2014 a 2016, que se
   concedían a clientes con dificultades serias, esa proporción era del 55 al 66 %.

3. **Los huracanes se ven en los datos.** En 2017, la diferencia entre las dos
   definiciones se concentra en Puerto Rico, Florida y Texas, los territorios afectados
   por los huracanes María, Irma y Harvey.

### Tasa de impago a 12 meses en cada fecha de observación

La crisis de 2008 domina la serie con la definición principal: el máximo es un 3,39 % en
marzo de 2009. En el conjunto de 2009 la tasa fue del 3,13 %, frente al 0,6–0,9 % de los
años 2002 a 2006.

Hasta 2013 las dos definiciones dan exactamente lo mismo, porque Freddie Mac no informa
de las moratorias antes de 2014. A partir de ese año, la definición principal deja de
contar los retrasos acumulados durante una moratoria o tras un desastre natural, y la
diferencia se dispara con la COVID: la estricta llega al 4,09 % en marzo de 2020, por
encima del peor momento de 2009, mientras que la principal se queda entre el 0,38 % y el
0,43 % en 2019 y 2020 (frente al 2,2–2,4 % de la estricta). Las fechas de observación de
2019 ya cuentan, porque su año siguiente incluye 2020. En resumen: según cómo se defina
el impago, la crisis más reciente se lee de forma muy distinta.

![Tasa de impago a 12 meses por fecha de observación, definición principal y estricta](reports/eda/default_rate_by_snapshot.png)

### ¿Desde cuándo es representativa la cartera?

Los datos empiezan en 1999, así que entre 1999 y 2001 la cartera solo contiene
hipotecas de una a tres cosechas, todas muy recientes. Y las hipotecas recién
concedidas casi nunca impagan en sus primeros meses. Por eso se fija una fecha de
inicio (`representative_from`): la primera en la que al menos cuatro cosechas pesan
cada una un 5 % o más de la cartera viva. Esa fecha es **marzo de 2002**, con 111.180
hipotecas vivas y una antigüedad media de 17 meses. A partir de ahí la regla se cumple
siempre ([decisión 29](docs/decisions/0001-definicion-default-y-poblacion.md)).

Aun así, 17 meses de antigüedad media no corresponden a una cartera madura: no se
estabiliza hasta marzo de 2013, con 48 meses. Por eso la Fase 3 repitió el análisis
empezando en esa fecha, para comprobar que las conclusiones no dependen de la elección.

![Peso de cada cosecha en la cartera viva a lo largo del tiempo](reports/eda/portfolio_composition.png)

### ¿Dónde pesa más la exclusión de las moratorias?

Diferencia entre la tasa de impago con la definición principal y con la estricta, por
estado. La hipótesis inicial para 2017 apuntaba a Texas y Florida, por los huracanes
Harvey e Irma. Los datos la matizan: la mayor diferencia es la de Puerto Rico
(−4,22 puntos porcentuales, por el huracán María), seguida de Florida (−0,86) y Texas
(−0,32). En 2020 el efecto se extiende a todo el país: Nueva Jersey, Luisiana, Nueva
York, Texas y Florida registran diferencias de entre −2,4 y −2,7 puntos.

![Diferencia de la tasa de impago entre las dos definiciones, por estado](reports/eda/main_minus_strict_by_state.png)

### ¿Qué pasa cuando termina la moratoria?

Hay hipotecas que la definición estricta ya da por impagadas, porque acumularon tres cuotas atrasadas durante una
moratoria, pero que la principal sigue observando. Lo que les ocurre después mide el riesgo real al terminar la
moratoria: impagan entre el **55 y el 66 % en 2014–2016** (moratorias individuales, menos de 200 filas al año),
frente a solo un **7–9 % en 2020–2021** (27.337 y 38.643 filas). De las hipotecas que estaban en moratoria en una
fecha de observación de 2020, solo el 5,88 % impagó en los 12 meses siguientes según la definición principal.

Excluir esos retrasos evita, por tanto, un pico de impagos que no existió
([decisión 4](docs/decisions/0001-definicion-default-y-poblacion.md)). Pero el efecto de una moratoria cambia con la
época. En la Fase 2 se probó como variable (`in_forbearance`) y **no entró en el modelo**: en los años con los que se
construyó hay muy pocas moratorias y apenas separaba. Su efecto se trata en la Fase 3 con un ajuste aparte. La medida
es agregada: no distingue si el cliente se puso al día o pasó a aplazar las cuotas pendientes.

### Calidad de los datos y otros resultados

La carga completa pasó todos los controles que detienen el proceso (Q1–Q9) y **no generó ningún aviso** (W2–W10):
ver el [informe de calidad](reports/quality/quality_report.md). El recuento de hipotecas excluidas en cada fecha y
el motivo están en [reports/target/](reports/target/). Las tasas de impago por tramos de FICO, LTV y DTI, las curvas
de impago según la antigüedad y las exclusiones por año están en
[reports/eda/eda_report.md](reports/eda/eda_report.md).

## Cómo reproducirlo

Requisitos: Windows, macOS o Linux con [uv](https://docs.astral.sh/uv/), el gestor de entornos de Python. uv instala
Python 3.12 y las versiones exactas de las librerías que fija `uv.lock`; no hace falta tener otro Python.

1. **Descargar los datos.** Crear una cuenta gratuita en *Clarity*, el portal de datos de Freddie Mac
   ([página del conjunto de datos](https://www.freddiemac.com/research/datasets/sf-loanlevel-dataset)), aceptar las
   condiciones de uso y descargar los ficheros de muestra (*sample*) de la Release 48: de `sample_1999.zip` a
   `sample_2025.zip`.
2. **Colocarlos en `data/raw/`.** Descomprimir cada zip en `data/raw/sample_YYYY/` (o dejar los `.txt`
   directamente en `data/raw/`). Cada uno contiene `sample_orig_YYYY.txt` (datos de la concesión) y
   `sample_perf_YYYY.txt` (historial mensual de pagos).
3. **Instalar el entorno:**
   ```bash
   uv sync
   ```
4. **Carga de los datos**: pasa los ficheros de texto a Parquet, con cada columna en su tipo, y aplica los controles
   Q1–Q8 (`data/interim/`). Para desarrollar basta la lista `dev` (7 cosechas); los resultados usan la `full`:
   ```bash
   uv run python -m mortgage_stress_test.data.ingest --vintage-set full
   ```
5. **Informe de calidad** (`reports/quality/`):
   ```bash
   uv run python -m mortgage_stress_test.data.quality_report
   ```
6. **Tabla de modelización**, una ejecución por definición de impago (`data/processed/` y `reports/target/`):
   ```bash
   uv run python -m mortgage_stress_test.data.target --variant main
   uv run python -m mortgage_stress_test.data.target --variant strict
   ```
7. **Análisis exploratorio** (`reports/eda/`): figuras, tablas y `eda_report.md`. Muestra en pantalla la fecha de
   inicio (`representative_from`) que propone la regla.
   ```bash
   uv run python -m mortgage_stress_test.data.eda
   ```
8. **Datos externos de la Fase 2** (`data/external/`): el índice de precios de la vivienda de la FHFA y los tipos
   hipotecarios de FRED. Hace falta una
   [clave gratuita de FRED](https://fred.stlouisfed.org/docs/api/api_key.html) en un fichero `.env`, que no se sube al
   repositorio, con la línea `FRED_API_KEY=tu_clave`:
   ```bash
   uv run python -m mortgage_stress_test.pd.external
   ```
9. **Variables del modelo**, una ejecución por definición de impago:
   ```bash
   uv run python -m mortgage_stress_test.pd.features --variant main
   uv run python -m mortgage_stress_test.pd.features --variant strict
   ```
10. **Modelo, retador, validación y puntuación,** en este orden (`reports/pd_model/`). Un rechazo es un resultado, no
    un error: `pd.validate` termina bien aunque el modelo no pase.
    ```bash
    uv run python -m mortgage_stress_test.pd.train --mode full
    uv run python -m mortgage_stress_test.pd.train_challenger --mode full
    uv run python -m mortgage_stress_test.pd.validate --mode full
    uv run python -m mortgage_stress_test.pd.score --variant main
    uv run python -m mortgage_stress_test.pd.score --variant strict
    ```

    | Paso, en un portátil con 16 GB de memoria | Tiempo |
    |---|---|
    | `pd.train` | Unos 12 minutos (estimación por la hora de los ficheros) |
    | `pd.train_challenger` y `pd.validate` | Sin medir (ejecución con pausas) |
    | `pd.score` | Unos 4 minutos por definición (medido: 3 min 42 s y 4 min 10 s) |

    Para probar cambios, `--mode dev` usa menos hipotecas en los tres primeros. Sus resultados no se publican, y
    `pd.score` solo admite el modelo definitivo.
11. **Modelo satélite (Fase 3),** en este orden (`reports/satellite/`). Las reglas de aceptación se fijaron antes de
    estimar: si el modelo macro no las cumple, `satellite.fit` lo publica, usa el repliegue previsto y termina bien.
    ```bash
    uv run python -m mortgage_stress_test.satellite.external              # paro, precios y escenarios de la Fed
    uv run python -m mortgage_stress_test.satellite.index --variant main   # índice del ciclo (etapa 1)
    uv run python -m mortgage_stress_test.satellite.index --variant strict
    uv run python -m mortgage_stress_test.satellite.fit                    # regresión, criterios, estados e informe
    uv run python -m mortgage_stress_test.satellite.scenarios              # índice por escenario y overlay
    ```
    `satellite.external` usa la misma clave de FRED que el paso 8. Todo se ejecuta en unos minutos (estimación): el paso
    que más memoria pide es `satellite.fit`, hasta unos 2 GB, por el contraste por estado.
12. **Pruebas automáticas** (*tests*). No necesitan los datos reales: usan datos inventados (*fixtures*).
    ```bash
    uv run pytest -q                  # todas las pruebas
    uv run pytest -q -m "not slow"    # solo las rápidas
    uv run ruff check . && uv run ruff format --check .
    ```

Los parámetros (último mes con datos, cosechas, cuotas atrasadas que cuentan como impago, códigos de cierre con
pérdidas, frecuencia de las fechas de observación, umbrales de calidad) están en
[configs/phase1.yaml](configs/phase1.yaml), y los del modelo (muestras, periodos, forma esperada de cada variable,
umbrales del veredicto), en [configs/phase2.yaml](configs/phase2.yaml). Los del satélite (ventanas, variables,
criterios y escenarios), en [configs/phase3.yaml](configs/phase3.yaml). Se comprueban al arrancar.

## Datos y licencia

- **Fuente:** Freddie Mac Single-Family Loan-Level Dataset, Release 48 (octubre de 2026), ficheros de muestra:
  50.000 préstamos elegidos al azar por año de concesión. En total, 1.350.000 préstamos (27 cosechas de 50.000).
- **Las condiciones de uso de Freddie Mac prohíben redistribuir los datos.** Este repositorio no contiene ningún
  dato de préstamos: `data/` está en `.gitignore`, las pruebas usan datos inventados (`tests/fixtures/`) y en
  `reports/` solo hay agregados. Los modelos completos tampoco se publican, porque pueden describir a pocos préstamos.
- **Datos externos:** índice de precios de la vivienda de la FHFA y tipos hipotecarios de Freddie Mac (PMMS), a través
  de FRED (paso 8); paro nacional y por estado (FRED) y escenarios de la Reserva Federal (paso 11). Tampoco se incluyen.
- **Supresión de celdas pequeñas:** cualquier recuento de 1 a 9 préstamos se publica como `<10`, y se ocultan
  también (`*`) las celdas que permitirían deducirlo por diferencia. Las figuras siguen la misma regla: un valor
  oculto no se dibuja. Ningún fichero ni mensaje en pantalla contiene un identificador de préstamo (`loan_id`), y las
  pruebas lo comprueban.
- **La muestra no tiene en cuenta el volumen:** cada cosecha aporta unos 50.000 préstamos, se concedieran muchos o
  pocos ese año. Las tasas agregadas no son las de la cartera real de Freddie Mac.

## Decisiones clave

Las reglas están en [docs/SPEC.md](docs/SPEC.md), [docs/SPEC_fase2.md](docs/SPEC_fase2.md) y
[docs/SPEC_fase3.md](docs/SPEC_fase3.md), y su justificación, con las alternativas descartadas, en los registros de
decisiones de la [Fase 1](docs/decisions/0001-definicion-default-y-poblacion.md), la
[Fase 2](docs/decisions/0002-modelo-pd.md) y la [Fase 3](docs/decisions/0003-modelo-satelite.md).

**Fase 1, los datos:**

- **Qué es un impago** (decisiones 2–6): tres cuotas atrasadas, que el banco se adjudique la vivienda o que la
  hipoteca se cierre con pérdidas (códigos de cierre 02, 03, 09 y 15) en los 12 meses siguientes a la fecha de
  observación. Renegociar las condiciones del préstamo (una modificación) no es un impago.
- **El impago es definitivo** (*absorbente*, decisión 2): tras el primer impago, la hipoteca sale de la población
  aunque luego se ponga al día.
- **Moratorias y desastres naturales** (decisión 4): en `main`, el retraso acumulado durante una moratoria pactada
  no cuenta como impago; `strict` sirve para medir cuánto importa. Como el impago es definitivo, cada definición
  tiene su propia tabla (decisión 14).
- **Hipotecas que desaparecen sin motivo claro y meses sin dato** (decisiones 7 y 13): se excluye solo la fila
  afectada, y cada exclusión se anota en un recuento que debe cuadrar (control Q9).
- **Fechas sin un año completo por delante** (*censura por la derecha*): se descartan enteras. Quedarse solo con
  los impagos ya observados inflaría la tasa.
- **Datos que faltan por diseño** (*nulos estructurales*, decisiones 16, 17 y 20): el DTI de las refinanciaciones de
  ayuda (*Relief Refinance*), el código `XX` antes de la primera cuota y `vantage_score` no faltan por error, y se
  tratan aparte de los datos que sí faltan por error.
- **Sin información del futuro** (*fuga de información*): las variables solo usan datos hasta la fecha de
  observación. Una prueba cambia todo lo posterior y comprueba que no se mueven.

**Fase 2, el modelo:**

- **El calendario no puede ser una variable** (decisiones 45 y 58), ni nada que lo delate, como el tipo de interés del
  préstamo. Un modelo que reconoce el año acierta en el pasado y no sirve para el futuro.
- **La forma de cada relación se fija antes de mirar los datos** (decisión 45): por ejemplo, a más LTV, más riesgo.
- **Las muestras se reparten por préstamo** (decisión 31): una hipoteca nunca está a la vez en la construcción y en el
  examen dentro de tiempo. Se dejan 12 meses de separación con los años posteriores.
- **Un rechazo no se arregla bajando el umbral** (decisión 64). Los años posteriores se abren una sola vez, con el
  modelo definitivo (decisión 65).
- **La Fase 3 se estima sobre el O/E, no sobre la tasa de impago** (decisión 53). El precio de la vivienda ya está en
  el modelo a través del LTV, y con la tasa se contaría dos veces.

**Fase 3, la economía:**

- **Dos pasos** (decisiones 74 y 77): primero un índice del ciclo que descuenta la antigüedad y el año de concesión;
  después, su relación con el paro y los precios.
- **La COVID, aparte** (decisiones 83 y 85): esos trimestres no estiman nada, porque las ayudas rompieron la relación.
- **Criterios escritos antes de estimar** (decisiones 90-93), incluido qué hacer si el modelo no los pasaba. No se prueba
  nada más.
- **Un cambio posterior se marca como tal** ([SPEC de la Fase 3, §13](docs/SPEC_fase3.md)) y la versión original se sigue
  publicando.

## Limitaciones

- **El modelo está rechazado** por su validación: ordena las hipotecas al corriente peor de lo exigido fuera de tiempo.
- **El nivel de la scorecard no se ajusta con un modelo económico.** Se intentó en la Fase 3 y se rechazó: el estrés
  repite el de 2007-2011 y no responde al paro de cada escenario. Como probabilidad adaptada al momento económico, que es
  lo que pide NIIF 9, es débil.
- **El ajuste de las hipotecas con ayudas sale de un solo episodio** y, en las que estaban al corriente, de 88 impagos.
- **Una sola crisis inmobiliaria.** Lo que se aprenda del efecto de la economía saldrá casi entero de 2007 a 2011.
- **Puerto Rico y Guam** no tienen índice de precios en la fuente: sus hipotecas no responderán a una caída del precio
  de la vivienda.
- **Antes de 2014** Freddie Mac no informa de las moratorias: en la práctica, la definición es más estricta en 2008
  que en 2020.
- **Final de la moratoria:** entre el fin de la moratoria y el momento en que el cliente se pone al día, `main` puede
  marcar un impago que no lo es. El análisis exploratorio mide su tamaño de forma agregada.
- **Cartera joven al principio:** en la fecha de inicio (`representative_from`, marzo de 2002) la antigüedad media
  es de 17 meses, frente a unos 48 en una cartera madura. Las tasas de 2002–2005 salen de hipotecas que aún no han
  llegado a la edad en que más impagan. La Fase 3 repitió el análisis desde marzo de 2013 (`sensitivity_from`): sin la
  crisis de 2008, el efecto del paro no se distingue de cero.
- **Impagos que no se ven:** los anteriores a la compra de la hipoteca por Freddie Mac y los ocurridos en meses sin
  dato.
- **Ventanas que se solapan:** con fechas de observación trimestrales, un mismo impago aparece hasta en 4 filas. La
  Fase 2 agrupa por préstamo al medir la incertidumbre y deja 12 meses de separación entre construcción y examen.
- **El LTV actualizado que publica Freddie Mac (ELTV) solo existe desde abril de 2017** y no cubre la crisis. En la
  Fase 2 se calcula con el índice de precios de la FHFA. Desde 2017 se compara con el oficial y ordena casi igual
  ([contraste](reports/pd_model/features_summary_main.md)).
- Detalle completo en la [SPEC de la Fase 1, apartado 4.7](docs/SPEC.md), y la
  [de la Fase 2, apartado 9](docs/SPEC_fase2.md).

## Próximas fases

- **Fase 4, pérdidas:** pérdida en caso de impago (LGD) y exposición en el momento del impago (EAD) a partir de los
  campos de pérdidas; correlación implícita frente al 15 % que fija Basilea, y simulación Monte Carlo con el modelo
  de Vasicek en los escenarios de la Reserva Federal. De la Fase 3 recibe el índice de cada escenario (el repliegue),
  el efecto de la antigüedad y del año de concesión y el ajuste de las ayudas.
- **Fase 5:** informe de la prueba de resistencia.
- **Exámenes pendientes, con datos que aún no existen:** el del modelo satélite y el de la
  [segunda versión de la scorecard](docs/scorecard_v2_prerregistro.md).

## Estructura

```
configs/                       parámetros de cada fase (phase1.yaml a phase3.yaml), comprobados al arrancar
docs/SPEC*.md                  qué hace cada fase y cómo se comprueba
docs/decisions/                por qué se decidió así (registro de decisiones)
docs/validacion_pd.md          cómo leer las medidas de la validación
docs/scorecard_v2_prerregistro.md   qué probará la siguiente versión del modelo y con qué examen
docs/contexto_fase3.md         lo que la Fase 2 deja para el modelo satélite
src/mortgage_stress_test/data/ Fase 1: carga, calidad, variable objetivo y análisis exploratorio
src/mortgage_stress_test/pd/   Fase 2: datos externos, variables, scorecards, retador, validación y puntuación
src/mortgage_stress_test/satellite/   Fase 3: series macro, índice del ciclo, regresión, escenarios e informe
scripts/                       consultas puntuales: solo muestran agregados
tests/                         pruebas de las reglas, con datos inventados
reports/                       solo agregados: quality/, target/, eda/, pd_model/, satellite/
```
