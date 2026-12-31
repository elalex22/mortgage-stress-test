# 0004. Pérdidas de la cartera y Monte Carlo

- **Estado:** aceptada. Sin implementar; nada calculado.
- **Fecha:** 2026-12-30
- **Reglas resultantes:** [SPEC_fase4.md](../SPEC_fase4.md)
- **Antecedente:** [0003](0003-modelo-satelite.md) (decisiones 74-93). La numeración continúa para que "decisión N" sea única en
  todo el proyecto.

Este registro explica **por qué** se eligió cada opción y qué se descartó. Las decisiones 94-116 salen de una entrevista de 23
preguntas, de una en una; las 117-121, de las precisiones hechas al aprobar el plan y de dos preguntas más; las 122-124, de los
cambios pedidos al dar el visto bueno a los documentos; de la 125 a la 127, de enmiendas posteriores al commit y anteriores a cualquier
cálculo. Si una decisión cambia, se actualizan a la vez este documento, SPEC_fase4.md y los tests.

Sobre las fuentes: lo que se dice de la **práctica habitual** en banca (atribución de pérdidas, cadenas de Markov, enfoque de
cura y severidad, cuadro de amortización, regresiones de LGD) **no está contrastado con textos normativos**. Lo contrastado
está en "Hechos externos", con enlace.

## Qué se sabía al escribirlo

- **Visto:** la serie O/E, el índice del ciclo y sus efectos de edad y cosecha, el veredicto del satélite, las sendas del
  repliegue, el overlay, la cobertura de `actual_loss`, las bajas por año, la composición de la cartera (unos 341.747 préstamos
  vivos a 2025-06) y la tasa de prepago máxima (54,07 % en 2002-09).
- **No visto:** ninguna pérdida por escenario, ninguna estimación de LGD, ninguna matriz de curas, ningún prepago por incentivo,
  cuántos préstamos curados hay ni ninguna `ρ`.
- **El rendimiento de 2026** (enero a junio) está en los ficheros. La Fase 4 no lo usa para estimar (decisión 117), pero las
  elecciones de las fases anteriores se hicieron viéndolo.
- **Algo que ya se podía deducir:** con el repliegue anclado, el año 1 tiene la misma PD en base y adverso (decisión 113).

## Vocabulario

| Término | Qué significa aquí |
|---|---|
| PD | Probabilidad de default en los 12 meses siguientes |
| EAD | Saldo expuesto cuando llega el default |
| LGD | Parte de la EAD que se pierde si hay default. Un 0,30 son 30.000 $ de cada 100.000 |
| EL | Pérdida esperada: `PD × LGD × EAD`, sumada. Es la media |
| VaR 99,9 % | La pérdida que solo se supera en 1 de cada 1.000 futuros |
| ES (*expected shortfall*) | La media de las pérdidas en ese 0,1 % peor. Dice **cuánto** se pierde cuando se supera el VaR |
| Capital (pérdida no esperada) | VaR − EL: lo que hay que tener aparte, porque la EL se cubre con precio y provisiones |
| Modelo de Vasicek de un factor | Cada préstamo impaga por mala suerte propia y por un factor común `Z` (la economía). Es la base de la fórmula de Basilea |
| `Z` | El factor común: un número al azar, normal, igual para todos. Aquí, alto = año malo |
| `ρ`, correlación de activos | Cuánto pesa `Z` frente a la suerte propia. Con 0 los impagos son independientes; cuanto mayor, más se concentran en los mismos años |
| TTC y PIT | PD *through-the-cycle* (media del ciclo) y *point-in-time* (la de un momento concreto) |
| Incondicional y condicionada | Sin suponer ningún escenario, o dando uno por hecho |
| Percentil | El % de futuros que quedan por debajo de una cifra |
| Persistencia (AR(1)) | Cuánto se parece el `Z` de un año al del anterior: `Z_t = φ·Z_{t−1} + ruido` |
| Máxima verosimilitud | Elegir los parámetros que hacen más probable lo observado |
| Método de momentos | Elegirlos para que la media y la varianza del modelo sean las de los datos |
| Bootstrap paramétrico | Simular muchas historias con el modelo estimado y reestimar en cada una, para ver cuánto baila el resultado |
| Sesgo | Lo que un método se equivoca **de media**, repetido muchas veces |
| Cuadratura de Gauss-Hermite | Forma de calcular una integral sobre una normal evaluando pocos puntos bien elegidos |
| Matriz de transición | La probabilidad de pasar de un estado (al corriente, 1 mes, 2+) a otro en un año |
| Cura | Volver a estar por debajo de 90 días tras un default |
| Recaída | Un curado que vuelve a impagar |
| Prepago | Cancelar antes de tiempo (vender o refinanciar) |
| Incentivo | Tipo del préstamo menos el tipo de mercado: cuánto se ahorra refinanciando |
| Liquidación | El préstamo acaba con ejecución, adjudicación, venta en corto o venta de la deuda. Ahí se materializa la pérdida |
| Severidad | Cuánto se pierde, sobre el saldo, **si** hay liquidación |
| `actual_loss` | La pérdida que publica Freddie Mac para una liquidación |
| Descontar | Traer a la fecha del default un dinero que se cobra años después |
| *Downturn* | Lo que se pierde de más en una crisis |
| Residuo | Lo observado menos lo que el modelo preveía |
| Censura | No saber aún cómo acaba un caso porque los datos terminan |
| Extrapolación | Usar un modelo fuera del rango de datos con que se estimó |
| Saturación | La PD deja de subir porque el LTV ya está en el último tramo de la scorecard |
| Reconciliación dentro de muestra | Comparar el motor con años que se usaron para construirlo. Detecta errores de ensamblaje; no prueba que acierte el futuro |
| Prerregistro | Escribir la prueba y sus márgenes antes de ver los datos |
| Granularidad | Suponer que hay tantos préstamos que la suerte individual se promedia |
| Semilla | El número que fija el azar para que una simulación se pueda repetir |

