# 0003. Modelo satélite macro: forma, variables, estimación, escenarios y aceptación

- **Estado:** aceptada. En implementación; sin ajuste.
- **Fecha:** 2026-12-27
- **Reglas resultantes:** [SPEC_fase3.md](../SPEC_fase3.md)
- **Antecedente:** [0002](0002-modelo-pd.md) (decisiones 31-73). La numeración continúa para que "decisión N" sea única en
  todo el proyecto.

Este registro explica **por qué** se eligió cada opción y qué se descartó. Las decisiones salen de una entrevista de 20
preguntas, de una en una. Si una decisión cambia, se actualizan a la vez este documento, SPEC_fase3.md y los tests.

Sobre las fuentes: las referencias a la práctica de banca (IFRS 9, stress testing, validación) resumen lo habitual y
**no se han contrastado con textos normativos**. Sí están contrastados (2026-12-27) los escenarios de la Fed, sus
definiciones, la serie `USSTHPI` de FRED y la falta del paro de octubre de 2025 (ver "Hechos externos").

## Qué se sabía al escribirlo

Importa decirlo, porque el satélite no se diseña a ciegas:

- **Visto:** la serie O/E por trimestre y segmento, completa (2002-03 a 2025-06), y el O/E por antigüedad y época
  (0002, "Lectura de la serie O/E").
- **No visto:** ningún índice limpio de edad y cosecha, ningún O/E por cosecha y ninguna regresión sobre variables macro.
  Los criterios de aceptación (decisiones 90-93) se fijan antes de calcular nada de eso.
- **Consecuencia:** no queda ningún periodo sin mirar. La única prueba limpia serán los trimestres futuros (decisión 84).

## Vocabulario

| Término | Qué significa aquí |
|---|---|
| Modelo satélite | Un segundo modelo que explica cómo sube o baja la PD con la economía. No ordena préstamos: mueve su nivel |
| O/E | Defaults observados entre defaults esperados (la suma de las PD de la scorecard). 2 es el doble de lo previsto |
| Segmento | `current` (al corriente en `t`) o `delinquent` (ya en mora), cada uno con su scorecard |
| Logit | `ln(p / (1 − p))`, el logaritmo de las *odds*. Sumar en esta escala nunca saca la probabilidad de 0-100 % |
| Celda | Un grupo de préstamos con las mismas etiquetas (trimestre, segmento, antigüedad…): filas, defaults y suma de PD |
| Índice del ciclo | Un número por trimestre y segmento: cuánto hay que desplazar en logit la PD para acertar ese trimestre |
| Edad, periodo, cosecha | Antigüedad del préstamo, trimestre del snapshot y año de concesión. `cosecha = periodo − edad` |
| Nivel y cambio | El paro que hay (8 %) frente a cuánto ha variado (+3 puntos en un año) |
| Error estándar | Cuánto cambiaría un coeficiente si la historia se repitiese con otro azar. De él sale el intervalo |
| Overlay | Un ajuste aplicado fuera del modelo, con su cálculo y su justificación escritos |
| Anclaje | Corregir la proyección para que arranque donde están los datos |

## Resumen

| # | Tema | Decisión |
|---|---|---|
| 74 | Variable dependiente | Dos etapas: índice del ciclo desde celdas y, después, índice sobre macro |
| 75 | Escala | Desplazamiento en logit sobre la PD de la scorecard |
| 76 | Segmentos | Las mismas variables, con coeficientes propios de cada segmento |
| 77 | Edad-periodo-cohorte | Cosechas agrupadas |
| 78 | Variables macro | Fijadas a priori; las alternativas, solo como sensibilidad (ampliada por la 93) |
| 79 | Alineación temporal | Ventana de `t−1` a `t+3`, sin búsqueda de retardos |
| 80 | Geografía | Nacional; panel por estado solo como contraste |
| 81 | Dinámica | Regresión estática |
| 82 | Inferencia | Newey-West con `L = 8` y bootstrap por bloques; manda el intervalo más ancho |
| 83 | COVID | Fuera los snapshots de 2019-06 a 2021-03 |
| 84 | Validación | Modelo final con toda la serie; dejar bloques fuera; examen futuro prerregistrado |
| 85 | Ayudas | Índice sin filas en ayuda; escenarios sin programas; overlay por segmento |
| 86 | Préstamos sin HPI | Sensibilidad media del canal de precios de su segmento |
| 87 | `strict` | Se reestima con la misma especificación |
| 88 | Escenarios | Fed 2026 base y severamente adverso, más la repetición de 2007-2011 |
| 89 | Anclaje | El residuo de arranque se desvanece en unos 2 años |
| 90 | Criterio de coeficientes | Paro positivo y con intervalo sobre 0; el precio solo falla si es significativamente positivo |
| 91 | Criterio de uso | Bloques fuera, tamaño de la crisis y coherencia de escenarios |
| 92 | Si falla | Repliegue escrito de antemano |
| 93 | Paro | Nivel **y** cambio, más el precio de la vivienda |

## Punto de partida

De la serie O/E (0002, "Lectura de la serie O/E"):

- **Queda mucho ciclo por explicar.** En `current`, el O/E va de 0,28 (2020-06) a 2,60 (2009-03), aunque la PD ya incluye el
  precio de la vivienda a través de `ltv_indexed`.
- **Hay una sola crisis inmobiliaria.** La parte macro del modelo saldrá casi entera de 2007-2011.
- **94 trimestres informan mucho menos de lo que parece:** la correlación de uno con el siguiente es de 0,97 en `current` y
  0,94 en `delinquent`, en parte porque las ventanas de 12 meses se solapan.
- **Los dos segmentos se mueven a la vez** (correlación de 0,83), con distinta amplitud.
- **La edad sesga el nivel:** la cartera pasa de 17 meses de antigüedad media en 2002-03 a unos 48 desde 2013.

## Forma del satélite

