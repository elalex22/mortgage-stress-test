# Prerregistro de la scorecard v2

- **Estado:** prerregistrada, sin código ni ajuste. Es trabajo futuro (decisión 73).
- **Fecha:** 2026-12-27
- **Modelo de partida:** la scorecard congelada de la Fase 2 (v1), rechazada por A2 y A3
  ([0002](decisions/0002-modelo-pd.md), "Lectura de la validación en modo completo").

**Qué es un prerregistro.** Escribir, antes de tener los datos, qué se va a probar, cómo y qué resultado contaría como éxito. Después
de ver un resultado es fácil encontrar una regla que lo dé por bueno, incluso sin querer. Si la regla ya está escrita y fechada, no se
puede acomodar.

## 1. Qué se sabía al escribirlo

- **El diseño nace de mirar el OOT.** Que falta el historial de mora se midió con el retador en el OOT normal (B − C, +8,7 puntos).
  Ese periodo ha inspirado la v2, así que **no puede examinarla**: saldría favorecida.
- **El OOT está gastado:** se evaluó con los 100 buckets y no queda ninguna muestra sin mirar (0002, "Qué muestras quedan sin abrir").
- **Los buckets [50, 100) del desarrollo** no los ha usado ningún modelo ni métrica. No están intactos: el EDA publicó tasas agregadas de
  toda la cartera, y `pd.score` publicará el O/E de la v1 por trimestre con todos los préstamos. Con ellos **no** se calculará ningún
  Gini, KS ni tabla por grado antes del examen, ni se guardará un O/E separado de esos buckets.
- **Este documento es anterior** a la primera ejecución de `pd.score` con datos reales, que dará el O/E por antigüedad y trimestre. El
  commit lo acredita.

## 2. Alcance

- **Solo cambia la scorecard de `current`,** donde falla A3. `delinquent` conserva la v1.
- **La v2 no arregla la causa del fallo de A2.** El PSI de `delinquent` viene en buena parte de préstamos con ayuda, y eso se trata en la
  Fase 3 con el overlay (decisión 73). Con otra moratoria masiva, A2 volvería a fallar.

## 3. Variables que se añaden

Se suman a las 24 candidatas de [SPEC_fase2 §4.2](SPEC_fase2.md), que siguen con su forma y sus reglas.

| Variable | Definición | Papel | Justificación económica |
|---|---|---|---|
| `recently_cured` | Al corriente en `t` y `max_delinquency_12m >= 1` | Candidata binaria | Quien se retrasó hace poco y se puso al día ha mostrado que su margen es estrecho |
| `ltv_vs_origin` | `ltv_indexed / orig_ltv` | Candidata numérica, forma **creciente** | Por encima de 1, la deuda pesa más sobre la vivienda que al firmar: el colchón ha menguado |
| `first_year` | `loan_age_months <= 12` | Binaria **obligatoria** | Quien acaba de pasar el examen de concesión rara vez impaga en los primeros meses |

### `recently_cured`: corrige un defecto del proceso
- En la v1, `max_delinquency_12m` y `months_delinquent_12m` quedaron en un solo tramo, con IV 0. La causa probable es el mínimo del 5 % de
  las filas de las numéricas (decisión 71).
- Como binaria se le aplica la regla de la decisión 55: 50 eventos, 50 no eventos y 10 préstamos por tramo, sin mínimo de filas.
- **Riesgo conocido:** un préstamo curado tras una moratoria no es igual que uno curado por sus medios. Si las ayudas cambian lo que
  significa la mora, también cambian lo que significa haberla superado.

### `ltv_vs_origin`: la relación entre los dos LTV
- El par `orig_ltv` × `ltv_indexed` es la primera interacción de LGBM-B y LGBM-C en `current`. En la v1, `orig_ltv` cayó por F3 (correlación
  de 0,743 con `ltv_indexed`), y con él la comparación entre los dos.
- **Exenta de F2, no de F3.** Su PSI se mueve con los precios de la vivienda, igual que el de `ltv_indexed` (decisión 43), y se publica. Si
  su correlación con `ltv_indexed` supera 0,7, sale: la obligatoria manda.
- Responde a los escenarios de precios de la Fase 4. Sin HPI (Puerto Rico y territorios) es nula y va al `Missing`.