## Resumen

| # | Tema | Decisión |
|---|---|---|
| 94 | Qué comparar | Base frente a adverso, en ciclo, precios e interacción; rejilla de precios |
| 95 | Cartera | La muestra; ponderada por cosecha como sensibilidad |
| 96 | Paso temporal | Trimestral por dentro, PD anual |
| 97 | Curas | Matriz observada según escenario |
| 98 | Prepago | Tabla por incentivo y antigüedad |
| 99 | EAD | Cuadro de amortización |
| 100 | LGD, forma | Dos etapas: liquidación y severidad |
| 101 | LGD, medida | `actual_loss`, con dos sensibilidades |
| 102 | Seguimiento | 48 meses |
| 103 | LGD, modelos | Logística y logit fraccional |
| 104 | *Downturn* | Residuo por año de default |
| 105 | PD del Monte Carlo | Incondicional (capital) y por escenario (cota alta) |
| 106 | Horizonte | 1 año y 3 años con persistencia |
| 107 | Datos de `ρ` | Sobre lo que la PD no explica; la cruda al lado |
| 108 | Estimador | Máxima verosimilitud, con momentos y bootstrap |
| 109 | `ρ` central | La estimada y el 0,15, con nombre propio |
| 110 | LGD y `Z` | Enlace estimado de los datos |
| 111 | Simulación | Sortear `Z`, con comprobación |
| 112 | Aceptación | Reconciliación, coherencia, numéricos y examen futuro |
| 113 | Año 1 | Se mantiene el cálculo anual y se declara |
| 114 | Examen de pérdida | En dos tiempos |
| 115 | Si falla | Rechazado, con atribución |
| 116 | `strict` | Solo pérdida esperada |
| 117 | Corte de información | Nada estimado con datos posteriores a 2025-12; el índice se recalcula |
| 118 | Stock en default | Línea aparte, `PD = 1` |
| 119 | Curados | Línea aparte, con su tasa de recaída observada |
| 120 | Granularidad | Comparación emparejada, al 99 y al 99,9 % |
| 121 | Enlace en condicionadas | Centrado en la LGD del escenario |
| 122 | Anclaje | El residuo de 2024 decae también por el hueco hasta 2025T4 |
| 123 | `actual_loss` vacío | Se publica cuánto pesa la imputación, con dos cotas |
| 124 | Pérdida total | Siempre, con sus tres líneas a la vista |
| 125 | Stock en el Monte Carlo | Su LGD se mueve con `Z`, sin cambiar la media |
| 126 | Curados en ayuda | La tasa de su celda, con dos cotas |
| 127 | Concesiones nuevas | Entran como *performing* al corriente, definidas por la fecha del primer pago |

## Cartera y proyección

### 94. Base frente a adverso, descompuesto
**Descartado:**
- *Tres escenarios lado a lado:* lo más simple, pero el lector creería que repetición y adverso son dos crisis distintas, cuando
  su ciclo de impagos es idéntico.
- *Publicar también el satélite rechazado, para ver el efecto del paro:* en algunos trimestres su adverso queda por debajo del
  base, suspendió sus propios criterios y se leería como si se hubiera usado.

**Elegido:** base frente a severamente adverso, con la diferencia partida en ciclo, precios e interacción; la repetición, como
«mismo ciclo, caída de precios a la mitad» (14 % frente a 30 %). Se añade la rejilla de caídas de 0 a 50 % sobre el adverso,
solo pérdida esperada, con 40 y 50 % marcados como extrapolación.
- **Por qué:** con el repliegue el paro no interviene, así que la pregunta útil es de dónde sale la pérdida.
- **Coste:** hay que explicar el término de interacción, y la rejilla extrapola por encima de lo visto.