### 74. Dos etapas: índice del ciclo y regresión macro
**Descartado:** un solo modelo sobre las celdas; una regresión sobre la serie O/E agregada.
- **El problema:** la cartera envejece a la vez que avanza el ciclo. La serie agregada mezcla las dos cosas, y la economía
  sigue teniendo solo 94 trimestres de información por muchas filas que haya.
- **Etapa 1:** sobre las celdas, un efecto libre por trimestre y otros por antigüedad y cosecha. El efecto del trimestre
  es el **índice del ciclo**. La edad se mide comparando préstamos del mismo trimestre, como hizo la consulta por épocas.
- **Etapa 2:** regresión de ese índice sobre la macro, con un punto por trimestre. La inferencia ve el tamaño real de la
  muestra.
- **Por qué no una sola etapa:** miles de celdas aparentan una precisión falsa, y la curva de edad puede absorber parte de
  la crisis, o al revés.
- **Por qué no la serie agregada:** el control de edad quedaría en una variable con tendencia (la antigüedad media),
  confundida con todo lo demás que tiene tendencia.
- **Práctica habitual:** el análisis edad-periodo-cohorte es común en carteras minoristas.
- **Coste:** dos piezas, y la etapa 2 ignora el error de estimación de la 1 (pequeño: miles de defaults por trimestre).

### 75. Desplazamiento en logit
**Descartado:** multiplicar la PD por el O/E; un factor Z de Vasicek.
- `logit(PD ajustada) = logit(PD de la scorecard) + desplazamiento`. La scorecard ya es un logit, así que todo suma en la
  misma escala.
- **Por qué no un multiplicador:** el mismo estrés, de las dos formas:

  | PD de la scorecard | +0,9 en logit (odds × 2,46) | PD × 2,46 |
  |---|---|---|
  | 0,7 % | 1,7 % | 1,7 % |
  | 30 % | 51 % | 74 % |
  | 60 % | 79 % | 148 %, imposible |

  Al corriente da igual; en mora, no.
- **Por qué no Vasicek aquí:** obliga a fijar la correlación ρ antes de estimar el satélite y supone que la PD es de media
  del ciclo. Vasicek sigue previsto en la Fase 4, encima de la PD ya estresada.
- **Práctica habitual:** es la forma más común de pasar un modelo de rating a *point-in-time*.
- **Coste:** las celdas necesitan una clave más (un tramo fino de PD), así que hay que ampliar `pd.score` y volver a puntuar.
  La scorecard no cambia.

### 76. Mismas variables, coeficientes por segmento
**Descartado:** un índice común con un factor de escala para `delinquent`; variables independientes por segmento.
- En 2009 `current` llegó a un O/E anual de 2,21 y `delinquent` a 1,32; entre 2012 y 2018, `current` cae de 0,89 a 0,46 y
  `delinquent`, de 0,92 a 0,73. Una sola sensibilidad escalada no lo recoge.
- Con las mismas variables, los dos segmentos cuentan la misma historia en un escenario: no puede empeorar uno mientras
  mejora el otro porque cada uno mire una cosa distinta.
- **Coste:** el doble de coeficientes.

### 77. Edad, periodo y cosecha: cosechas agrupadas
**Descartado:** describir cada cosecha con una variable de su concesión (p. ej., la subida previa de precios); no incluir
cosecha.
- **El problema de identificación:** como `cosecha = periodo − edad`, con efectos libres en los tres se puede sumar una
  tendencia a uno y restarla de los otros sin que cambie ninguna predicción. Los datos no eligen: hay que imponer un supuesto.
- **Por qué importa aquí:** un supuesto equivocado mete una tendencia falsa en el índice del ciclo, y la etapa 2 se la
  atribuiría a la economía.
- **El supuesto:** dentro de cada grupo, todas las cosechas son iguales. Grupos, fijados antes de ver ningún O/E por cosecha:
  **hasta 2002, 2003-04, 2005-08, 2009-12, 2013-19 y 2020 en adelante**. Siguen lo que se sabe del mercado (crédito laxo
  hasta 2008, concesión estricta después), no los datos del proyecto.
- **Por qué controlar la cosecha:** la subida del O/E entre los años 2 y 6 de antigüedad no la explica el periodo (0002,
  "Antigüedad por épocas"). Puede ser edad o cosecha, y la decisión 73 pide controlar las dos.
- **Sensibilidades:** sin cosecha, y con las cosechas anuales agrupadas de dos en dos.
- **Excepción a la decisión 39.** La regla de no usar variables de calendario sigue en la PD. El satélite usa la cosecha como
  control, y en la Fase 4 es un atributo fijo y conocido de cada préstamo de la cartera: no hay que pronosticarlo.
- **Coste:** el resultado depende de los cortes. El grupo 2020 en adelante tiene pocos trimestres utilizables.

## Variables macro

### 78. Fijadas a priori, con alternativas solo como sensibilidad
**Descartado:** probar todas las combinaciones de una lista y quedarse con la de mejor ajuste; un factor por componentes
principales.
- **Por qué no buscar:** con una sola crisis, gana la variable que casualmente calce con 2008, y en esos años casi todas se
  movieron a la vez (**multicolinealidad**: los datos no distinguen cuál pesa).
- **El principal se fija antes de estimar.** Las alternativas (PIB real, tipo hipotecario, diferencial BBB) se publican para
  enseñar cuánto cambia el estrés según el modelo, **sin poder sustituir al principal**.
- **Solo sirven variables que el escenario de la Fed traiga:** si no, no se podrían estresar.
- **Signos a priori:** la dirección que exige la economía, escrita antes de estimar (más paro, más impago; precios al alza,
  menos).
- **El precio de la vivienda ya actúa en la PD** vía `ltv_indexed` (decisión 53): su coeficiente en el satélite mide solo un
  efecto **adicional**.
- **Coste:** el principal puede no ser el que mejor ajuste.
- **Cambio posterior:** el principal inicial eran dos variables (cambio del paro y crecimiento del precio). La **93** añade
  el nivel del paro.

