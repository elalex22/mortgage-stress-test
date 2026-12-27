# Contexto de la Fase 3: modelo satélite macro

Notas que deja la Fase 2 para la entrevista y la spec de la Fase 3. No es una spec: recoge lo decidido, lo observado y lo
que queda abierto.

## Decisiones ya tomadas
- El satélite se estima sobre el **O/E por trimestre**, no sobre la tasa bruta: el HPI ya está en la PD vía `ltv_indexed`
  (decisión 53; SPEC_fase2 §12).
- La scorecard está congelada (decisión 52) y no se modifica por el seasoning.
- El satélite **controla la composición por antigüedad**, con un planteamiento edad-periodo-cohorte (decisión 67). La consulta por épocas lo refuerza:
  **tiene que controlar antigüedad y cosecha, no solo el periodo** (entrada 1). Las tres a la vez exigen una restricción, que se decide en la entrevista.
- Se parte de la scorecard actual, **rechazada por A2 y A3** (decisión 73). El satélite corrige el nivel, no el orden entre préstamos.
- La mora de los préstamos con ayuda se trata aquí, con el **overlay por segmento**, y no en la scorecard (decisión 73).

## Qué entrega `pd.score`
| Fichero | Para qué |
|---|---|
| `reports/pd_model/oe_by_quarter_{v}.csv` | La serie O/E por trimestre y segmento, desde 2002-03. Publicable |
| `data/processed/oe_cells/variant={v}/data.parquet` | Las mismas sumas, además por año de antigüedad, ayuda y falta de HPI. **No se publica** |
| `data/processed/pd_scores/variant={v}/data.parquet` | PD, puntos y grado fila a fila; el target se cruza por `loan_id` y `snapshot_date` |

- **Los O/E no se promedian.** El de un grupo de celdas es la suma de sus defaults entre la suma de sus esperados.
- **`in_forbearance` nulo no es "sin ayuda":** antes de 2014 no se informaba.
- **Las celdas empiezan en 1999.** Para el satélite hay que filtrar desde `representative_from` (2002-03), como hace el CSV.
- **`pd_challenger` es solo un diagnóstico.** El satélite se estima sobre la scorecard (decisión 73).
- **Los snapshots se solapan:** cada default puede contar hasta en cuatro trimestres seguidos, así que los O/E vecinos están correlacionados y los
  errores estándar normales del satélite saldrían demasiado pequeños.

### Qué se ve en la serie
Detalle en la 0002, "Lectura de la serie O/E".
- **Queda mucho ciclo por explicar.** En `current`, el O/E va de 0,28 (2020-06) a 2,60 (2009-03), aunque la PD ya incluye el precio de la vivienda.
- **Hay una sola crisis inmobiliaria.** El coeficiente macro saldrá casi entero de 2007-2011, y un escenario más grave será una extrapolación.
- **94 trimestres informan mucho menos de lo que parece.** La correlación de un trimestre con el siguiente es de 0,97 en `current` y 0,94 en `delinquent`.
  Hacen falta errores estándar robustos a la autocorrelación, pocas variables y validar por bloques de tiempo, no con trimestres sueltos.
- **Los dos segmentos se mueven a la vez** (correlación de 0,83), pero `delinquent` con menos amplitud en la crisis. Compartir la macro con distinta sensibilidad
  es una opción a valorar.
- **`strict` en 2019-2020 mide las ayudas, no la macro** (O/E de 4,32 y 3,29 en `current`). Como sensibilidad, hay que tratar esos trimestres aparte.
- **En el desarrollo, el O/E medio es 1 por construcción.** Fuera de él está por debajo: 0,71 y 0,66 en el OOT normal.

## Entrada 1: seasoning en el O/E
- **Observado** en `current` (`full`, train): O/E de 0,57 en el año 0, 0,94 en el 1 y 1,14-1,54 desde el 2. El test in-time lo
  repite (0,61 en el año 0). La antigüedad no mejora el orden, pero sesga el nivel.
- **En el OOT normal** el nivel es más bajo y la subida llega más tarde (0,50 en el año 0 y 0,71-0,74 en los años 1 a 3).
- **En `delinquent`** es casi plano en el desarrollo, pero en el OOT normal baja de 0,76 a cerca de 0,60.
- **Por qué importa:** la cartera pasa de 17 meses de antigüedad media en 2002-03 a unos 48 desde 2013. Solo por madurar, el
  O/E sube, y un satélite sin control lo atribuiría a la macro.
- **La dificultad:** `cohorte = periodo − edad`. Con las tres se conoce una a partir de las otras dos, así que sus tendencias
  lineales no se pueden separar sin imponer una restricción.
- **Contrastado por épocas** (0002, "Antigüedad por épocas: resultado"; `scripts/oe_by_age_and_epoch.py`):
  - **Año 0:** su O/E es entre 0,40 y 0,68 veces el del resto en las seis épocas. Se comporta como seasoning, pero su tamaño cambia con la época.
  - **Años 2 a 6:** un 26 % por encima del año 1, con y sin ajuste por trimestre. **El periodo no lo explica:** queda seasoning o cosecha.
  - **Años 7 y siguientes:** 2,10 veces el año 1 al ajustar, frente a 1,39 sin ajustar. Hipótesis no comprobada: selección adversa por prepago.