### 95. La muestra, y ponderada al lado
**Descartado:** solo la muestra (su % de pérdida no representa a Freddie Mac); la ponderada como principal (el titular dependería
de un dato externo manual y los pesos grandes amplifican el ruido); solo cosechas 2020 en adelante (sin préstamos veteranos).
- **Por qué:** la muestra es coherente con la PD y el satélite, estimados sin ponderar.
- **Coste:** hay que descargar de Clarity una tabla de préstamos por año. **No está comprobado que la tenga**; si no, la
  sensibilidad se declara no hecha.

### 96. Trimestral por dentro, PD anual
**Descartado:** PD nueva cada trimestre (adelanta el estrés cerca de un trimestre y medio); media de ventanas solapadas (suaviza
el pico y cuesta explicarla); tres pasos anuales (saldo y precios muy gruesos).
- **Por qué:** usa el modelo tal como se estimó (la PD describe 12 meses), sin desajuste de fechas, y 4 trimestres reproducen
  exactamente la PD anual.
- **Coste:** ignora los valores intermedios del índice. Y tiene la consecuencia de la decisión 113.

### 97. Matriz de curas según escenario
**Descartado:** una matriz media para todos (supone que en crisis se cura igual que en calma); todos vuelven al corriente (olvida
la mora acumulada, justo donde está el pico); cada uno en su segmento 3 años (el moroso paga su PD tres veces).
- **Por qué:** en crisis hay más entradas en mora y menos curas, y se recoge con la misma lógica de repetir 2007-2009.
- **Coste:** una tabla más que calcular y probar.

### 98. Prepago por incentivo y antigüedad
**Descartado:** modelo logístico (es un segundo modelo con su validación); una tasa fija por escenario (un 3 % y un 7 %
prepagarían igual); sin prepago (infla el saldo de los años 2 y 3).
- **Por qué:** la cartera de 2025 tiene muchos préstamos de tipo bajo que no se van a refinanciar; una tasa media quitaría
  demasiados y rebajaría la pérdida.
- **Coste:** no distingue por LTV ni por puntuación: quien debe más que su casa no puede refinanciar, y aquí no se ve.

### 99. EAD: cuadro de amortización
**Descartado:** saldo constante (infla la pérdida de los veteranos); factor observado de saldo al default (otra tabla para una
diferencia pequeña); cuadro más pagos parciales (un parámetro de juicio para mejorar poco).
- **Por qué:** con saldo, tipo y meses restantes conocidos es exacto y no estima nada.
- **Coste:** sin pagos parciales la EAD sale algo alta (prudente).

## LGD

### 100. Dos etapas
**Descartado:** un solo modelo con las curas en cero (distribución con un pico enorme en cero); severidad a todo default
(exagera mucho y no resistiría la comparación con lo perdido); LGD fija por juicio (desperdicia los datos de pérdidas).
- **Por qué:** el default es cualquier mora de 90 días, pero solo pierde quien se liquida. Cada etapa puede reaccionar al precio
  por su lado.
- **Coste:** dos cosas que estimar y una ventana que fijar (102).

### 101. `actual_loss`, con dos sensibilidades
**Descartado:** pérdida descontada como principal (el tipo de descuento es una elección que mueve el resultado y no se conoce el
calendario de cada gasto); incluir las modificaciones en el principal (dependen de cuándo se corten los datos); solo
`actual_loss` (no contesta a «¿y si se descuenta?»).
- **Por qué:** el principal se puede comparar dólar a dólar con lo perdido de verdad.
- **Coste:** queda por debajo de la LGD económica que pediría un regulador europeo.

### 102. Ventana de 48 meses
**Descartado:** mínimo 48 con desenlace hasta hoy (los defaults antiguos tendrían 20 años de seguimiento y los recientes 4);
24 meses (en la crisis muchas liquidaciones tardaron más); análisis de supervivencia con riesgos competitivos (más limpio
estadísticamente, mucho más difícil de implementar y explicar).
- **Por qué:** todas las añadas de default se miden igual, incluye la crisis y es fácil de probar. Sensibilidades de 36 y 72.
- **Coste:** las ejecuciones muy largas cuentan como no liquidadas.
- **Cambio por la decisión 117:** se aprobó con defaults hasta 2022-06; con el corte en 2025-12 son **hasta 2021-12**.
- **Cierra la decisión 22**, que dejaba abierta la ventana de `actual_loss`.

### 103. Dos regresiones pequeñas
**Descartado:** tabla por tramos (a saltos, celdas pobres en los extremos); modelo de *haircut* (extrapola mejor, pero hay que
calibrar descuento y costes, el seguro lo complica y no resuelve la liquidación); *haircut* para la severidad y logística para
la liquidación (dos técnicas, y el *haircut* suele ajustar peor dentro del rango).
- **Por qué:** cada efecto tiene signo esperado y reacciona de forma continua al precio.
- **Coste:** supone una forma suave que puede fallar con LTV muy alto.