### 79. Ventana de `t−1` a `t+3`
**Descartado:** la ventana del resultado sin desplazar (`t` a `t+4`); elegir el retardo que mejor ajuste; usar solo lo
publicado en `t`.
- El O/E del snapshot `t` cuenta impagos de los **12 meses siguientes**.
- **Por qué adelantar un trimestre:** el default exige 90 días de mora, así que un impago registrado en un trimestre suele
  venir de un golpe de al menos un trimestre antes. Razonamiento pedido por el usuario y fijado a priori.
- **Sensibilidades:** `t` a `t+4` y `t−2` a `t+2`. No hay búsqueda de retardos.
- **Las tres variables usan la misma ventana,** incluido el nivel del paro (media de `u(t−1)` a `u(t+3)`, cinco
  trimestres). Así el nivel y el cambio quedan centrados en el mismo trimestre, `t+1`.
- **Desfase de publicación.** El paro se publica al mes siguiente y los precios de FHFA, unos dos meses después. En la PD se
  respeta para no usar información futura (decisión 36). Aquí pesa menos: el escenario **da** la senda futura, y cuando se
  puede medir el O/E de `t` (un año después), la macro ya está publicada.
- **Coste:** no sirve para predecir sin escenario, y el mismo desplazamiento para todas las variables es un supuesto.

### 80. Nacional, con un panel por estado como contraste
**Descartado:** solo nacional; el panel por estado como modelo principal.
- Los escenarios de la Fed son **solo nacionales**. Un satélite por estado exigiría otro modelo que repartiera el escenario
  nacional entre estados, y la scorecard, con un Gini del 52,4 % en el OOT normal en `current`, reparte peor que totaliza.
- La geografía de los **precios** ya entra en la PD: `ltv_indexed` usa el índice por zip3 o por estado.
- **Para qué el panel:** en 2007-2011 los estados vivieron crisis muy distintas. Comparar estados en un mismo trimestre es una
  de las pocas formas de tener más evidencia que "una crisis". Solo se comprueba si los coeficientes tienen el mismo signo y
  un tamaño parecido; **no decide nada**.
- **Coste:** celdas por estado y bajar el paro de cada uno.

## Estimación e inferencia

### 81. Regresión estática
**Descartado:** añadir el índice del trimestre anterior (modelo dinámico); regresión en diferencias.
- **Por qué no dinámica:** con una correlación de 0,97, el trimestre anterior absorbe casi todo, los coeficientes macro
  encogen y el escenario adverso reacciona despacio. Además, el O/E de `t−1` no se conoce hasta un año después.
- **Por qué no en diferencias:** elimina la **regresión espuria** (dos series persistentes que parecen relacionadas solo
  porque ambas cambian despacio), pero pierde el nivel y la proyección acumula errores.
- Las dos se publican como sensibilidad.
- **Coste:** los errores quedan encadenados (hay que corregirlo en los intervalos, decisión 82).

### 82. Newey-West y bootstrap por bloques
**Descartado:** solo Newey-West; usar un snapshot por año para evitar el solapamiento.
- **El problema:** la fórmula clásica del error estándar supone trimestres independientes. No lo son, y daría intervalos
  demasiado estrechos.
- **Newey-West (HAC):** corrige el error estándar sumando la correlación entre trimestres separados hasta `L` posiciones.
  `L = 8` fijado ya; se muestran también 4 y 12.
- **Bootstrap por bloques:** se rehace la regresión miles de veces con trozos consecutivos de 8 trimestres elegidos al azar.
  No depende de la misma fórmula, así que sirve de contraste.
- **Regla:** decide el intervalo **más ancho** de los dos.
- **Práctica habitual:** Newey-West es lo que espera un validador.
- **Coste:** con una crisis, los dos pueden quedarse cortos.

### 83. La COVID queda fuera
**Descartado:** un indicador "periodo de ayudas"; el porcentaje de cartera en ayuda como variable explicativa.
- **Lo que pasó:** el paro saltó del 4 % al 13 % y los impagos **bajaron**, porque las ayudas congelaban las cuotas y en
  `main` esos meses no cuentan como mora. Son **puntos influyentes**: unos pocos valores extremos de la macro arrastrarían el
  coeficiente del paro hacia cero o le cambiarían el signo.
- **Se excluyen los snapshots de 2019-06 a 2021-03** (8 trimestres) de las dos etapas, y se publica qué habría predicho el
  satélite en ellos. Esa diferencia es, en buena parte, el efecto de las ayudas.
- **Sensibilidad:** excluir también el resto de 2021.
- **Coste:** se descarta el único otro choque de paro de la muestra.

### 84. Modelo final con toda la serie y validación por bloques
**Descartado:** estimar con 2002-2018 y probar con 2021-2025; ventana expansiva.
- **Dejar un bloque fuera:** estimar sin un tramo entero (2002-06, 2007-11, 2012 a 2019-03 o 2021-06 a 2025-06) y predecirlo.
  Por bloques, porque al quitar un trimestre suelto sus vecinos casi idénticos lo delatan.
- **El bloque de la crisis es la prueba de extrapolación:** cuánto se puede fiar uno de un escenario peor que lo visto.
- **Por qué no los cortes de la PD:** el test sería un periodo tranquilo que casi no exige nada, ya mirado, y el modelo final
  ignoraría los datos recientes.
- **Por qué no ventana expansiva:** hasta 2007 no hay ninguna crisis que aprender.
- **Examen futuro, prerregistrado:** snapshots desde 2026-06 con una versión nueva del SFLLD, con el satélite congelado antes
  de cargarlos.
- **Coste:** no hay muestra sin mirar.

## Casos especiales

### 85. Ayudas: fuera del índice y con overlay
**Descartado:** overlay solo para la cartera inicial, sin escenario con ayudas; un adverso principal con moratoria.
- **La ayuda actúa en sentidos opuestos** (OOT moratoria): al corriente, avisa (O/E de 1,77 en ayuda frente a 0,39 sin ella,
  con solo 88 defaults); en mora, protege (0,14 frente a 0,42). Un overlay único se equivocaría.
