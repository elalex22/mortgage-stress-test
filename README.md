# Prueba de resistencia (*stress test*) de una cartera hipotecaria con datos de Freddie Mac

[![tests](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml/badge.svg)](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml)

> **In English.** An end-to-end credit-risk stress test of a US mortgage portfolio built on the Freddie Mac
> Single-Family Loan-Level Dataset (Release 48, 1999-2025 vintages). Phase 1, finished here, turns the raw loan-level
> files into a typed, quality-checked modelling table with a 12-month default target (`default_12m`), defined with
> explicit, tested rules for forbearance, absorbing default, ambiguous exits and right-censoring, in two variants
> (`main` and `strict`). Next phases: a PD model, a macro satellite model, Monte Carlo losses (Vasicek) under base
> and adverse scenarios, and a final report. Only code, synthetic test fixtures and small-cell-suppressed
> aggregates are published: the loan-level data are never redistributed. The documentation is in Spanish.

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

## Objetivo

Responder a la pregunta que se hace cualquier banco o supervisor: **si la economía empeora, ¿cuánto pierde una
cartera hipotecaria?** El proyecto reproduce, a escala de proyecto de portfolio, la cadena de modelos que usan los
equipos de riesgo de crédito de los bancos y las consultoras que los revisan:

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Carga de los datos, controles de calidad y tabla de modelización con la variable objetivo `default_12m` | **Terminada** |
| 2 | Modelo de probabilidad de impago a 12 meses, con validación ordenada en el tiempo y LTV actualizado con un índice de precios de la vivienda (FHFA) | Siguiente |
| 3 | Modelo satélite: probabilidad de impago en función del paro, los tipos de interés y el precio de la vivienda | |
| 4 | Escenarios base y adverso, y simulación de pérdidas (Monte Carlo con el modelo de Vasicek): pérdida esperada, VaR al 99,9 % y *expected shortfall* | |
| 5 | Informe final | |

**Por qué interesa en consultoría de riesgos:**
- **NIIF 9** (*IFRS 9*), la norma contable de provisiones, obliga a los bancos a estimar la probabilidad de impago
  a 12 meses (préstamos sin problemas, *stage 1*) y durante toda la vida del préstamo (préstamos con más riesgo,
  *stages 2* y *3*), teniendo en cuenta cómo puede evolucionar la economía. La tabla de esta fase sirve para la
  primera y, gracias a las fechas de observación trimestrales, también para la segunda.
- **Pruebas de resistencia de los supervisores** (la Autoridad Bancaria Europea, EBA, y la Reserva Federal con
  CCAR/DFAST): el modelo satélite traduce un escenario económico a probabilidades de impago estresadas.
- **Validación de modelos:** cada regla de la variable objetivo está escrita, justificada y comprobada con una
  prueba automática. Es lo primero que pide un validador: qué es un impago, qué hipotecas entran y por qué.

## Tres hallazgos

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
estabiliza hasta marzo de 2013, con 48 meses. Por eso la Fase 3 repetirá el análisis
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

Excluir esos retrasos evita, por tanto, un pico de impagos que no existió. Pero el efecto de una moratoria cambia
con la época, así que en la Fase 2 entrará en el modelo como variable (`in_forbearance`)
([decisión 4](docs/decisions/0001-definicion-default-y-poblacion.md)). La medida es agregada: no distingue si el
cliente se puso al día o pasó a aplazar las cuotas pendientes.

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
8. **Pruebas automáticas** (*tests*). No necesitan los datos reales: usan datos inventados (*fixtures*).
   ```bash
   uv run pytest -q                  # todas las pruebas
   uv run pytest -q -m "not slow"    # solo las rápidas
   uv run ruff check . && uv run ruff format --check .
   ```

Los parámetros (último mes con datos, cosechas, cuotas atrasadas que cuentan como impago, códigos de cierre con
pérdidas, frecuencia de las fechas de observación, umbrales de calidad) están en
[configs/phase1.yaml](configs/phase1.yaml) y se comprueban al arrancar.

## Datos y licencia

- **Fuente:** Freddie Mac Single-Family Loan-Level Dataset, Release 48 (octubre de 2026), ficheros de muestra:
  50.000 préstamos elegidos al azar por año de concesión. En total, 1.350.000 préstamos (27 cosechas de 50.000).
