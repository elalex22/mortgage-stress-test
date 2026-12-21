# Proyecto
Stress test de una cartera hipotecaria con el Freddie Mac Single-Family Loan-Level Dataset (SFLLD):
Fase 1 ingesta y target -> Fase 2 modelo PD -> Fase 3 modelo satélite macro -> Fase 4 escenarios y Monte Carlo -> Fase 5 informe.
Estamos en la Fase 1. Proyecto de portfolio orientado a consultoras de riesgos.


# Entorno
- Windows. Python 3.12 gestionado con uv: usar SIEMPRE `uv run` / `uv add`, nunca pip ni otro Python del sistema.
- Paquete: src/mortgage_stress_test/ (Fase 1 en el subpaquete data/).

# Comandos
- Instalar: uv sync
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

# Trampas del SFLLD
- Hasta 09/2025, delinquency '00' puede significar "ciclo antes del primer pago".
- Desde la Release 47, en los campos de pérdidas las recuperaciones son negativas y las pérdidas positivas.
- 'RA' en delinquency = adquisición REO (cuenta como default); 'XX' = no disponible. '09' y '99' son meses de mora reales, NO nulos.
- Loan Age se reinicia al modificar el préstamo: calcular la antigüedad desde First Payment Date.
- HARP Indicator = 'Y' significa Relief Refinance; es HARP solo si además el LTV original > 80.

# Forma de trabajar
- Responder en español y explicar el porqué de las decisiones de diseño.
- Contenido didáctico, esto esta hecho para aprender como puedo modelar los datos y predecir de d distintas formas
- Sé muy explicativo
- Código e identificadores en inglés; docstrings, comentarios y docs en español.
- La lógica del target (default_12m) es lo más delicado: proponer plan y casos de test antes de implementarla.