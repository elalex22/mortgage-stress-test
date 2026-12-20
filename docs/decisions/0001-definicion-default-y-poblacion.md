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
- Los primeros años solo tienen préstamos jóvenes. `representative_from` se fijará con el EDA.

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