- **Las condiciones de uso de Freddie Mac prohíben redistribuir los datos.** Este repositorio no contiene ningún
  dato de préstamos: `data/` está en `.gitignore`, las pruebas usan datos inventados (`tests/fixtures/`) y en
  `reports/` solo hay agregados.
- **Supresión de celdas pequeñas:** cualquier recuento de 1 a 9 préstamos se publica como `<10`, y se ocultan
  también (`*`) las celdas que permitirían deducirlo por diferencia. Las figuras siguen la misma regla: un valor
  oculto no se dibuja. Ningún fichero ni mensaje en pantalla contiene un identificador de préstamo (`loan_id`), y las
  pruebas lo comprueban.
- **La muestra no tiene en cuenta el volumen:** cada cosecha aporta unos 50.000 préstamos, se concedieran muchos o
  pocos ese año. Las tasas agregadas no son las de la cartera real de Freddie Mac.

## Decisiones clave

Las reglas están en [docs/SPEC.md](docs/SPEC.md), y su justificación, con las alternativas descartadas, en el
[registro de decisiones](docs/decisions/0001-definicion-default-y-poblacion.md). Las más importantes:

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

## Limitaciones

- **Antes de 2014** Freddie Mac no informa de las moratorias: en la práctica, la definición es más estricta en 2008
  que en 2020.
- **Final de la moratoria:** entre el fin de la moratoria y el momento en que el cliente se pone al día, `main` puede
  marcar un impago que no lo es. El análisis exploratorio mide su tamaño de forma agregada.
- **Cartera joven al principio:** en la fecha de inicio (`representative_from`, marzo de 2002) la antigüedad media
  es de 17 meses, frente a unos 48 en una cartera madura. Las tasas de 2002–2005 salen de hipotecas que aún no han
  llegado a la edad en que más impagan. La Fase 3 repetirá el análisis desde marzo de 2013 (`sensitivity_from`), que a
  cambio deja fuera la crisis de 2008.
- **Impagos que no se ven:** los anteriores a la compra de la hipoteca por Freddie Mac y los ocurridos en meses sin
  dato.
- **Ventanas que se solapan:** con fechas de observación trimestrales, un mismo impago aparece hasta en 4 filas. La
  Fase 2 agrupará por préstamo y dejará 12 meses de separación entre los datos de entrenamiento y los de validación.
- **El LTV actualizado que publica Freddie Mac (ELTV) solo existe desde abril de 2017** y no cubre la crisis. En la
  Fase 2 se calculará con el índice de precios de la vivienda de la FHFA.
- Detalle completo en la [SPEC, apartado 4.7](docs/SPEC.md).

## Próximas fases

- **Fase 2, probabilidad de impago:** LTV actualizado con el índice de precios de la FHFA por código postal de tres
  cifras (`zip3`) o por estado; tratamiento explícito del DTI que falta por diseño; un modelo interpretable
  (regresión logística en forma de tarjeta de puntuación, con WoE) frente a uno de *gradient boosting*; validación
  respetando el orden temporal de las fechas de observación; capacidad de ordenar el riesgo (AUC, Gini) y ajuste de
  las probabilidades a las tasas observadas (calibración).
- **Fase 3, modelo satélite:** tasa de impago trimestral por estado frente al paro, los tipos de interés y el precio
  de la vivienda. Se repetirá empezando en marzo de 2013 (`sensitivity_from`) para medir cuánto pesa la cartera
  joven de 2002 a 2012.
- **Fase 4, pérdidas:** pérdida en caso de impago (LGD) y exposición en el momento del impago (EAD) a partir de los
  campos de pérdidas; correlación implícita frente al 15 % que fija Basilea, y simulación Monte Carlo con el modelo
  de Vasicek en los escenarios de la Reserva Federal.
- **Fase 5:** informe de la prueba de resistencia.

## Estructura

```
configs/phase1.yaml            parámetros de la Fase 1, comprobados al arrancar
docs/SPEC.md                   qué hace la Fase 1 y cómo se comprueba
docs/decisions/                por qué se decidió así (registro de decisiones)
src/mortgage_stress_test/data/ ingest, quality, quality_report, target, eda, disclosure
tests/                         una prueba por regla, con datos inventados
reports/                       solo agregados: quality/, target/, eda/
```
