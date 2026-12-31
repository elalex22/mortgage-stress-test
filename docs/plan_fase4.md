# Plan de implementación de la Fase 4

Reglas: [SPEC_fase4.md](SPEC_fase4.md). Cada entrega termina **parando**: se revisa, y solo entonces se hace commit y se pasa a
la siguiente. El código se prueba con datos sintéticos; los comandos con datos reales **los lanza quien usa el proyecto**.

| # | Entrega | Tests | Comando con datos reales (al terminarla) |
|---|---|---|---|
| 1 | Casos de test de curados y stock, y este plan | LP01-LP14 (escritos, saltados) | Ninguno |
| 2 | Configuración, grupos de la cartera, curados y stock | LC01, LC02, LP01-LP16 | `loss.inputs` (cuadre de la cartera) |
| 3 | Corte de información e índice cortado, edad, cosecha y overlay | LC03, LW01-LW07 | `loss.inputs` |
| 4 | Matriz de curas, prepago y recaída | LJ03-LJ06 | `loss.transitions --variant main` y `strict` |
| 5 | LGD: liquidación, severidad y *downturn* | LG01-LG08 | `loss.lgd --variant main` y `strict` |
| 6 | Proyección, escenarios, descomposición, rejilla y sus sensibilidades | LJ01, LJ02, LJ07-LJ10, LE01, LE02 | `loss.scenarios` |
| 7 | Correlación, persistencia y enlace LGD-Z | LR01-LR05 | `loss.correlation` |
| 8 | Monte Carlo, Basilea, curva de `ρ` y granularidad | LM01-LM09 | `loss.montecarlo` |
| 9 | Reconciliación, criterios, atribución, ponderación por cosecha e informe | LE03, LA01-LA05, LO01-LO03 | `loss.reconcile` |

Después de la 9, la lectura de los resultados se escribe en la 0004, sin cambiar criterios.

## En todas las entregas
- **LW01** (cambiar lo posterior a 2025-12 no mueve nada) crece con cada pieza que se estima.
- Antes de cada commit, la suite completa y `ruff`.
- El comando exacto, lo que debe salir y qué revisar se dan al final de la entrega. Si algo no cuadra con datos reales, se
  corrige el código; las reglas de la spec no se cambian mirando resultados.
