# Proyecto
Stress test de una cartera hipotecaria con el Freddie Mac Single-Family Loan-Level Dataset (SFLLD):
Fase 1 ingesta y target -> Fase 2 modelo PD -> Fase 3 modelo satélite macro -> Fase 4 escenarios y Monte Carlo -> Fase 5 informe.
Fases 1, 2 y 3 cerradas (v0.1-fase1, v0.2-fase2 y v0.3-fase3). Lo siguiente es la Fase 4 (LGD/EAD, correlación y Monte Carlo): reglas en docs/SPEC_fase4.md y el porqué en docs/decisions/0004-perdidas-montecarlo.md (decisiones 94-127); plan por entregas en docs/plan_fase4.md. No cambiarlo sin actualizar los dos y los tests. Proyecto de portfolio orientado a consultoras de riesgos.


# Entorno
- Windows. Python 3.12 gestionado con uv: usar SIEMPRE `uv run` / `uv add`, nunca pip ni otro Python del sistema.
- Paquete: src/mortgage_stress_test/ (Fase 1 en el subpaquete data/; Fase 2 en el subpaquete pd/; Fase 3 en el subpaquete satellite/).

# Comandos
- Instalar: uv sync
- Entrenar la PD (binning, filtros, forward y scorecards): uv run python -m mortgage_stress_test.pd.train --mode dev|full (--mode manda sobre sampling.mode, que se queda en full; dev escribe en reports/pd_model/dev/ y models/dev/, fuera del repo)
- Entrenar el retador LightGBM (después de pd.train; solo lee train y calibración): uv run python -m mortgage_stress_test.pd.train_challenger --mode dev|full (rejilla prerregistrada: no se amplía ni se cambia tras ver resultados, decisiones 69 y 70)
- Validar la PD (métricas, semáforo, veredicto, comparación con el retador e informe): uv run python -m mortgage_stress_test.pd.validate --mode dev|full (necesita antes pd.train y pd.train_challenger; dev: solo train y CV; el test in-time y el OOT se abren SOLO con full y el modelo definitivo, decisión 65; un rechazo devuelve 0, decisión 64)
- Puntuar toda la tabla y sacar la serie O/E de la Fase 3 (después de pd.validate): uv run python -m mortgage_stress_test.pd.score --variant main|strict (sin --mode: solo el modelo definitivo; --config es configs/phase3.yaml, que apunta a phase2.yaml; pd_scores, oe_cells y oe_cells_state se quedan en data/, solo se publica oe_by_quarter_{v}.csv)
- Datos macro y escenarios de la Fase 3: uv run python -m mortgage_stress_test.satellite.external [--refresh] (a data/external/; clave de FRED en .env)
- Etapa 1 del satélite, índice del ciclo (después de pd.score): uv run python -m mortgage_stress_test.satellite.index --variant main|strict (publica en reports/satellite/)
- Etapa 2, criterios, contraste por estado e informe (después de satellite.index con las dos variantes): uv run python -m mortgage_stress_test.satellite.fit (todo prerregistrado: no se cambian especificaciones ni criterios tras ver resultados; un rechazo devuelve 0, decisión 92)
- Escenarios y overlay (después de satellite.fit; se niega si el índice cambió después): uv run python -m mortgage_stress_test.satellite.scenarios
- Tests: uv run pytest -q   | un fichero: uv run pytest tests/test_target.py -q
- Tests rápidos: uv run pytest -q -m "not slow" (los ejecuta el hook Stop al terminar cada turno).
- Suite completa: uv run pytest -q, OBLIGATORIA antes de cada commit; el hook no ejecuta los tests marcados con @pytest.mark.slow.
- Marcar con @pytest.mark.slow los tests que tarden más de ~1 s, para que el hook siga por debajo de ~40 s.
- Lint/format: uv run ruff check --fix . && uv run ruff format .

# Datos (crítico)
- Los datos de Freddie Mac (data/) NUNCA se commitean ni se copian a tests/, reports/ o notebooks con salida.
- Los tests usan SOLO fixtures sintéticos en tests/fixtures/.
- Para explorar datos reales, inspeccionar esquemas, recuentos y agregados, nunca filas de préstamos.
- Ficheros SFLLD: delimitados por '|', SIN cabecera, layout Release 47+. Leer todo como VARCHAR en la capa raw; no inferir tipos.