### `first_year`: entra por calibración, no por orden
- **Qué corrige:** en `current`, la PD de la v1 casi duplica la tasa observada en el primer año (O/E de 0,57 en el train y 0,61 en el test
  in-time). El forward elige por Gini y no puede verlo. Por eso es obligatoria.
- **Por qué `<= 12` y no `< 12`:** `loan_age_months` vale 1 en la primera cuota. El año 0 de `calibration_by_age.csv` son los valores 1 a 12.
- **Por qué no se fuerza la curva entera.** El O/E por edad mezcla dos cosas:
  - **Año 0:** hay préstamos en su primer año en todas las épocas, así que su O/E bajo parece seasoning.
  - **Años 2 a 6:** están confundidos con la crisis. Las cosechas de 2005-2007 tenían esa edad en 2008-2011. Eso explicaría que
    `loan_age_months` baje el Gini fuera de tiempo (entre 0,57 y 1,04 puntos en el forward).

  Forzar la curva metería el efecto de la crisis en la PD, y se contaría dos veces: ahí y en el satélite.
- **Las dos lecturas son hipótesis, NO comprobadas.** Lo publicado agrega todas las épocas. La del año 0 se podrá contrastar con el O/E por
  edad y trimestre de `pd.score`. Lo que salga se anotará en la 0002, **sin cambiar este documento**.
- `loan_age_months` continua sigue como candidata normal, con forma de pico. El resto del seasoning se queda en el satélite (decisión 67).

## 4. Reglas de selección

1. **Mismas muestras y mismo proceso que la v1:** train [0, 25) del desarrollo 2002-03 a 2018-12, los cinco folds de selección, y los
   parámetros de binning de [configs/phase2.yaml](../configs/phase2.yaml).
2. **Obligatorias:** `ltv_indexed` y `first_year`, exentas de F1-F3, con su IV y su PSI publicados.
3. **Filtros F1-F3** con los límites actuales (IV 0,02, PSI 0,25, |ρ| 0,7). Exentas de F2: `loan_age_months`, `upb_ratio` y `ltv_vs_origin`.
4. **Forward** por Gini medio en los folds. Para con menos de 0,5 puntos de mejora o 15 variables. F4 (VIF < 5) y F5 (signo) bloquean en el
   ajuste con el desarrollo completo.
5. **Si `first_year` no cumple F4 o F5,** sale del modelo y se publica como hallazgo. El criterio del año 0 se mide igual.
6. **Si alguna variable nueva no entra, no se fuerza ni se redefine.** Una v2 sin `recently_cured` también es un resultado.

## 5. Examen

### Muestras

| Muestra | Para qué | Decide |
|---|---|---|
| Buckets [50, 100) del desarrollo | Sobreajuste: préstamos nuevos, misma época | A1 y año 0 |
| Snapshots 2025-09, 2025-12 y 2026-03 | Lectura provisional | **No**, sin veredicto |
| Snapshots desde 2026-06 | Examen decisivo, con todos los préstamos | A2, A3 y año 0 |

**Por qué no sirven los primeros trimestres nuevos.** El último snapshot ya visto es 2025-06, y su ventana de 12 meses acaba en 2026-06. Los
siguientes comparten con ella parte de sus impagos:

| Snapshot | Ventana | Meses ya vistos |
|---|---|---|
| 2025-09 | 2025-10 a 2026-09 | 9 |
| 2025-12 | 2026-01 a 2026-12 | 6 |
| 2026-03 | 2026-04 a 2027-03 | 3 |
| **2026-06** | 2026-07 a 2027-06 | **0** |

**Cuándo se hace.** Con la primera versión del SFLLD que tenga rendimiento **hasta 2027-09 o después**: así hay al menos dos snapshots limpios,
2026-06 y 2026-09. Se usan todos los limpios que traiga esa versión, ni uno menos. No se espera a otra porque el resultado no guste. Con dos
snapshots, el intervalo del Gini de `current` fue de unos ±2 puntos en 2025.

### Criterios

Los umbrales son los de [SPEC_fase2 §7.2 y §7.3](SPEC_fase2.md). No se tocan.

