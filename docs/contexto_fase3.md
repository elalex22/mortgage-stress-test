# Contexto de la Fase 3: modelo satélite macro

Notas que deja la Fase 2 para la entrevista y la spec de la Fase 3. No es una spec: recoge lo decidido, lo observado y lo
que queda abierto.

## Decisiones ya tomadas
- El satélite se estima sobre el **O/E por trimestre**, no sobre la tasa bruta: el HPI ya está en la PD vía `ltv_indexed`
  (decisión 53; SPEC_fase2 §12).
- La scorecard está congelada (decisión 52) y no se modifica por el seasoning.
- El satélite **controla la composición por antigüedad**, con un planteamiento edad-periodo-cohorte (decisión 67).

## Entrada 1: seasoning en el O/E
- **Observado** en `current` (`full`, train): O/E de 0,57 en el año 0, 0,94 en el 1 y 1,14-1,54 desde el 2. El test in-time lo
  repite (0,61 en el año 0). La antigüedad no mejora el orden, pero sesga el nivel.
- **En el OOT normal** el nivel es más bajo y la subida llega más tarde (0,50 en el año 0 y 0,71-0,74 en los años 1 a 3).
- **En `delinquent`** es casi plano en el desarrollo, pero en el OOT normal baja de 0,76 a cerca de 0,60.
- **Por qué importa:** la cartera pasa de 17 meses de antigüedad media en 2002-03 a unos 48 desde 2013. Solo por madurar, el
  O/E sube, y un satélite sin control lo atribuiría a la macro.
- **La dificultad:** `cohorte = periodo − edad`. Con las tres se conoce una a partir de las otras dos, así que sus tendencias
  lineales no se pueden separar sin imponer una restricción.

## Entrada 2: territorios sin índice de precios
- El `Missing` de `ltv_indexed` en `current` es Puerto Rico (88 % de las filas) y Guam (9,5 %); el resto, casos sueltos. Son el
  0,37 % del segmento, con una tasa del 1,16 % frente al 0,71 %.
- **No responden a los escenarios de HPI:** siempre caen en el mismo tramo. En `current` su PD es constante.

## Entrada 3: la moratoria
- **O/E del OOT moratoria:** en forbearance, 1,77 en `current` (solo 88 defaults) y 0,14 en `delinquent`; sin forbearance, 0,39 y
  0,42.
- **No contar el periodo dos veces:** el O/E en forbearance ya incluye el efecto del periodo que estimará el satélite.
- **El 0,39-0,42 no es solo macro:** incluye préstamos que entraron en una ayuda después del snapshot.

## Entrada 4: el modelo de partida está rechazado
- A2 y A3 fallan en el OOT normal (decisión 0002, "Lectura de la validación en modo completo"). La Fase 2 tiene que decidir
  qué hacer con él antes de cerrarse.

## Decisiones abiertas (para la entrevista)
- **Forma del control por antigüedad:** estimar por celdas edad × trimestre, o por trimestre con el peso de cada edad. En el
  segundo caso, ponderar por defaults esperados, que es el denominador del O/E.
- **Restricción edad-periodo-cohorte:** por ejemplo, macro en lugar de efectos libres de periodo, o sin efecto de cohorte
  porque FICO, DTI y LTV ya describen la originación.
- **Si el control se aplica solo a `current`:** en `delinquent` el O/E es casi plano en el desarrollo, pero no en el OOT.
- **Qué hacer con 2020-2021:** excluirlo del satélite, marcarlo o aplicar el overlay por segmento.
- **Proyección en la Fase 4:** la edad avanza con el horizonte, así que su efecto tiene que entrar en la PD proyectada y no
  solo usarse para limpiar el coeficiente macro.
- **Territorios sin HPI:** excluirlos del satélite y darles un ajuste aparte, aplicarles la sensibilidad media de la cartera
  o buscar otro índice de precios. En todo caso, decir cuánta exposición queda sin respuesta al HPI.
