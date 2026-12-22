# Cómo elige `optbinning` los cortes

Nota breve para entender el binning de la Fase 2 ([SPEC_fase2.md](SPEC_fase2.md) §5.1, decisión 47). Resume el
método de la librería (G. Navas-Palencia, *Optimal binning: mathematical programming formulation*, 2020).
**Contrastado con la versión instalada, `optbinning` 1.1.0** (2026-12-22, en la firma de `OptimalBinning` y en su
código): los nombres y valores por defecto de esta nota son los de esa versión. Al actualizar la librería hay que
repasarlos; `binning_summary.md` publica la versión usada.

## El problema

Una scorecard con WoE convierte cada variable continua en unos pocos tramos. Elegir los cortes a ojo o por cuantiles
tiene dos problemas: los tramos pueden no tener sentido económico (dientes de sierra) y no aprovechan al máximo el
poder predictivo. El binning óptimo lo plantea como un problema de optimización:

> Entre todas las formas de agrupar la variable en tramos consecutivos, elegir la que **maximiza el poder
> predictivo** (el IV) **cumpliendo unas restricciones** (forma, tamaño mínimo, número de tramos...).

## Paso 1: pretramos

No se prueban todos los cortes posibles (con millones de valores serían demasiados). Primero se divide la variable en
un número pequeño de **pretramos** (`max_n_prebins`, 20 en la spec y por defecto), cada uno con un tamaño mínimo
(`min_prebin_size`, por defecto el 5 % de las filas; la spec no lo cambia):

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
| `min_bin_size` | Fracción mínima de filas por tramo (sobre todas las filas, nulos incluidos) | 5 % |
| `min_bin_n_event` | Eventos mínimos por tramo | 50 |
| `min_bin_n_nonevent` | No eventos mínimos por tramo | 50 (añadido al implementar: el WoE es un cociente) |
| `max_pvalue` (opcional) | Los tramos vecinos deben tener tasas estadísticamente distintas | No se usa |

El solver (por defecto, `solver="cp"`, programación con restricciones de OR-Tools) encuentra la **mejor solución que
cumple todas las restricciones**. En la 1.1.0 usa semilla 0 y un solo hilo, así que es determinista, y tiene un
límite de tiempo (`time_limit`, 100 s por defecto). Si lo alcanza, `status` vale `FEASIBLE` en lugar de `OPTIMAL`:
la solución cumple las restricciones pero quizá no es la mejor. `pd.train` publica ese estado. Un algoritmo voraz no lo garantiza: suele fusionar tramos de dos en dos y puede
quedarse en una solución peor.

**Por qué importa la restricción de forma.** Sin ella, maximizar el IV favorece los dientes de sierra: cada subida y
bajada de la tasa "suma" información en la muestra de desarrollo, aunque sea ruido. Con la forma creciente, un pretramo
que rompe la tendencia (como el LTV 91-95 %, que es una paradoja de Simpson, decisión 45) se fusiona con un vecino.

## Paso 3: nulos y valores especiales

- En la librería, los **nulos** van a un tramo propio (`Missing`), fuera de la optimización y de la restricción de forma: su WoE se
  calcula con sus propios recuentos.
- Los **valores especiales** (`special_codes`) también tienen tramo propio.
- En la Fase 2, el DTI de las Relief Refinance **no** se trata como valor especial: esas filas se quitan antes de
  ajustar el binning del DTI y reciben WoE = 0 al transformar (decisión 40). Así no influyen en los cortes.

**Convención de signo.** En la 1.1.0, el WoE de `binning_table` es `ln(% no eventos / % eventos)`, la misma de la
spec: un WoE alto es un tramo seguro. B05 lo comprueba con un caso a mano y con el ajuste directo de la librería.

**Cuidado con `transform`.** En la 1.1.0, `transform(x, metric="indices")` asigna los nulos al primer tramo, no al
`Missing`. Por eso el código del proyecto no usa `transform`: asigna los tramos con los cortes (`splits`, tramos
`[a, b)`) y calcula los recuentos, el WoE y el IV por su cuenta, y después los compara con la tabla de la librería.
Además aplica reglas que la librería no conoce: el Missing con pocos eventos se fusiona con el tramo de WoE más
parecido (decisión 63), y las binarias y las categóricas no se optimizan con la librería (decisión 55).

## Variables categóricas

Con `dtype="categorical"`, `optbinning` ordena las categorías por tasa de default y las trata como una variable
ordenada: el prebinning (con `min_prebin_size`, 5 % por defecto) y el optimizador (con `min_bin_size`) imponen un
mínimo de filas, y `cat_cutoff` junta en un grupo "others" las de menos de ese porcentaje.

**El proyecto no lo usa para las categóricas** (decisión 55, ampliada el 2026-12-22). Esas reglas de filas
fusionaban categorías raras pero informativas, como las viviendas de 2-4 unidades. Las categóricas se agrupan en el
código: un grupo por categoría, y el que no llega a 50 eventos, 50 no eventos y 10 préstamos se fusiona con el grupo
de WoE más cercano.

## Qué comprueban nuestros tests

`optbinning` es una dependencia externa, así que la spec no confía en ella sin más (SPEC §11.5):
- **B01-B03:** la tasa por tramo respeta la forma fijada.
- **B04:** mínimos de filas, eventos y préstamos distintos por tramo.
- **B05-B06:** el WoE y el IV recalculados a mano coinciden con los de la librería (y fijan la convención de signo).
- **B07-B08:** el tratamiento de los dos nulos del DTI.
- **B10:** dentro de cada fold, el binning solo ve el train del fold.
- En cada ajuste con datos reales: los recuentos y el WoE propios se comparan con los de la librería; si no
  coinciden, `BinningError`.