- **La PD se queda corta con los préstamos veteranos, en relación con los demás del mismo trimestre.** En términos absolutos no siempre: en el OOT normal su O/E
  es de 0,99, frente a 0,71 en todo `current`. Un satélite que mueva a todos por igual los subestimaría.
- **Con la v1, el satélite controla también el año 0.** Si algún día se estima sobre la v2, que ya lo lleva en la PD (`first_year`), no debe
  volver a controlarlo: se contaría dos veces.

## Entrada 2: territorios sin índice de precios
- El `Missing` de `ltv_indexed` en `current` es Puerto Rico (88 % de las filas) y Guam (9,5 %); el resto, casos sueltos. Son el
  0,37 % del segmento, con una tasa del 1,16 % frente al 0,71 %.
- **No responden a los escenarios de HPI:** siempre caen en el mismo tramo. En `current` su PD es constante.

## Entrada 3: la moratoria
- **O/E del OOT moratoria:** en forbearance, 1,77 en `current` (solo 88 defaults) y 0,14 en `delinquent`; sin forbearance, 0,39 y
  0,42.
- **No contar el periodo dos veces:** el O/E en forbearance ya incluye el efecto del periodo que estimará el satélite.
- **El 0,39-0,42 no es solo macro:** incluye préstamos que entraron en una ayuda después del snapshot.
- **Las ayudas cambian el significado de la mora** (0002, "Resultado de la consulta"). Durante el forbearance el contador sigue
  subiendo: el 82-92 % de las filas en ayuda figura con 2 o más meses y cae en el grado 12, pero la ayuda protege del default.
  - En el OOT normal, las filas de `delinquent` con ayuda, activa o pasada, bajan del 72 % (2021) al 19 % (2025). **No llegan a
    cero:** quedan programas posteriores a la COVID y desastres.
  - `delinquency_months` debería leerse junto con el estado de ayuda.
- **En un escenario con programas de ayuda, el modelo sobreestimaría los defaults de `delinquent`.** El overlay tiene que recogerlo.
- **No todo el O/E bajo ni todo el PSI de `delinquent` son ayudas:** explican la mitad del PSI del OOT normal (0,180 de 0,356). El resto
  son préstamos con un mes de mora que mejoran de grado, probablemente por la subida del HPI, que ya está en la PD.

## Entrada 4: el modelo de partida está rechazado
- A2 y A3 fallan en el OOT normal (decisión 0002, "Lectura de la validación en modo completo"). **Se usa igualmente** (decisión 73), y el
  informe de cada fase tiene que decirlo.
- **Qué límites hereda la Fase 3:** en `current`, el Gini es del 52,4 % en el OOT normal. La pérdida total será más fiable que su reparto por
  estado, grado o cosecha. Un satélite por estado depende más del orden que uno para toda la cartera.
- **La scorecard no ve a los préstamos curados.** Si su peso cambia con el tiempo, por ejemplo tras una moratoria, ese cambio irá al O/E y el
  satélite podría atribuirlo a la macro.
- La v2 está [prerregistrada](scorecard_v2_prerregistro.md) y no estará disponible en esta fase.

## Decisiones abiertas (para la entrevista)
- **Forma del control por antigüedad:** estimar por celdas edad × trimestre, o por trimestre con el peso de cada edad. En el
  segundo caso, ponderar por defaults esperados, que es el denominador del O/E.
- **Restricción edad-periodo-cohorte:** por ejemplo, macro en lugar de efectos libres de periodo, o sin efecto de cohorte
  porque FICO, DTI y LTV ya describen la originación. Esta segunda opción pierde fuerza: la consulta deja un efecto de edad o de cosecha que la PD no
  recoge, así que habría que justificarla.
- **Separar cosecha y selección:** si se compara, a igual edad, cosechas con mucho y con poco prepago, para saber si el exceso de los veteranos se repetirá.
- **Si el control se aplica solo a `current`:** en `delinquent` el O/E es casi plano en el desarrollo, pero no en el OOT.
- **Qué hacer con 2020-2021:** excluirlo del satélite, marcarlo o aplicar el overlay por segmento.
- **Ayudas en los escenarios:** si cada escenario supone o no programas de ayuda, qué parte de `delinquent` entraría en ellos y si el
  overlay se aplica solo a esas filas. También, si el O/E histórico se controla por el peso de las ayudas de cada trimestre.
- **Proyección en la Fase 4:** la edad avanza con el horizonte, así que su efecto tiene que entrar en la PD proyectada y no
  solo usarse para limpiar el coeficiente macro. Durante el escenario la cartera envejece: si se ignora, la pérdida de los veteranos saldrá baja, y la de los
  préstamos en su primer año, alta.
- **Territorios sin HPI:** excluirlos del satélite y darles un ajuste aparte, aplicarles la sensibilidad media de la cartera
  o buscar otro índice de precios. En todo caso, decir cuánta exposición queda sin respuesta al HPI.