### 104. *Downturn*: residuo por año de default
**Descartado:** solo el canal de precios (si en la crisis se perdió más de lo que dice el LTV, el adverso se queda corto); un
recargo fijo de crisis (no sigue su forma); un recargo por juicio (arbitrario habiendo una crisis real para medirlo).
- **Por qué:** coherente con el índice, la matriz y el prepago, que ya repiten 2007-2009.
- **Coste:** puede contar dos veces parte de la caída de precios. Por eso se publican la sensibilidad «solo precios» y, como
  control, el residuo de cada año frente a la caída de precios de ese año.

## Correlación y Monte Carlo

### 105. Incondicional y por escenario
**Qué se arriesga:** la fórmula de Vasicek espera una PD media del ciclo y la estresa con `Z`. Si se le da la PD del adverso, que
ya está estresada, se cuenta la crisis dos veces.
**Descartado:** solo incondicional (lo más limpio, pero sin VaR en base y adverso, que era el objetivo); solo por escenario (el
VaR del adverso mezcla dos estreses y no tiene probabilidad interpretable); por escenario con una `ρ` reducida (correcto en
teoría, pero con un satélite rechazado no hay de dónde estimarla).
- **Elegido:** la incondicional da el capital y dice en qué percentil cae cada escenario; las condicionadas se publican como
  **cota alta**.
- **Coste:** dos tablas que explicar bien.

### 106. 1 año y 3 años
**Descartado:** solo 1 año (el pico del adverso queda fuera); 3 años independientes (tras un año desastroso el siguiente sería
normal, lo que rebaja la cola); 3 años con un solo factor (un 1 entre 1.000 sostenido tres años es mucho más extremo que un
99,9 %).
- **Por qué:** 1 año es comparable con Basilea; 3, coherente con los escenarios. Las dos últimas quedan como cotas.
- La persistencia se estima con **un dato por año sin solapar**: las ventanas trimestrales comparten 9 de sus 12 meses y la
  inflarían. Se publica su intervalo.
- **Coste:** un parámetro más con unos 20 datos.

### 107. `ρ` sobre lo que la PD no explica
**Idea:** cuanto más se descuenta antes (perfil, precios, antigüedad, cosecha), menos queda para el factor común y menor sale `ρ`.
**Descartado:** solo la tasa cruda (mezcla cambios de la cartera con la economía y cuenta dos veces lo que la PD ya sabe); sobre
el O/E de la scorecard (toma por riesgo la maduración de la cartera); por estado y año (es un modelo de dos factores, que no se
compara con Basilea).
- **Elegido:** la `ρ` que se usa es la que mueve `Z` en la simulación; al lado, la cruda (la que se suele comparar con el 15 %)
  y la sin cosecha. Un snapshot por año sin solapar, con intervalo.
- **Coste:** hereda el supuesto de cosechas.

### 108. Máxima verosimilitud, con control
**Descartado:** solo momentos (supone una cartera homogénea y con pocos años se desvía); bayesiano centrado en 0,15 (ataría el
resultado al valor con el que se quiere comparar); una sola `ρ` para los dos segmentos (el de mora oscila menos).
- **Elegido:** verosimilitud sobre los impagos anuales de cada celda, con `Z` común y `ρ` por segmento; momentos como
  comprobación y bootstrap paramétrico que mide el sesgo.
- **Coste:** integración numérica, más código y tests.

### 109. Las dos `ρ`
**Descartado:** que mande la estimada (el capital quedaría en manos del parámetro peor estimado); que mande el 0,15 (la
estimación quedaría de adorno); la mayor de las dos (mezcla económico y regulatorio).
- **Elegido:** «capital económico» con la estimada y «referencia de Basilea» con 0,15, más la curva del VaR frente a `ρ`.
- **Coste:** no hay una sola cifra de titular.

### 110. La LGD sube con `Z`
**Descartado:** Frye-Jacobs como principal (la forma la impone la fórmula, no los datos; queda como sensibilidad); LGD de crisis
fija (los años buenos también perderían como en crisis e inflaría la EL); LGD aleatoria independiente (con cientos de miles de
préstamos se promedia y apenas mueve la cola).
- **Elegido:** cada año, pérdida frente a la prevista con los precios del inicio del año, relacionada con el `Z` de ese año, sin
  mover la media.
- **Por qué con los precios del inicio:** así la caída de precios **dentro** del año queda en el residuo, que es justo lo que `Z`
  debe recoger.
- **Coste:** otra relación estimada con una sola crisis.

### 111. Sortear `Z`, con comprobación
**Descartado:** sortear impagos por grupos (pierde detalle de LTV, zona y saldo); todo préstamo a préstamo (el 99,9 % se
apoyaría en 10 casos y horas de cálculo); solo fórmulas (no hay fórmula cerrada a 3 años y el proyecto prometía Monte Carlo).
- **Por qué:** rápido, conserva cada préstamo y comprueba la granularidad en vez de darla por buena.
- **Coste:** hay que interpolar en una rejilla de `Z`, con un test de la interpolación.