# Decisiones de negocio
- Definición de default, ventana y exclusiones: docs/SPEC.md §Default. No cambiarlas sin actualizar SPEC.md y los tests.
- Códigos "no disponible" -> NULL en la capa tipada, nunca en la raw. Son PROPIOS DE CADA COLUMNA (docs/SPEC.md §2): nunca aplicar una lista global.
- Modelo de PD: docs/SPEC_fase2.md; el porqué, en docs/decisions/0002-modelo-pd.md (decisiones 31-73). No cambiarlo sin actualizar los dos y los tests.
- La scorecard es la campeona aunque su veredicto es RECHAZADO (A2 y A3) (decisión 73): está congelada; no se reentrena, ni se bajan los umbrales, ni se sustituye por el retador. La v2 es trabajo futuro: docs/scorecard_v2_prerregistro.md no se modifica; lo que se aprenda se anota en la 0002.
- Nunca variables de calendario (snapshot_date, vintage) como predictores, ni las que lo encubren: orig_interest_rate, current_interest_rate y orig_upb (decisión 45) y channel sin agrupar, cuya T solo existe hasta la cosecha 2008 (decisión 58; se usa channel_group). Lista en FORBIDDEN_PREDICTORS de pd/config.py. Las formas del binning se fijan a priori en configs/, nunca mirando los datos. ltv_indexed es obligatoria: si es redundante con orig_ltv, sale orig_ltv.
- El satélite de la Fase 3 se estima sobre el O/E por trimestre, no sobre la tasa bruta (decisión 53: el HPI ya está en la PD vía ltv_indexed), y controla antigüedad y cosecha, no solo el periodo (decisión 67 y nota de la 73: la scorecard no las incluye y no se modifica). Lo que hereda la Fase 3: docs/contexto_fase3.md.
- Modelo satélite: docs/SPEC_fase3.md; el porqué, en docs/decisions/0003-modelo-satelite.md (decisiones 74-93). No cambiarlo sin actualizar los dos y los tests; los criterios, el repliegue y las sensibilidades se fijaron antes de estimar.
- El modelo satélite está RECHAZADO en los dos segmentos y la Fase 4 usa el repliegue (decisión 92): no se reespecifica, no se prueban más variables ni se bajan los criterios. La Fase 4 NO calcula con las filas `used = true` de reports/satellite/: recalcula el índice, los efectos de edad y cosecha y el overlay con rendimiento solo hasta 2025-12, sin tocar reports/satellite/ (decisiones 117 y 122, SPEC_fase4 §2); lo publicado en la Fase 3 queda como sensibilidad. Con el repliegue el paro del escenario no interviene: el adverso de la Fed y la repetición 2007-2011 comparten índice y en la PD solo difieren por el precio de la vivienda (0003, "Lectura de los resultados"). El cambio posterior a los resultados (P21) está en SPEC_fase3 §13.
- Clave de FRED solo en .env (FRED_API_KEY); nunca en código, logs ni ficheros.

# Trampas del SFLLD
- Hasta 09/2025, delinquency '00' puede significar "ciclo antes del primer pago".
- Desde la Release 47, en los campos de pérdidas las recuperaciones son negativas y las pérdidas positivas.
- 'RA' en delinquency = adquisición REO (cuenta como default); 'XX' = no disponible. '09' y '99' son meses de mora reales, NO nulos.
- Loan Age se reinicia al modificar el préstamo: calcular la antigüedad desde First Payment Date.
- HARP Indicator = 'Y' significa Relief Refinance; es HARP solo si además el LTV original > 80.
- Channel 'T' = "Third Party Origination - Not Specified" (terceros sin decir si Broker o Correspondent; también canal desconocido). Solo existe hasta la cosecha 2008; desde 2009 se desglosan B y C. Se armoniza en channel_group: retail (R) frente a tpo (B, C, T) (decisión 58).

# Forma de trabajar
- Responder en español y explicar el porqué de las decisiones de diseño.
- Contenido didáctico, esto esta hecho para aprender como puedo modelar los datos y predecir de d distintas formas
- Sé muy explicativo
- Código e identificadores en inglés; docstrings, comentarios y docs en español.
- La lógica del target (default_12m) es lo más delicado: proponer plan y casos de test antes de implementarla.