- **El índice se estima sin las filas en ayuda activa.** Si entraran y además se les aplicara el overlay, el efecto se contaría
  dos veces.
- **Base y adverso suponen que no hay programas masivos.** Es la regla habitual en stress testing: no suponer apoyo público.
- **Las filas ya en ayuda** en la cartera inicial llevan el overlay de su segmento.
- **Sensibilidad "adverso con ayudas":** responde a "¿y si el gobierno vuelve a intervenir?".
- **Coste:** el overlay sale de un solo episodio. Quien **ya salió** de la ayuda sigue en el índice, y pesa mucho en
  `delinquent` en 2021-2022.

### 86. Préstamos sin índice de precios
**Descartado:** no corregir y declarar la exposición; darles el HPI nacional.
- Son sobre todo Puerto Rico y Guam (0,37 % de las filas de `current`, con una tasa del 1,16 % frente al 0,71 %). Su
  `ltv_indexed` es nulo y no reacciona a una caída de precios.
- **En la Fase 4** reciben, además del satélite, el desplazamiento logit medio que la caída de precios produce en el resto de
  su segmento.
- **Por qué no darles el HPI nacional:** cambiaría la entrada de una scorecard congelada (su tramo sin dato tiene sus propios
  puntos). Sería un cambio de modelo, no un overlay.
- **Coste:** supone, sin prueba, que sus precios se mueven como la media.

### 87. `strict` se reestima
**Descartado:** aplicarle el satélite de `main`; dejarla fuera.
- Con la misma especificación, los mismos trimestres excluidos y sin elegir nada nuevo. Responde cuánto depende el estrés de
  la definición de default.
- A diferencia de la Fase 2 (decisión 51), aquí estimar es barato y no hay riesgo de elegir mirando.
- De 2016-12 a 2017-09, `strict` da un O/E de 0,73-0,90 en `current`, frente a 0,52-0,69 en `main`. Parece el efecto de los
  huracanes de 2017, **no comprobado**; se deja a la vista.

## Escenarios

### 88. Fed 2026 y repetición de la crisis
**Descartado:** solo los escenarios de la Fed; esperar a los de 2027.
- **Base y severamente adverso de 2026** (finales, 4 de febrero de 2026), con punto de partida (*jump-off*) en 2025T4,
  cartera a 2025-12 y horizonte de 3 años. Son los últimos cerrados y casan con nuestros datos.
- **Repetición de 2007-2011:** la senda real de paro y precios de la crisis, aplicada desde hoy. Es un estrés que el satélite
  **sí ha visto** y sirve de ancla para juzgar el de la Fed.
- **Por qué no la Fed 2027:** los propuestos son un borrador, con punto de partida en 2026T4, y los datos no llegan.
- **Traducción a nuestras variables:** el paro es la misma serie que `UNRATE`. El índice de precios de la Fed **no es el de
  FHFA** (es el de las cuentas financieras, Z.1), así que se aplica su variación relativa a nuestros índices.
- **Coste:** un escenario más que calcular y explicar.

### 89. El residuo de arranque se desvanece
**Descartado:** mantener el residuo constante; no anclar.
- **Residuo:** índice observado menos índice predicho. En 2025 el O/E de `main` ronda 0,8-0,9; si el modelo predice otro
  nivel para hoy, el escenario base empezaría con un salto que no viene de la economía.
- Se parte del residuo medio de los 4 últimos trimestres observados y se reduce hasta casi cero en unos 2 años, **igual en
  todos los escenarios**.
- **Por qué no constante:** un residuo negativo (cartera mejor de lo que dice la macro) rebajaría también el pico del estrés.
- Se publica además sin anclaje y con anclaje constante.
- **Coste:** la velocidad es un supuesto.

## Aceptación

### 90. Coeficientes
**Descartado:** exigir que los dos sean significativos; mirar solo el signo.
- **Paro:** positivo y con el intervalo al 95 % (el más ancho, decisión 82) por encima de 0.
- **Precio:** solo suspende si es **significativamente positivo**. Como ya actúa en la PD vía el LTV, lo correcto puede ser que
  su efecto adicional sea casi cero; exigir que fuese significativo premiaría el doble conteo.
- **Ajustada por la 93,** que añade un segundo coeficiente del paro.
- **Coste:** con intervalos anchos y una sola crisis, el paro puede no pasar.

### 91. Tres pruebas de uso
**Descartado:** un R² mínimo; solo plausibilidad de los escenarios.
1. **Bloques fuera:** el error medio de los tres bloques sin crisis es menor que el de "no hacer nada" (suponer el índice igual
   a su media), y sin la crisis el modelo predice al menos que el índice **sube**.
2. **Tamaño:** el modelo completo recoge **2/3 o más** de la subida observada del índice entre 2005-06 y el máximo de 2008-09.
3. **Coherencia:** el adverso es peor o igual que el base en todos los trimestres.
- **Por qué no R²:** con series persistentes sale alto aunque el modelo no sirva, y no mira los escenarios.
- **Coste:** el 2/3 es juicio experto.

### 92. Repliegue escrito de antemano
**Descartado:** publicar y usar el modelo aunque falle, como en la decisión 73; rediseñar hasta que apruebe.
1. Si falla el signo del **precio,** se reestima solo con el paro.
2. Si sigue sin cumplir, el adverso es la **senda del índice observada en 2007-2011**, sin modelo macro, y el satélite se
   publica como rechazado.
- **No se prueba nada más.**
- **Por qué aquí no basta la decisión 73:** un coeficiente del paro con el signo cambiado daría un adverso **mejor** que el
  base, que no se puede usar.
- **Coste:** el repliegue no responde a escenarios nuevos.

## El paro: un conflicto detectado al cerrar

### 93. Nivel y cambio
**Descartado:** sustituir el cambio por el nivel; mantener solo el cambio y relajar la prueba 3.