| # | Condición de rechazo | Dónde |
|---|---|---|
| A1 | Rojo en cualquier dimensión del semáforo, por segmento o en total (O/E por grado incluido) | [50, 100) |
| A2 | Rojo de Gini o de PSI, por segmento o en total | Snapshots desde 2026-06 |
| A3 | Gini de `current` < 60 % | [50, 100) y snapshots desde 2026-06 |
| E0 | O/E de `current` en el año 0, fuera de 1 ± 0,20 | [50, 100) |
| E0 | O/E del año 0 dividido entre el del resto de `current`, fuera de 1 ± 0,20 | Snapshots desde 2026-06 |

- **Decide el valor puntual,** con el intervalo del Gini al lado, como en la v1.
- **Por qué E0 es un cociente en los trimestres nuevos.** El nivel de todo el segmento lo mueve el ciclo, y eso es cosa del satélite. Dividir
  entre el resto deja solo lo propio del primer año.
- **E0 en [50, 100) es casi automático.** Con `first_year` en el modelo, el logit iguala a 1 el O/E de ese grupo en el train. Ahí solo detecta
  sobreajuste. **La prueba que cuenta es la de los trimestres nuevos.**
- **E0 necesita al menos 30 defaults** en el año 0, observados o esperados (§7.2). Si no los hay, no se da por cumplido.

### Comparación con la v1
La v1 se puntúa en las mismas filas y se publica v2 − v1 en Gini, con el bootstrap pareado por préstamo de la decisión 70. Es informativa:
**ganar a la v1 no es aprobar.**

## 6. Qué se espera ver

Juicios anteriores a cualquier ajuste, no resultados. En puntos de Gini de `current`:

| Medida | [50, 100) | Snapshots desde 2026-06 | Por qué |
|---|---|---|---|
| v2 − v1 | +2 a +5 | +4 a +8 | Todo el historial aportó +4,3 y +8,7 en LightGBM; un indicador binario recoge una parte |
| Gini de la v2 | 63 a 67 % | 58 a 64 % | La v1 dio un 55,9 % en 2025. **A3 puede salir en cualquier sentido** |
| E0 | 0,9 a 1,1 | 1,0 a 1,3 | Ver debajo |

- **E0 puede fallar por exceso.** En la v1, el O/E relativo del año 0 es de 0,50 en el train, 0,53 en el test in-time y 0,62 en el OOT normal. Si se
  aplica al OOT normal la corrección que pide el train, sale cerca de **1,24**: fuera del límite. Es una cuenta aproximada con las cifras
  publicadas, que no tiene en cuenta el reajuste de los demás coeficientes. Significa que la ventaja del primer año no es igual en todas las
  épocas. Se sabía al fijar el ±0,20, y no se ensancha.
- **`ltv_vs_origin` puede caer por F3,** porque comparte numerador con `ltv_indexed`.
- **Contradiría lo esperado:** que `recently_cured` no entrase, o que v2 − v1 no se distinguiera de 0 en los trimestres nuevos.

## 7. Disciplina

1. **Congelar antes de abrir.** La v2 se ajusta y se commitea **antes** de cargar datos de rendimiento posteriores a 2026-06. El examen comprueba
   que el modelo de `models/` es el publicado, como hace `pd.validate`.
2. **[50, 100) se abre una vez,** con la v2 ya congelada. Si falla A1, no se retoca para volver a medir en los mismos buckets.
3. **Un solo uso.** Los trimestres nuevos examinan esta v2. Si se rechaza, una v3 necesitará otros.
4. **Los errores de código sí se corrigen,** y se anotan en la 0002 con lo que ya se hubiera visto.
5. **La versión nueva del SFLLD se comprueba primero,** solo con recuentos: si conserva los mismos préstamos, si ha revisado el pasado y si ha
   cambiado alguna definición. Si algo de eso afecta al examen, se escribe cómo se tratará **antes** de puntuar.
6. **Todo cambio de este documento** va fechado, con su motivo y sin borrar lo anterior.

## 8. Qué pasa después

- **Si se acepta:** una decisión nueva sobre si sustituye a la v1. El satélite se reestimaría sobre su O/E (decisión 53) y **no volvería a
  controlar el año 0**, que ya estaría en la PD. El resto de la curva de antigüedad seguiría en el satélite.
- **Si se rechaza:** se publica igual, con el mismo detalle. La v1 sigue como campeona, con sus limitaciones.