## Aceptación

### 112. Reconciliación, coherencia, numéricos y examen
**Descartado:** márgenes más estrictos, ±10/±15 % (con una sola ventana de crisis, probablemente suspendería por ruido);
reestimar dejando fuera el periodo que se prueba (sin 2007-2009 no hay crisis de la que aprender); solo coherencia y numéricos
(nada diría si la pérdida se parece a la real).
- **Elegido:** 2006-12 y 2015-12, default y prepago ±15 %, pérdida ±25 %; signos de la LGD; adverso ≥ base; rejilla creciente;
  Monte Carlo que reproduce Basilea y no depende de la semilla. Y un examen prerregistrado con datos futuros.
- **Dos precisiones de quien usa el proyecto:** se llama «reconciliación dentro de muestra», porque las piezas se estimaron con
  esos años; y la prueba limpia es el examen.
- **Coste:** los márgenes son juicio experto.

### 113. El año 1 es igual en base y adverso
Al cerrar la proyección se vio que la decisión 96, con el repliegue anclado (P21), da **la misma PD** en el año 1 a base y
adverso: mismo índice en `h = 0` y mismo LTV. No se había advertido al elegirla.

**Descartado:** estado anual con índice y precios trimestrales (adelanta el estrés y repite el último índice; queda como
sensibilidad «estrés adelantado»); PD anual con medias del año (adelanta todavía más); precios a mitad de año (cuenta en parte
dos veces la caída ya recogida por el índice).

**Elegido:** se mantiene el cálculo anual, con alineación exacta de fechas, y se declara. El argumento de quien usa el proyecto:
el adverso repite la forma de 2007-2011, y el índice del snapshot de 2006T4, que describe los impagos de 2007, aún era bajo; el
estrés llegó en 2008-2009. En el adverso de la Fed el paro también culmina en el año 2 (10,0 % en 2027T3).

- **Se declara también:** el VaR a 1 año por escenario casi solo difiere por la LGD, las curas y el prepago; y el VaR de
  **capital** sale de la distribución incondicional y no depende de esto.
- **Coste:** un validador puede verlo como un adverso que no estresa el primer año.

### 114. El examen de la pérdida, en dos tiempos
A los 3 años el default y el prepago se pueden comprobar, pero la pérdida no: los defaults de 2028 tienen hasta 2032 para
liquidarse.
**Descartado:** juzgar solo la pérdida de los defaults de 2026 (el año con menos estrés, prueba poco); todo a los 3 años
(faltarían casi todas las pérdidas y habría que modelar el calendario); esperar a 2033 (seis años sin comprobar nada).
- **Elegido:** default y prepago a los 3 años; pérdida cuando todos los defaults lleven 48 meses. Entretanto, una tabla parcial
  informativa (con la distribución histórica de meses hasta liquidar, declarada como supuesto solo para esa tabla) y una lectura
  sin veredicto de los defaults de 2026.
- **Coste:** el veredicto completo tarda hasta 2033.

### 115. Si falla: rechazado, con atribución
**Descartado:** un sustituto prefijado por pieza (muchas combinaciones, y las de reserva son peores); una calibración única
(tras calibrar, la reconciliación deja de ser una prueba); rediseñar hasta aprobar (los criterios dejan de significar nada).
- **Elegido:** publicar los resultados marcados como rechazados, con atribución secuencial fijada de antemano: default, después
  curas y prepago, después LGD.
- **Coste:** el proyecto puede acabar con un motor rechazado y sin una cifra mejor. Es coherente con la scorecard y el
  satélite.

### 116. `strict`, solo pérdida esperada
**Descartado:** la fase entera repetida (el doble de trabajo para una variante que antes de 2014 coincide con `main`); fuera de la
Fase 4 (rompe la línea de las Fases 2 y 3).
- **Elegido:** pérdida esperada, descompuesta frente a `main` en PD, liquidación, LGD y EL neta. Lectura esperada, no criterio:
  EL parecida.

## Precisiones al aprobar el plan (117-121)

### 117. Nada estimado con datos posteriores a 2025-12
**Precisión:** ninguna pieza (PD, matriz, prepago, LGD, enlace, `ρ`) se estima con rendimiento posterior a 2025-12, comprobado
por un test.

**Conflicto encontrado:** el índice publicado de la Fase 3, que es parte de la PD, usa snapshots hasta 2025-06, es decir,
rendimiento hasta 2026-06.
**Descartado:** leer lo publicado y declarar la excepción (el primer año del examen no sería limpio); dos motores, uno para
publicar y otro para examinar (se examinaría un motor distinto del publicado).