**Qué falló.** Con las decisiones 78 y 91 ya tomadas, al repasarlas juntas se vio que chocaban. En el severamente adverso el
paro toca máximo en 2027T3 (10,0 %) y luego baja hasta el 8,0 %. Con la ventana de `t−1` a `t+3`:

| Snapshot | Paro en la ventana, adverso | Cambio, adverso | Cambio, base |
|---|---|---|---|
| 2027T1 | de 9,0 a 9,8 | +0,8 | −0,2 |
| 2027T2 | de 9,5 a 9,4 | −0,1 | −0,2 |
| 2027T3 | de 9,9 a 9,1 | **−0,8** | −0,1 |

Desde 2027T3, un modelo que solo mire el **cambio** diría que el adverso es mejor que el base, con el paro todavía al doble.
La prueba 3 fallaría por construcción. La historia apunta a lo mismo: en 2010-2011 el O/E de `current` seguía en 1,07-1,56
con el paro ya bajando.

**Decisión.** Tres variables: **nivel del paro, cambio del paro y crecimiento del precio de la vivienda.**
- El **cambio** recoge el golpe inicial; el **nivel**, que la mora sigue alta mientras el paro está alto.
- Se solapan poco: el cambio toca techo cuando el nivel aún está subiendo.
- **Criterio:** los dos coeficientes del paro positivos y al menos uno con el intervalo por encima de 0.
- La prueba 3 **no queda garantizada**: depende de los coeficientes estimados.
- **Sensibilidades:** solo cambio y solo nivel.
- **Coste:** un parámetro más con una sola crisis, y el nivel es persistente (riesgo de regresión espuria; la sensibilidad en
  diferencias lo vigila).

## Hechos externos

