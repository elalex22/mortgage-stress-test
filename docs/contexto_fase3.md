# Contexto de la Fase 3: modelo satélite macro

Notas que deja la Fase 2 para la entrevista y la spec de la Fase 3. No es una spec: recoge lo decidido, lo observado y lo
que queda abierto.

## Decisiones ya tomadas
- El satélite se estima sobre el **O/E por trimestre**, no sobre la tasa bruta: el HPI ya está en la PD vía `ltv_indexed`
  (decisión 53; SPEC_fase2 §12).
- La scorecard está congelada (decisión 52) y no se modifica por el seasoning.
- El satélite **controla la composición por antigüedad**, con un planteamiento edad-periodo-cohorte (decisión 67).

## Entrada 1: seasoning en el O/E
- **Observado** en `current` (`dev`, train): O/E de 0,55 en el año 0, 0,96 en el 1 y 1,15-1,35 desde el 2. En `delinquent` es
  plano. La antigüedad no mejora el orden, pero sesga el nivel.
- **Por qué importa:** la cartera pasa de 17 meses de antigüedad media en 2002-03 a unos 48 desde 2013. Solo por madurar, el
  O/E sube, y un satélite sin control lo atribuiría a la macro.
- **Primera tarea:** confirmar el patrón con el `calibration_by_age.csv` de `full` (train, test in-time y OOT normal).
- **La dificultad:** `cohorte = periodo − edad`. Con las tres se conoce una a partir de las otras dos, así que sus tendencias
  lineales no se pueden separar sin imponer una restricción.

## Entrada 2: territorios sin índice de precios
- El `Missing` de `ltv_indexed` en `current` es Puerto Rico (88 % de las filas) y Guam (9,5 %); el resto, casos sueltos. Son el
  0,37 % del segmento, con una tasa del 1,16 % frente al 0,71 %.
- **No responden a los escenarios de HPI:** siempre caen en el mismo tramo. En `current` su PD es constante.

## Decisiones abiertas (para la entrevista)
- **Forma del control por antigüedad:** estimar por celdas edad × trimestre, o por trimestre con el peso de cada edad. En el
  segundo caso, ponderar por defaults esperados, que es el denominador del O/E.
- **Restricción edad-periodo-cohorte:** por ejemplo, macro en lugar de efectos libres de periodo, o sin efecto de cohorte
  porque FICO, DTI y LTV ya describen la originación.
- **Si el control se aplica solo a `current`,** dado que en `delinquent` el O/E es plano.
- **Proyección en la Fase 4:** la edad avanza con el horizonte, así que su efecto tiene que entrar en la PD proyectada y no
  solo usarse para limpiar el coeficiente macro.
- **Territorios sin HPI:** excluirlos del satélite y darles un ajuste aparte, aplicarles la sensibilidad media de la cartera
  o buscar otro índice de precios. En todo caso, decir cuánta exposición queda sin respuesta al HPI.