**Elegido:** se recalcula el índice con las mismas fórmulas y solo snapshots hasta 2024-12, y el overlay con el mismo corte. La
Fase 3 no cambia: ni especificación, ni criterios, ni veredicto, ni ficheros. Se publican el índice cortado frente al publicado
y la pérdida esperada con cada uno.

**Consecuencias:**
- **Sustituye** a lo que decía SPEC_fase3 §11.9 (heredar `scenario_index.csv`).
- El nivel reciente es el de 2024, cuatro trimestres antes del punto de partida: ver la 122.
- LGD: defaults hasta 2021-12 (antes 2022-06). Snapshots anuales de `ρ`: hasta 2024 (cae 2025). Enlace LGD-Z: 17 años
  completos (junio de 2002 a 2018; 2019 y 2020 se excluyen y 2021 queda incompleto).
- El overlay **no cambia**, porque sus datos acaban en 2022-03.
- La scorecard cumple: su desarrollo acaba en 2018-12. Pero se declaró campeona y rechazada mirando el OOT, que llega a 2026-06:
  el examen es limpio en la estimación, no en el diseño.

### 118. Stock en default, en línea aparte
**Precisión:** no se excluye en silencio. Se publica su peso en saldo y su pérdida (`PD = 1`, EAD × LGD del modelo).
Es «en default» quien a 2025-12 cumple E1 sin exención o E2. Su probabilidad de liquidación es la de un default recién
producido: se declara. El borrador lo dejaba fuera del Monte Carlo; **cambiado por la 125**.

### 119. Curados, con su tasa de recaída
**El hueco:** la regla P4 deja fuera a quien impagó alguna vez, aunque lleve años al corriente. La scorecard nunca los vio.
**Descartado:** aplicarles la PD de la scorecard (probablemente se quedaría muy corta); tratarlos como el stock (exagera mucho);
publicar solo su saldo (la pérdida total quedaría incompleta).

**Elegido:** tasa de recaída observada, por estado actual (al corriente o en mora) y tiempo desde la cura (`≤ 12` o `> 12`
meses), con la celda mínima del prepago. En el Monte Carlo es su PD media del ciclo y se condiciona al mismo `Z` con la `ρ` de su
segmento. Mismos LGD y EAD. Línea aparte.
- **Coste:** una tabla más, sin distinguir prestatarios. En un snapshot suelto de la crisis habrá celdas pequeñas.

### 120. Granularidad emparejada
Las dos versiones usan **los mismos** `Z` y se informa al 99 % y al 99,9 %. Así la diferencia es la suerte individual y no el
ruido de dos sorteos distintos. Con 10.000 simulaciones el 99,9 % se apoya en 10 casos: por eso se da también el 99 %.

### 121. El enlace, centrado en la LGD del escenario
En las distribuciones condicionadas la LGD ya lleva el `δ` de crisis y además sube con `Z`. Ese posible doble conteo **forma
parte de la cota alta** y se declara.

## Cambios al dar el visto bueno (122-124)

Pedidos tras leer los dos documentos y antes de cualquier cálculo.

### 122. El residuo decae también por el hueco
**El problema:** con el corte (117), el último trimestre observado es 2024T4 y el punto de partida, 2025T4. El borrador metía
el nivel de 2024 **entero** en `h = 0`, como si fuera el de hoy.
**Descartado:** el residuo entero; queda como sensibilidad.

**Elegido:** el residuo decae durante los 4 trimestres del hueco con la misma vida media de 2: en 2025T4 queda el 25 %. Lo
macro de 2025 usa los valores observados.
- **Por qué:** el anclaje dice que lo que la economía no explica se desvanece con el tiempo, y ese tiempo pasa haya o no datos.
- **Cómo se aplica al repliegue:** como no tiene parte macro, el residuo es la distancia del nivel de 2024 a la media de la
  muestra. El adverso y la repetición arrancan en el mismo nivel que el base, como en P21, así que la decisión 113 se mantiene.
- **Coste:** si el ciclo de 2025 no se ha moderado, el punto de partida queda bajo. La sensibilidad dice cuánto importa.

### 123. Cuánto pesa imputar `actual_loss` vacío
En 2008-2014 entre el 5 % y el 14 % de las liquidaciones no traen la pérdida, y no son huecos al azar (decisión 22). La
reconciliación publica qué parte de la pérdida observada sale de la imputación, con cotas imputando 0 y el doble de la media.
El veredicto se juzga con la media.

### 124. La pérdida total, siempre
Cartera *performing*, curados y stock en default se calculan de forma distinta, y dar solo la primera dejaría fuera pérdida.
Toda cifra del informe lleva las tres líneas y el total. En el VaR se suman simulación a simulación.
- **Coste:** tablas más largas.

## Enmienda posterior (125)

Pedida tras el commit `f7a8b2c` y antes de cualquier cálculo.

