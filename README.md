# Stress test de una cartera hipotecaria (Freddie Mac SFLLD)

[![tests](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml/badge.svg)](https://github.com/elalex22/mortgage-stress-test/actions/workflows/tests.yml)

> **In English.** An end-to-end credit-risk stress test of a US mortgage portfolio built on the Freddie Mac
> Single-Family Loan-Level Dataset (Release 48, 1999-2025 vintages). Phase 1, finished here, turns the raw loan-level
> files into a typed, quality-checked modelling table with a 12-month default target (`default_12m`), defined with
> explicit, tested rules for forbearance, absorbing default, ambiguous exits and right-censoring, in two variants
> (`main` and `strict`). Next phases: a PD model, a macro satellite model, Monte Carlo losses (Vasicek) under base
> and adverse scenarios, and a final report. Only code, synthetic test fixtures and small-cell-suppressed
> aggregates are published: the loan-level data are never redistributed. The documentation is in Spanish.

## Objetivo

Responder a la pregunta que se hace cualquier banco o supervisor: **si la economía empeora, ¿cuánto pierde una
cartera hipotecaria?** El proyecto reproduce, a escala de portfolio, la cadena de modelos que usan los equipos de
riesgo de crédito y las consultoras que los validan:

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Ingesta, calidad de datos y tabla de modelización con el target `default_12m` | **Terminada** |
| 2 | Modelo de PD a 12 meses (validación cruzada temporal, LTV actualizado con el índice FHFA) | Siguiente |
| 3 | Modelo satélite: PD en función de variables macro (paro, tipos, precios de la vivienda) | |
| 4 | Escenarios base y adverso, Monte Carlo de pérdidas con Vasicek: EL, VaR 99,9 %, expected shortfall | |
| 5 | Informe final | |

**Por qué interesa en consultoría de riesgos:**
- **IFRS 9** exige una PD a 12 meses (stage 1) y de toda la vida (stages 2 y 3) que incorpore información
  prospectiva. La tabla de esta fase es la base de la primera y, con los snapshots trimestrales, de la curva de
  supervivencia que lleva a la segunda.
- **Stress testing** (EBA, CCAR/DFAST de la Fed): el modelo satélite traduce un escenario macro a PD estresadas.
- **Validación de modelos:** cada regla del target está escrita, justificada y probada con un test. Es lo primero
  que pide un validador: qué es un default, qué filas entran y por qué.

## Resultados de la Fase 1

> Cifras del EDA (`reports/eda/`) sobre la carga completa: vintages 1999-2025, rendimiento hasta 06/2026, snapshots
> trimestrales de 1999-03 a 2025-06. Son tasas de la **muestra**, que no pondera por volumen (ver
> [Datos y licencia](#datos-y-licencia)).

**Tres hallazgos:**
1. **La definición de default cambia qué crisis fue peor.** El máximo de `strict` (**4,09 % en 2020-03**) supera
   al de `main` (**3,39 % en 2009-03**). Con la exención de forbearance, la COVID queda muy por debajo de 2008.
2. **La mora con ayuda por la COVID no era default.** De los préstamos que `strict` da por impagados en 2020-2021,
   solo un **7-9 %** acaba en default real en `main`, frente al **55-66 %** de las ayudas de 2014-2016.
3. **Los huracanes se ven en los datos.** En 2017 la diferencia `main − strict` se concentra en **PR, FL y TX**
   (huracanes María, Irma y Harvey).

**Tasa de default a 12 meses por fecha de snapshot.** La crisis de 2008 domina la serie de `main`: máximo del
**3,39 % en el snapshot 2009-03** (tasa anual del 3,13 % en 2009, frente al 0,6-0,9 % de 2002-2006). Hasta 2013 las
dos variantes coinciden, porque la ayuda no se informa. Desde 2014 `main` exime la mora de 90+ días con forbearance o
tras un desastre, y la diferencia se dispara con la COVID: **`strict` llega al 4,09 % en 2020-03**, por encima del
pico de 2009, mientras la tasa anual de `main` se queda en el 0,38-0,43 % en 2019-2020 frente al 2,2-2,4 % de
`strict` (las ventanas de los snapshots de 2019 ya cubren 2020). Elegir la definición de default cambia la lectura de la crisis más reciente.

![Tasa de default por snapshot](reports/eda/default_rate_by_snapshot.png)

**¿Desde cuándo es representativa la cartera?** En 1999-2001 solo hay 1-3 cohortes muy jóvenes, que casi no impagan.
`representative_from` es la primera fecha con al menos 4 vintages que pesan un 5 % o más de la cartera viva: **2002-03**
(111.180 préstamos vivos, 17 meses de antigüedad media). Desde ahí la regla se cumple siempre
([decisión 29](docs/decisions/0001-definicion-default-y-poblacion.md)). Pero 17 meses no es una cartera madura: la
antigüedad media no se estabiliza hasta **2013-03** (48 meses), y la Fase 3 repetirá el satélite desde esa fecha
como sensibilidad.

![Composición de la cartera por vintage](reports/eda/portfolio_composition.png)

**Dónde pesa la exención de forbearance.** Diferencia de tasa `main − strict` por estado. La hipótesis para 2017 era
TX y FL (huracanes Harvey e Irma); los datos la matizan: la mayor diferencia es la de **Puerto Rico (−4,22 pp,
huracán María)**, seguida de FL (−0,86 pp) y TX (−0,32 pp). En 2020 el efecto es general, con NJ, LA, NY, TX y FL
entre −2,4 y −2,7 pp.

![Diferencia main − strict por estado](reports/eda/main_minus_strict_by_state.png)

**Qué pasa al salir del forbearance.** Las filas que solo están en `main` son préstamos que `strict` ya daba por
impagados. Su tasa de default mide el riesgo al terminar la ayuda: un **55-66 % en 2014-2016** (forbearance
individual, menos de 200 filas al año), frente a un **7-9 % en 2020-2021** (27.337 y 38.643 filas). De los préstamos
en forbearance en un snapshot de 2020, solo el 5,88 % impagó en los 12 meses siguientes según `main`. La exención
evita un pico de default que no existió, pero el efecto de la ayuda cambia con la época: en la Fase 2,
`in_forbearance` entrará como variable ([decisión 4](docs/decisions/0001-definicion-default-y-poblacion.md)). La
medida es agregada: no distingue si el préstamo se regularizó o pasó a un aplazamiento del pago.

Resultado de la carga completa: ingesta sin errores Q1-Q9, **ningún aviso en W2-W10**
([informe de calidad](reports/quality/quality_report.md)); embudo de exclusiones por fecha en
[reports/target/](reports/target/); tramos de FICO, LTV y DTI, curvas de seasoning y embudo por año en
[reports/eda/eda_report.md](reports/eda/eda_report.md).

## Cómo reproducirlo

Requisitos: Windows, macOS o Linux con [uv](https://docs.astral.sh/uv/). uv instala Python 3.12 y las dependencias
exactas de `uv.lock`; no hace falta otro Python.

1. **Descargar los datos.** Crear una cuenta gratuita en *Clarity*, el portal de datos de Freddie Mac
   ([página del dataset](https://www.freddiemac.com/research/datasets/sf-loanlevel-dataset)), aceptar los términos
   de uso y descargar los ficheros *sample* de la Release 48: `sample_1999.zip` a `sample_2025.zip`.
2. **Colocarlos en `data/raw/`.** Descomprimir cada zip en `data/raw/sample_YYYY/` (o dejar los `.txt`
   directamente en `data/raw/`). Cada uno contiene `sample_orig_YYYY.txt` y `sample_perf_YYYY.txt`.
3. **Instalar el entorno:**
   ```bash
   uv sync
   ```
4. **Ingesta** (texto → Parquet tipado en `data/interim/`, con los controles Q1-Q8). Para desarrollar basta la lista
   `dev` (7 vintages); los resultados usan la `full`:
   ```bash
   uv run python -m mortgage_stress_test.data.ingest --vintage-set full
   ```
5. **Informe de calidad** (`reports/quality/`):
   ```bash
   uv run python -m mortgage_stress_test.data.quality_report
   ```
6. **Tabla de modelización**, una ejecución por variante (`data/processed/` y `reports/target/`):
   ```bash
   uv run python -m mortgage_stress_test.data.target --variant main
   uv run python -m mortgage_stress_test.data.target --variant strict
   ```
7. **EDA** (`reports/eda/`): figuras, tablas y `eda_report.md`. Imprime el `representative_from` sugerido.
   ```bash
   uv run python -m mortgage_stress_test.data.eda
   ```
8. **Tests** (no necesitan datos reales: usan fixtures sintéticos):
   ```bash
   uv run pytest -q                  # suite completa
   uv run pytest -q -m "not slow"    # solo los rápidos
   uv run ruff check . && uv run ruff format --check .
   ```

Los parámetros (fin de datos, vintages, umbral de mora, códigos de default, frecuencia de snapshots, umbrales de
calidad) están en [configs/phase1.yaml](configs/phase1.yaml) y se validan al arrancar.

## Datos y licencia

- **Fuente:** Freddie Mac Single-Family Loan-Level Dataset, Release 48 (octubre de 2026), ficheros *sample*:
  50.000 préstamos elegidos al azar por año de originación.
- **Los términos de uso de Freddie Mac prohíben redistribuir los datos.** Este repositorio no contiene ningún dato
  de préstamos: `data/` está en `.gitignore`, los tests usan fixtures sintéticos (`tests/fixtures/`) y en
  `reports/` solo hay agregados.
- **Supresión de celdas pequeñas:** cualquier recuento con 1 a 9 préstamos se publica como `<10`, y se ocultan las
  celdas (`*`) que permitirían deducirlo por diferencia. Las figuras siguen la misma regla: un valor oculto no se
  dibuja. Ningún fichero ni mensaje de terminal contiene un `loan_id`, y los tests lo comprueban.
- **La muestra no pondera por volumen:** cada vintage aporta unos 50.000 préstamos, se originaran muchos o pocos. Las
  tasas agregadas no son las de la cartera real de Freddie Mac.

## Decisiones clave

Las reglas están en [docs/SPEC.md](docs/SPEC.md) y su justificación, con las alternativas descartadas, en el
[registro de decisiones](docs/decisions/0001-definicion-default-y-poblacion.md). Las más importantes:

- **Default** (decisiones 2-6): 90+ días de mora, adquisición REO o una baja con pérdida (ZBC 02, 03, 09, 15) en los
  12 meses siguientes al snapshot. Una modificación no es default.
- **Default absorbente** (decisión 2): tras el primer evento, el préstamo sale de la población aunque se cure.
- **Forbearance y desastre** (decisión 4): en `main` la mora con ayuda pactada no dispara el default; `strict` sirve
  de sensibilidad. Como el default es absorbente, cada variante tiene su propia tabla (decisión 14).
- **Salidas ambiguas y meses desconocidos** (decisiones 7 y 13): se excluye solo la fila afectada, y cada exclusión
  se cuenta en un embudo que debe cuadrar (Q9).
- **Censura por la derecha:** una fecha sin 12 meses de futuro se descarta entera; conservar solo sus defaults
  inflaría la tasa.
- **Nulos estructurales** (decisiones 16, 17 y 20): el DTI de las Relief Refinance, el `XX` previo al primer pago y
  `vantage_score` faltan por diseño y se tratan aparte de los nulos reales.
- **Sin fuga de información:** las variables solo usan datos hasta el snapshot; un test cambia todo el futuro y
  comprueba que no se mueven.

## Limitaciones

- **Antes de 2014** no se informa la ayuda: la definición es de hecho más estricta en 2008 que en 2020.
- **Salida del forbearance:** entre el fin de la ayuda y la regularización, `main` puede marcar un default que no lo
  es. El EDA mide su tamaño de forma agregada.
- **Cartera joven al principio:** en `representative_from` (2002-03) la antigüedad media es de 17 meses, frente a
  unos 48 en una cartera madura. Las tasas de 2002-2005 salen de préstamos que aún no han llegado a su edad de más
  riesgo. La Fase 3 hará una sensibilidad desde 2013-03 (`sensitivity_from`), que a cambio deja fuera la crisis de
  2008.
- **Defaults no observables:** los anteriores a la adquisición por Freddie Mac y los ocultos en meses sin dato.
- **Ventanas solapadas:** con snapshots trimestrales, un default aparece hasta en 4 filas. La Fase 2 agrupará por
  préstamo y dejará 12 meses entre entrenamiento y validación.
- **ELTV solo desde 04/2017:** no cubre la crisis; el LTV actualizado se calculará en la Fase 2 con el índice FHFA.
- Detalle completo en [SPEC §4.7](docs/SPEC.md).

## Próximas fases

- **Fase 2, PD:** LTV actualizado con el índice de precios FHFA por `zip3` o estado; tratamiento explícito del DTI
  estructural; modelo interpretable (scorecard logístico con WoE) frente a gradient boosting; validación cruzada
  temporal de ventana expansiva por `snapshot_date`; discriminación (AUC, Gini) y calibración.
- **Fase 3, satélite macro:** tasa de default trimestral por estado frente a paro, tipos y precios de la vivienda;
  sensibilidad con inicio en `sensitivity_from` (2013-03) para medir el peso de la cartera joven de 2002-2012.
- **Fase 4, pérdidas:** LGD y EAD desde los campos de pérdidas, correlación implícita frente al 15 % de Basilea y
  Monte Carlo con Vasicek en los escenarios de la Fed.
- **Fase 5:** informe de stress test.

## Estructura

```
configs/phase1.yaml            parámetros de la Fase 1, validados al arrancar
docs/SPEC.md                   qué hace la Fase 1 y cómo se comprueba
docs/decisions/                por qué (registro de decisiones)
src/mortgage_stress_test/data/ ingest, quality, quality_report, target, eda, disclosure
tests/                         un test por regla, con fixtures sintéticos
reports/                       solo agregados: quality/, target/, eda/
```
