# Cómo elige `optbinning` los cortes

Nota breve para entender el binning de la Fase 2 ([SPEC_fase2.md](SPEC_fase2.md) §5.1, decisión 47). Resume el
método de la librería (G. Navas-Palencia, *Optimal binning: mathematical programming formulation*, 2020). **Por
contrastar** con la documentación de la versión instalada: los nombres y valores por defecto pueden cambiar entre
versiones.

## El problema

Una scorecard con WoE convierte cada variable continua en unos pocos tramos. Elegir los cortes a ojo o por cuantiles
tiene dos problemas: los tramos pueden no tener sentido económico (dientes de sierra) y no aprovechan al máximo el
poder predictivo. El binning óptimo lo plantea como un problema de optimización:

> Entre todas las formas de agrupar la variable en tramos consecutivos, elegir la que **maximiza el poder
> predictivo** (el IV) **cumpliendo unas restricciones** (forma, tamaño mínimo, número de tramos...).

## Paso 1: pretramos

No se prueban todos los cortes posibles (con millones de valores serían demasiados). Primero se divide la variable en
un número pequeño de **pretramos** (`max_n_prebins`, 20 en la spec), cada uno con un tamaño mínimo
(`min_prebin_size`):

- Por defecto, con un árbol de decisión (`prebinning_method="cart"`): elige los cortes que mejor separan defaults
  de no defaults.
- Alternativas: cuantiles, intervalos iguales o MDLP.

Los cortes finales **siempre son un subconjunto de los cortes de los pretramos**. El paso 2 solo decide cuáles se
quitan, es decir, qué pretramos vecinos se fusionan.

## Paso 2: optimización con restricciones

Con `n` pretramos hay `n − 1` cortes candidatos. Para cada posible tramo (un bloque de pretramos consecutivos), la
librería calcula su contribución al IV:

```
IV_tramo = (% no eventos − % eventos) × ln(% no eventos / % eventos)
```

Después resuelve un problema de **programación entera** con variables binarias: cada una dice si un bloque de
pretramos forma un tramo final. El objetivo y las restricciones son:

| Elemento | Significado | En la Fase 2 |
|---|---|---|
| Objetivo | Maximizar la suma del IV de los tramos (`divergence="iv"`) | IV |
| Partición | Cada pretramo pertenece exactamente a un tramo, y los tramos son consecutivos | Siempre |
| `monotonic_trend` | La tasa de default por tramo es creciente, decreciente, con un pico, con un valle... | Forma fijada a priori por variable (§4.2) |
| `max_n_bins` | Número máximo de tramos | 8 |
| `min_bin_size` | Fracción mínima de filas por tramo | 5 % |
| `min_bin_n_event` | Eventos mínimos por tramo | 50 |
| `max_pvalue` (opcional) | Los tramos vecinos deben tener tasas estadísticamente distintas | No se usa |

El solver (por defecto, `solver="cp"`, programación con restricciones de OR-Tools) encuentra la **mejor solución que
cumple todas las restricciones**. Un algoritmo voraz no lo garantiza: suele fusionar tramos de dos en dos y puede
quedarse en una solución peor.

**Por qué importa la restricción de forma.** Sin ella, maximizar el IV favorece los dientes de sierra: cada subida y
bajada de la tasa "suma" información en la muestra de desarrollo, aunque sea ruido. Con la forma creciente, un pretramo
que rompe la tendencia (como el LTV 91-95 %, que es una paradoja de Simpson, decisión 45) se fusiona con un vecino.

## Paso 3: nulos y valores especiales

- Los **nulos** van a un tramo propio (`Missing`), fuera de la optimización y de la restricción de forma: su WoE se
  calcula con sus propios recuentos.
- Los **valores especiales** (`special_codes`) también tienen tramo propio.
- En la Fase 2, el DTI de las Relief Refinance **no** se trata como valor especial: esas filas se quitan antes de
  ajustar el binning del DTI y reciben WoE = 0 al transformar (decisión 40). Así no influyen en los cortes.

## Variables categóricas

Con `dtype="categorical"`, las categorías con menos de `cat_cutoff` (5 %) de las filas se agrupan, y después se
ordenan por tasa de default. A partir de ahí, el problema es el mismo que en una variable numérica.

## Qué comprueban nuestros tests

`optbinning` es una dependencia externa, así que la spec no confía en ella sin más (SPEC §11.5):
- **B01-B03:** la tasa por tramo respeta la forma fijada.
- **B04:** mínimos de filas, eventos y préstamos distintos por tramo.
- **B05-B06:** el WoE y el IV recalculados a mano coinciden con los de la librería (y fijan la convención de signo).
- **B07-B08:** el tratamiento de los dos nulos del DTI.
- **B10:** dentro de cada fold, el binning solo ve el train del fold.