### 125. El stock también lleva el enlace LGD-Z
**El problema:** el stock entraba en el total como cifra fija. Su LGD no subía en un año malo, así que la cola total quedaba por
debajo y el stock no aportaba capital, cuando lo que se pierde en una ejecución sí depende de cómo vaya la economía.
**Descartado:** la cifra fija.

**Elegido:** en el Monte Carlo, `PD = 1` y `LGD · m(z)` con el `Z` del año 1 de cada simulación. Como `m(z)` tiene media 1, la
pérdida media no cambia.
- En las condicionadas, centrado en la LGD del escenario (como la 121).
- En Frye-Jacobs el stock conserva su LGD: la fórmula no está definida con `PD = 1`.
- **Coste:** el enlace se estimó con defaults recién producidos, y se aplica un solo `Z` a liquidaciones que se reparten en
  varios años.

### 126. Curados en ayuda: la tasa de su celda, con cotas
**El hueco:** la tabla de recaída se estima sin filas en ayuda, pero en la cartera de 2025-12 hay curados con forbearance. La
spec decía «sin overlay», sin decir qué tasa reciben. Se vio al escribir los tests, antes de calcular nada.
**Descartado:** la tasa de la celda más el overlay de la Fase 3 (mide el error de la scorecard en préstamos que nunca habían
impagado, y el de «al corriente» sale de 88 defaults); una tasa propia para curados en ayuda (la ayuda solo se informa desde
2014 y es casi toda de la COVID, que la base excluye: celdas casi vacías).

**Elegido:** la tasa de su celda, sin ajuste, y como cotas la de «al corriente» y la de «en mora» con su mismo tiempo desde la
cura.
- **Coste:** la tasa se mide sin préstamos en ayuda. En los que están en mora probablemente exagera (en `main` los meses con
  ayuda no son default); en los que están al corriente puede quedarse corta. Las cotas dicen cuánto importa.

### 127. Concesiones nuevas: dentro, como *performing* al corriente
**El error:** la spec dejaba fuera de la pérdida los préstamos sin primer pago a la fecha de la foto. Copiaba la regla P2 del
target, que sirve para **estimar** la scorecard (antes del primer pago no se puede impagar ni hay historial), no para puntuar.
Se vio al revisar el cuadre de la cartera real (recuentos y saldo por grupo), antes de estimar ninguna pieza y de calcular
ninguna pérdida: eran el 1,37 % del saldo.
**Descartado:** dejarlos fuera y declararlo (no hay motivo: las scorecards no usan antigüedad ni historial, y sus variables se
conocen desde la concesión); reconocerlos por el código `XX` (solo existe desde 10/2025, así que la regla no valdría en la
reconciliación de 2006-12 y 2015-12).

**Elegido:** *performing*, segmento al corriente, definidos por `t < first_payment_date`; fila propia en el cuadre.
- **Coste:** la scorecard no se estimó con préstamos así, y su PD a 12 meses les queda algo alta (tienen menos de 12 meses en
  los que podrían llegar a impagar). El sesgo es prudente.

## Hechos externos

- [Basilea, CRE31.14](https://www.bis.org/committees/bcbs/basel-framework/81395/chapter.pdf) (versión en vigor desde
  2023-01-01): para hipotecas residenciales, `R = 0,15`, cuantil 99,9 %,
  `K = LGD · N[(G(PD) + √R · G(0,999)) / √(1−R)] − PD · LGD`, sin ajuste por vencimiento. `G` es la inversa de la normal.