| Hecho | Fuente |
|---|---|
| La Fed 2026 solo tiene base y severamente adverso | [Página del stress test 2026](https://www.federalreserve.gov/supervisionreg/dfa-stress-tests-2026.htm) |
| 16 variables, todas nacionales; 2026T1 a 2029T1; adverso: paro máximo 10,0 % (2027T3) e índice de precios mínimo 227,3 (2027T4) | [CSV adverso](https://www.federalreserve.gov/supervisionreg/files/2026_Final_Supervisory_Severely_Adverse_Domestic.csv) y [CSV base](https://www.federalreserve.gov/supervisionreg/files/2026_Final_Supervisory_Baseline_Domestic.csv) |
| Historia 1976T1-2025T4 (BBB desde 1988T4); 2025T4: paro 4,5 %, precios 323,4 | [CSV histórico](https://www.federalreserve.gov/supervisionreg/files/2026_Final_Historic_Domestic.csv) |
| Paro = BLS `LNS14000000`; tipo hipotecario = PMMS; precios = Z.1 `FL075035243` | [Definiciones](https://www.federalreserve.gov/supervisionreg/files/domestic-data-definitions-2025.pdf) |
| `USSTHPI` es el índice *all-transactions* de FHFA para EE. UU., trimestral y sin desestacionalizar | [FRED](https://fred.stlouisfed.org/series/USSTHPI) |
| No hay paro de octubre de 2025 (cierre del Gobierno) y no se recogerá | [BLS](https://www.bls.gov/cps/methods/2025-federal-government-shutdown-impact-cps.htm) |

Los escenarios **propuestos para 2027** estaban previstos para antes del 10 de enero de 2027. Solo consta por una fuente
secundaria, **no contrastada** en la web de la Fed.

## Detalles fijados al redactar

No se preguntaron en la entrevista, o salieron al escribir. Se pueden cambiar **antes de estimar**.

El usuario aprobó expresamente, el 2026-12-28, la purga de los bloques (detalle 9), el repliegue por segmento y la
evaluación en `main` (12), la duración del "adverso con ayudas" (17) y que las celdas guarden `vintage` en lugar del grupo
de cosecha (SPEC_fase3 §2.1).

**Datos y variables**
1. **Fuentes:** `UNRATE` y `USSTHPI` de FRED; paro estatal de FRED (`{ST}UR`); HPI estatal del fichero ya descargado; PIB,
   tipo hipotecario y BBB, del CSV histórico de la Fed. Se usa la última revisión publicada.
2. **Paro trimestral:** media de los meses disponibles. En 2025T4 son noviembre y diciembre.
3. **Alternativas:** el PIB real sustituye a las dos variables del paro; el cambio del tipo hipotecario y el diferencial BBB
   (BBB menos Tesoro a 10 años) se añaden de uno en uno.

**Etapa 1**
4. Binomial con *offset* `logit(PD media de la celda)` y tramos de PD de 0,25 en logit.
5. Antigüedad en 0, 1, …, 6, 7-9 y 10 o más. Los efectos de edad y cosecha se centran ponderando por defaults esperados.
6. Los índices de los trimestres excluidos (COVID) se calculan después, con los efectos de edad y cosecha ya fijados.

**Etapa 2, inferencia y pruebas**
7. Mínimos cuadrados sin ponderar. En Newey-West, el hueco de la COVID cuenta como distancia de calendario. Bootstrap con
   2.000 réplicas y semilla 42.
8. Muestra desde 2002-03; sensibilidad desde 2013-03, ya prevista en el EDA.
9. **Purga en los bloques:** al dejar un bloque fuera se quitan también del entrenamiento los 3 trimestres contiguos de cada
   lado, cuyas ventanas pisan el bloque (la misma idea que la separación de la decisión 32).
10. La prueba 1 reestima solo la etapa 2; el índice es el de la etapa 1 completa.
11. La prueba 3 se mide sobre el índice del satélite, sin el canal del LTV (es más exigente).
12. Los criterios se evalúan por segmento y deciden en `main`. El paso 1 del repliegue quita el precio en **los dos**
    segmentos (decisión 76); el paso 2 se aplica solo al segmento que siga sin cumplir. `strict` usa la especificación final
    de `main`.
13. En el repliegue, el base va del índice reciente a su media de la muestra.

**Escenarios**
14. **Repetición:** los cambios del paro y los cocientes de precios de 2007T1-2010T1 sobre los valores de 2025T4.
15. **Precios de la Fed:** su variación relativa a 2025T4 se aplica a los índices de FHFA (zip3, estado y nacional).
16. **Anclaje:** residuo medio de 2024-09 a 2025-06, con vida media de 2 trimestres desde 2025T4.
17. **Overlay:** la diferencia de desplazamientos logit entre las filas con y sin ayuda del OOT moratoria, por segmento. El
    "adverso con ayudas" lo aplica a la proporción de filas en ayuda de entonces (0,4 % en `current` y 71 % en `delinquent`)
    durante los 6 primeros trimestres, lo que duró la moratoria observada.
18. **Proyección:** la edad avanza y la cosecha se mantiene.
19. **Examen futuro:** el mismo criterio de error que la prueba 1, sin anclaje, con al menos dos snapshots limpios.

## Precisiones antes de implementar (2026-12-28)

Al planificar la implementación aparecieron puntos que la spec dejaba abiertos. Se cierran **antes** de calcular el índice y
de estimar, para que ninguno se elija viendo el resultado. Las reglas están en SPEC_fase3 §12.

**Decididas por el usuario**

| Regla | Por qué | Descartado |
|---|---|---|
| P1: intervalo de Newey-West con la t de Student y `n−k` grados de libertad | Coherente con la corrección `n/(n−k)` que ya pide la decisión 82; algo más ancho, así que más exigente con C1 | La normal (±1,96) |
| P3: "sin el resto de 2021" reestima las dos etapas | Es una distorsión de las ayudas, como la COVID, que la decisión 83 saca de las dos | Solo la etapa 2 |
| P4: "desde 2013-03" solo en la etapa 2 | La inmadurez de la cartera ya la controla la etapa 1. Reestimarla desde 2013 separaría mal edad y cosecha: las cosechas 2005-2008 solo aparecerían con 5 años o más. La pregunta es si los coeficientes macro dependen de la crisis | Las dos etapas |
| P5: parejas de cosechas dentro de cada grupo principal | La primera propuesta (parejas seguidas desde 1999) juntaba 2019 y 2020, que la decisión 77 separa: la sensibilidad habría cambiado a la vez el detalle y los cortes | Parejas seguidas desde 1999 |
| P6 y P7: repetición con regla aditiva; dinámica y diferencias sin anclar | La misma regla que el paro. La dinámica y las diferencias ya arrancan en el último dato: anclarlas corregiría dos veces el punto de partida | Anclar todas; no proyectar las alternativas en la repetición |
| P12: adverso con ayudas en `h` = 1 a 6 | `h` = 0 es la foto observada de la cartera, donde solo llevan overlay las filas que ya están en ayuda | `h` = 0 a 5 |

**Propuestas al planificar y aprobadas**

- **P2, bloques móviles:** es la forma habitual del bootstrap por bloques. Con bloques sin solapar, 86 trimestres darían
  solo unos 10 bloques distintos.
- **P9, purga de calendario:** como en Newey-West, lo que contamina es la cercanía en el tiempo, no la posición en la muestra.
- **P10, repliegue sin anclar:** una senda observada no tiene residuo `z − ẑ` que desvanecer.
- **P8, P11 y P13:** se siguen de la spec (§10 rechaza claves desconocidas, §2.2 no recorta ventanas y §8.1 dice "todos").

**Añadida al escribir los datos macro (2026-12-29), antes de estimar**

- **P14, las alternativas usan 85 trimestres:** la historia de la Fed acaba en 2025T4 y el snapshot 2025-06 necesita 2026T1.
  Como la ventana no se recorta (§2.2), `gdp_growth`, `mortgage_rate_change` y `bbb_spread` son nulas en ese trimestre. No
  se rellena con el escenario base (mezclaría una proyección con datos observados) ni con otra fuente (la spec pide la
  historia de la Fed). El principal no cambia: sale de FRED, que ya publica 2026. Al comparar esas tres sensibilidades con
  el principal hay que recordar que tienen un trimestre menos.

**Decidida por el usuario al escribir la etapa 1 (2026-12-29), antes de estimar**

- **P15, los trimestres excluidos, sin las filas en ayuda:** el motivo de sacar esas filas (decisión 85, no contar el overlay
  dos veces) solo afecta a la estimación, y la spec no decía qué filas usar al calcular después el índice de la COVID. Se usan
  las mismas que en el resto de la serie, para que sea la misma población y se pueda comparar. Lo que la ayuda hace a quien
  la tiene ya lo mide el overlay. **Descartado:** todas las filas (la diferencia con lo predicho recogería todo el efecto de
  las ayudas, pero esos 8 trimestres no serían comparables, sobre todo en mora); publicar las dos versiones.
  **Al leer esos trimestres:** la diferencia con lo predicho no es todo el efecto de las ayudas, y quienes no la pidieron son
  un grupo seleccionado.

**Fijadas al planificar la etapa 2 (2026-12-29), con el índice ya calculado y antes de estimar ninguna regresión**

- **P16, diferencias sin constante (decidida por el usuario):** al restar dos trimestres del modelo principal la constante
  desaparece, así que la versión sin constante es su diferencia exacta. **Descartado:** con constante (daría al índice una
  tendencia lineal propia que se prolongaría en los escenarios); publicar las dos (una variante que la spec no pide).
- **P17, más salidas (pedida por el usuario):** al revisar la etapa 1 se vio que el índice sube en los años recientes con la
  macro tranquila, y eso puede mover el coeficiente del paro y el anclaje. Para poder leerlo se publican los residuos de todos
  los trimestres, el `r0` de cada especificación y las tres especificaciones de cosecha juntas. No cambia ningún cálculo ni
  ningún criterio.

**Fijadas al escribir los escenarios (2026-12-29), antes de estimar ninguna regresión**

- **P18, de dónde parten las diferencias (decidida por el usuario):** la P7 las proyecta desde el índice observado en 2025-06,
  cuya ventana llega a 2026T1. El cambio de la macro se mide desde lo que de verdad se publicó, que es lo mismo que se usó al
  estimar y en el residuo de anclaje. **Descartado:** el valor de la senda (cada escenario partiría de un 2026T1 distinto).
  Solo afecta a esa sensibilidad.
- **P19, formato:** la columna `used` evita que la Fase 4 tenga que deducir qué filas aplicar a partir del veredicto. No cambia
  ningún cálculo.

**Fijadas al escribir el contraste y el informe (2026-12-29), antes de estimar ninguna regresión**

- **P20, qué filas usa el contraste:** la spec fijaba el modelo, no la muestra. Se usa la misma que en la regresión nacional
  (sin la COVID y sin las filas en ayuda), porque la pregunta es si el mismo coeficiente sale mirando diferencias entre
  estados. Usa las tres variables del principal aunque el veredicto quite el precio, como las demás sensibilidades.
  **Descartado:** todos los trimestres (mezclaría las ayudas, que la regresión nacional no ve); repetirlo también con
  `strict`.
- **El informe no interpreta:** `satellite_report.md` lo genera el código y es idéntico en cada ejecución, así que explica
  cómo leer cada tabla pero no saca conclusiones. La lectura de los resultados se escribe aquí, después de verlos.

## Cambios posteriores a los resultados

A diferencia de todo lo anterior, esto se decidió **viendo los resultados**. Las salidas del código prerregistrado se
commitearon antes de tocar nada (`9223b47`).

### P21. El repliegue se ancla al nivel de hoy (2026-12-29)

**Qué se vio.** Los dos segmentos usan el repliegue, y su adverso arrancaba **por debajo** del base: en 2025T4, -0,71 frente a
+0,23 en `current` y -0,31 frente a -0,07 en `delinquent`. En `current` seguía por debajo tres trimestres de 2026. En la Fase 4
habría dado menos pérdidas en el adverso que en el base.

**De dónde viene.** La P10, propuesta al planificar la implementación, dejó el repliegue sin anclar porque "una senda observada
no tiene residuo que desvanecer". Era un error: la senda no tiene residuo, pero sí un **salto** con el nivel de hoy. El base de
repliegue ya lo trataba (va de la media reciente a la media de la muestra); el adverso, no. Nada lo detectó antes: la prueba 3
solo se aplica al modelo, y los tests sintéticos no comparaban el repliegue con su base.

**Qué se hace.** Al adverso, y a la repetición, se les suma `(r − z(2006T4)) · 0,5^(h/2)`.

**Por qué esta forma.** Es la regla de anclaje de la decisión 89, la misma que se aplica al modelo, y deja el adverso simétrico
del base: los dos son una senda de destino más el salto de hoy, que se desvanece. No añade ningún parámetro y el máximo sigue
siendo el de la crisis observada (0,65 frente a 0,61 en `current`; 0,80 frente a 0,79 en `delinquent`). Al elegir ya se
conocían las cifras de todas las opciones, así que el argumento tiene que ser de principio y no de resultado.

**Descartado:**
- **`base(h) + z(2006T4+h) − z(2006T4)`,** propuesta por el usuario. Coherente y más severa desde el principio, pero suma
  toda la subida de la crisis (1,3 en logit en `current`) sobre un nivel que ya es alto: el máximo llegaría a 1,01, muy por
  encima del 0,61 observado en 2009 (0,92 frente a 0,79 en `delinquent`). Además, el adverso dependería de cuánto se supone
  que el base vuelve a la media.
- **Desplazar toda la senda sin desvanecer:** máximos de 1,55 y 1,04. Es el anclaje constante que la decisión 89 descartó.
- **`máx(base, crisis)`:** coherente por definición, pero sin estrés los primeros trimestres y sin ningún principio detrás.
- **Dejarlo como estaba:** un adverso menos severo que el base no sirve para una prueba de resistencia.

**Coste.** El primer año es suave: en `current` el adverso baja de +0,23 a +0,04 antes de subir, aunque siempre por encima del
base (el margen mínimo tras 2025T4 es 0,09 en `current` y 0,06 en `delinquent`). Que quede por encima no está garantizado por
construcción. Y es un cambio posterior: por eso la versión prerregistrada se publica al lado.

## Lectura de los resultados (2026-12-30)

Escrita **después** de ver las salidas. No cambia ningún criterio ni ninguna especificación. Las cifras son de
`reports/satellite/`, con la definición principal (`main`) salvo que se diga otra cosa.

### 1. Veredicto: rechazado en los dos segmentos

| Segmento | Falla | Con qué cifra |
|---|---|---|
| `current` | C1 | El mejor de los dos límites inferiores del paro es -0,067 (tiene que ser positivo) |
| `current` | U1, bloques | Error fuera de bloque 0,473, peor que predecir la media (0,438) |
| `current` | U1, dirección | Sin 2007-2011 predice que el índice **baja** en 2008-09 (-0,57 frente a -0,38 en 2005-06) |
| `current` | U3 | El adverso queda hasta 0,36 por debajo del base (`h` = 8 a 10) |
| `delinquent` | U3 | El adverso queda 0,06 por debajo del base (`h` = 9 y 10) |

- C2 se cumple (el precio tiene signo negativo), así que la escalera no prueba la especificación sin precio, y no se ha
  calculado.
- `delinquent` pasa C1, C2, U1 y U2: solo falla la coherencia al final del horizonte. En `h` = 10 el nivel del paro suma +0,24,
  pero el paro ya baja más deprisa en el adverso que en el base (-0,19) y los precios se recuperan más (-0,11). La regla se
  fijó antes y se aplica tal como está.
- La regresión sobre la macro no se usa: la Fase 4 usa el repliegue.

### 2. En `current`, el supuesto de cosechas pesa mucho

Sin efecto de cosecha, el paro sí pasaría C1 (nivel 0,139 [0,079; 0,201]; cambio 0,274 [0,188; 0,454]) y el residuo de partida
`r0` bajaría de 0,50 a 0,12. Con las cosechas de dos en dos, en cambio, sale como el principal. Lo que depende del supuesto es el
**fallo de C1**, no necesariamente el rechazo: U1 y U3 no se evaluaron sin cosecha, porque una sensibilidad no puede sustituir
al principal. Y los datos no pueden decir cuál es el supuesto correcto.

### 3. El índice sube en los años recientes (etapa 1)

| Media anual del índice | 2018 | 2025 |
|---|---|---|
| `current`, principal | -0,51 | +0,25 |
| `current`, sin cosecha | -0,87 | -0,27 |
| `delinquent`, principal | -0,36 | -0,02 |
| `delinquent`, sin cosecha | -0,51 | -0,19 |

Sube en todas las especificaciones, también en `strict`.

- **La parte común es real:** el O/E de `current` pasa de 0,38-0,54 (CV 2013-2018) a 0,74-0,82 (OOT 2023-2025). Entonces impagaba
  cerca de la mitad de lo que preveía la scorecard; ahora, tres cuartas partes o más.
- **Por qué, no lo sabemos.** Hipótesis **no comprobadas:** el efecto bloqueo tras la subida de tipos de 2022 (quien tiene un
  tipo bajo no se mueve ni refinancia), la inflación y el fin de las ayudas.
- **El reparto entre cosecha y periodo amplifica la subida.** Los efectos de cosecha de `current` bajan casi de continuo:
  +0,49 (`<=2002`), +0,15, +0,41, -0,25, -0,43 y -0,52 (`2020+`). Edad, periodo y cosecha están ligados linealmente, así que
  una tendencia en línea recta puede ir a la cosecha o al periodo, y lo decide la restricción elegida. El índice del principal
  sube 0,76 entre 2018 y 2025; sin cosecha, 0,60.
- **Señal de alerta:** `<=2002` (+0,49) sale peor que 2005-08 (+0,41), las cosechas de la burbuja. Es lo contrario de lo que
  cabría esperar y apunta a que parte del efecto de cosecha es ese reparto.
- En `delinquent` pasa lo mismo con mucha menos fuerza (de +0,10 a -0,17).

### 4. Por qué falla U1 en `current`

- **Bloques:** el único bloque en calma que el modelo pierde es 2021-06 a 2025-06 (error 0,731 frente a 0,464 de la media). En
  2002-2006 (0,546 frente a 0,600) y 2012-2019 (0,142 frente a 0,250) gana.
- **Dirección de la crisis:** no está demostrado que este segundo fallo venga también de los años recientes.
- La macro no explica el nivel de hoy: `r0` = 0,50. Con el índice del trimestre anterior como regresor, este se lleva casi todo
  (0,92 [0,59; 0,97]) y los coeficientes del paro quedan cerca de cero. Parte de ese 0,92 es mecánica: las ventanas
  de dos trimestres seguidos comparten 9 de sus 12 meses, así que es un indicio y no una prueba.

### 5. Contraste por estado

| `current` / `delinquent` | Nacional | Por estado | Estado y trimestre |
|---|---|---|---|
| Paro, nivel | 0,003 / 0,054 | 0,030 / 0,044 | 0,051 / 0,022 |
| Paro, cambio | 0,136 / 0,149 | 0,117 / 0,121 | 0,058 / 0,036 |
| Precio | -3,07 / -1,93 | -3,27 / -2,49 | -4,11 / -2,82 |

- **Confirma los signos:** más paro, más impago; más subida de precios, menos.
- **El tamaño del paro** se parece solo en «por estado». Al quitar lo común a cada trimestre cae mucho (en `delinquent`, a
  0,022 y 0,036 frente a 0,054 y 0,149), y el nivel deja de ser distinguible de cero en los dos segmentos. Parte de la relación
  nacional puede venir de cosas que pasaron a la vez en todo el país.
- No es evidencia independiente (son los mismos préstamos y los mismos años) y no decide nada.

### 6. Los trimestres de la COVID

De 2019-06 a 2020-06 el índice quedó muy por debajo de la relación histórica con la macro (entre 0,2 y 1,5 en `current` y
entre 0,3 y 1,7 en `delinquent`). Es **compatible** con el efecto de las ayudas, pero **no lo mide**:

- lo "predicho" usa el paro de los trimestres siguientes, incluido el salto del confinamiento;
- desde 2020-09 `current` queda **por encima** de lo predicho (+0,47, +0,27 y +0,37);
- el índice se calcula sin las filas en ayuda, y quienes no la pidieron son un grupo seleccionado;
- y el modelo que predice está rechazado.

### 7. Qué se usa en su lugar y qué hereda la Fase 4

- **El repliegue anclado (P21):** el adverso arranca en el mismo punto que el base (+0,23 en `current` y -0,06 en
  `delinquent`) y llega a 0,65 y 0,80.
- **El paro de los escenarios ya no interviene.** El índice sale de lo observado, no de la macro de cada escenario: el adverso
  de la Fed y la repetición 2007-2011 tienen **el mismo índice**. En la PD solo se diferencian por los precios, a través del
  LTV indexado de la scorecard (y de la regla para los préstamos sin HPI, §7.5): caída máxima del 30 % en el adverso de la Fed
  y del 14 % en la repetición. Un adverso con el doble de paro daría el mismo índice. Es el coste que ya anotaba la decisión 92.
  Qué hagan la LGD y la EAD se decide en la Fase 4.
- **Overlay de las ayudas:** +1,527 en `current` y -1,603 en `delinquent` (en logit), con los signos esperados en §7.4. El de
  `current` sale de solo 88 impagos.
- **La Fase 4 hereda** las filas `used = true` de `scenario_index.csv`, los efectos de edad y cosecha del principal (con la
  salvedad del punto 3), el overlay, la traducción de precios (§7.1), la regla de §7.5 y este veredicto.

### 8. El examen pendiente

La decisión 84 se aplica tal como está escrita: el error `|z − ẑ|` con la macro realizada y sin anclaje, es decir, con la
regresión principal (el repliegue no usa la macro). La spec no prevé que aprobarlo revierta el veredicto.