- [Guía del SFLLD, Release 48](https://www.freddiemac.com/fmac-resources/research/pdf/general_user_guide_july_2026.pdf): la
  muestra es de 50.000 préstamos por año completo (p. 3). `actual_loss` suma saldo al dar de baja, ingresos netos de la venta,
  intereses atrasados, gastos y cobros del seguro y otros, para los ZBC 02, 03, 09 y 15; es nulo en las bajas de los últimos 3
  meses; no incluye el coste de las modificaciones ni se descuenta (p. 13-14).
- [EBA/GL/2017/16, nota de prensa](https://www.eba.europa.eu/publications-and-media/press-releases/eba-publishes-final-guidelines-estimation-risk-parameters):
  para la LGD, descuento a un tipo interbancario más 5 puntos. Aquí se usa la letra del Tesoro a 3 meses como base.
- [Frye (2013), *Loss given default as a function of the default rate*](https://www.chicagofed.org/-/media/others/people/research-resources/frye-jon/frye-lgd-as-a-function-of-the-default-rate-091013-pdf.pdf),
  ecuación 3, p. 2: `cLGD = Φ[Φ⁻¹(cDR) − k] / cDR`, con `k = (Φ⁻¹(PD) − Φ⁻¹(EL)) / √(1−ρ)`.
- [Gordy y Heitfield, resumen](https://ideas.repec.org/h/wsi/wschap/9789814304078_0002.html): la estimación de correlaciones de
  default con muestras pequeñas tiene sesgos grandes. El resumen **no dice el signo**; aquí se mide con el bootstrap.
- **Sin comprobar:** que las estadísticas descargables de Clarity traigan el número de préstamos concedidos por año.

## Detalles fijados al redactar

Estos no se preguntaron de uno en uno. Los marcados **(plan)** estaban en el plan aprobado; los marcados **(nuevo)** se fijaron
al escribir la spec.

| Tema | Detalle |
|---|---|
| Cartera (plan) | Cerrada; la edad avanza y la cosecha se mantiene |
| Orden de los grupos (nuevo) | Sin primer pago, estado desconocido, stock, curados, *performing* |
| Curados, definiciones (nuevo) | Tiempo desde la cura = meses desde el último mes en condición de default; desenlace con R1-R4; sin filas en ayuda; sin overlay |
| Curados, años 2 y 3 (nuevo) | Pasan a `> 12` meses; su estado sale de las mismas filas; mismo prepago |
| Curados, celda pequeña (nuevo) | Toma la tasa de su estado, aunque esta también tenga pocas filas (se publica cuántas) |
| Matriz (nuevo) | El estado en `t+12` se lee del rendimiento mensual, porque la tabla de modelización no llega a 2025-12; estado `2` = 2 o más, con `delinquency_months = 2` en la PD |
| Adverso y repetición (plan) | Matriz y prepago del snapshot 2006T4 + 4(y−1) |
| Prepago (plan) | Tramos de incentivo y antigüedad de SPEC_fase4 §5.1; celda mínima de 1.000 |
| Prepago a 15 años (nuevo) | Tipo a 30 del escenario menos el diferencial 30-15 de 2025T4 |
| Reparto trimestral (nuevo) | Salida total constante, repartida en proporción entre default y prepago; reproduce las dos tasas anuales |
| Overlay y sin HPI (plan) | Año 1; «con ayudas», año 1 y la mitad del 2; SPEC_fase3 §7.5 |
| LGD (plan) | Primer default; severidad en [0, 150 %] dividida por 1,5; descuento con letra a 3 meses + 5 puntos |
| LGD descontada (nuevo) | Se descuenta todo lo recuperado, saldo incluido, y no solo la pérdida |
| LGD sin datos (nuevo) | Sin HPI: LTV con la tasación de origen más el cambio medio; sin `orig_ltv`: LTV medio del segmento |
| Signos (nuevo) | El criterio A2 exige LTV positivo en las dos etapas y seguro negativo en la severidad; el resto, informativo |
| *Downturn* (nuevo) | El residuo es un desplazamiento en logit; largo plazo = media de 2002-2021 con el mismo peso por año |
| `ρ` (nuevo) | La central es la de máxima verosimilitud **sin** corregir el sesgo; la corregida va al lado. 500 réplicas; 40 nodos adaptativos |
| Persistencia (nuevo) | Sobre `E[Z_y \| datos]`, solo parejas consecutivas; si sale negativa, 0 |
| Enlace (nuevo) | `ln r_y = a + b·F_y`, `m(z) = exp(b·z − b²/2)`, tope de 150 % |
| TTC (plan) | Media de probabilidades, no la PD del índice medio |
| Anual (plan) | Snapshots de junio; el enlace agrupa de julio a junio |
| Monte Carlo (plan) | 100.000 simulaciones, `Z` de −6 a 6, semilla 42; 99,9 % y 99 % |
| 3 años (nuevo) | Suma sin descontar; interpolación con error máximo del 0,1 % |
| LGD de la referencia de Basilea (nuevo) | Precios en el mínimo del adverso y `δ` medio de 2007-2009 |
| Stock (nuevo) | Como un default del primer trimestre: LTV a 2025-12 y `δ` del año 1 (en el Monte Carlo, 125) |
| Ciclo y precios (plan) | Ciclo: índice, matriz, prepago, recaída, tipo y `δ`. Precios: índice de precios. Interacción: el resto |
| Rejilla (plan) | La senda del adverso reescalada a la caída pedida |
| Sin cosecha (plan) | Sensibilidad de la EL |
| Reconciliación (plan) | 36 meses; pérdida con liquidación a 48 |
| `actual_loss` nulo (nuevo) | En la pérdida observada se imputa la severidad media del año de baja, y se dice cuánto pesa |
| `strict` (nuevo) | Usa el overlay de `main`; grupos con su propia definición |
| Examen (plan) | Motor commiteado antes de cargar rendimiento posterior a 2026-06; diagnóstico con precios y tipos realizados |
| Residuo que decae (nuevo) | Es la media de los 4 trimestres de 2024, como en la Fase 3, fechada en 2024T4 |
| Examen, `actual_loss` vacío (nuevo) | La misma imputación y las mismas cotas que la reconciliación |
| Total en Basilea y percentil (nuevo) | Basilea se aplica también a los curados; el percentil de cada escenario, por línea y total |
