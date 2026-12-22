# Del binning a la scorecard: cómo se eligen las variables y cómo se leen los puntos

Explica con calma lo que hacen `pd/selection.py` y `pd/scorecard.py`. Las reglas están en
[SPEC_fase2.md](SPEC_fase2.md) (§4.5 y §5.1) y su porqué, en
[la decisión 0002](decisions/0002-modelo-pd.md) (44, 47, 49 y 60-63). Antes conviene leer
[optbinning_cortes.md](optbinning_cortes.md). Los ejemplos numéricos son sintéticos.

## 1. El punto de partida

Tras el binning, cada variable es un número por fila: el WoE de su tramo, `ln(% no eventos / % eventos)`. Un WoE alto
es un tramo seguro. La scorecard es un logit sobre esos WoE:

```
ln(PD / (1 − PD)) = β0 + β1·WoE1 + β2·WoE2 + ...
```

**Por qué WoE y no la variable en bruto.** El logit exige que cada variable actúe en línea recta sobre los log-odds. El
WoE ya está en esa escala: si solo hubiera una variable, su coeficiente sería exactamente −1 y la PD de cada tramo, su
tasa observada. Con varias variables, el coeficiente se separa de −1 según la información que comparten.

## 2. Por qué el Gini fuera de tiempo y no los p-valores

Un p-valor responde a "¿es el efecto distinto de cero?". Con 3,5 millones de filas, casi siempre: hasta un efecto inútil
es "significativo". La pregunta que importa es otra: **¿ordena mejor los préstamos de un año que el modelo no ha visto?**

- **Gini** = `2·AUC − 1`. El AUC es la probabilidad de que un préstamo que impaga tenga más PD que uno que no. Gini 0 es
  ordenar al azar; 100 %, ordenar perfectamente.
- **Validación cruzada temporal.** Para el fold de 2009 se entrena con lo que se sabía hasta marzo de 2008 y se mide en
  2009. Mezclar años al azar dejaría al modelo "recordar" la crisis antes de que ocurriera.
- **El binning también se rehace en cada fold.** Los cortes son parte del modelo: si se calcularan con 2002-2018, el fold
  de 2009 usaría información de 2018.

## 3. El recorrido, paso a paso

1. Se empieza con `ltv_indexed`, obligatoria: es la vía por la que un escenario de precios mueve la PD.
2. Se prueba a añadir cada una de las demás, y entra la que más sube el Gini medio de los cinco folds.
3. Se repite hasta que la mejor aporta menos de 0,5 puntos, hay 15 variables o ninguna es admisible.

**Por qué el orden importa.** Lo que se mide es lo que cada variable aporta *por encima de las que ya están*. Una variable
con un IV alto puede aportar casi nada si lo que sabe ya lo dice otra. El IV mira cada variable sola; el forward, no.

**Su limitación.** Es voraz: nunca revisa una elección anterior. Si dos variables solo son útiles juntas, puede no
verlas. A cambio, cada paso se puede explicar, que es lo que pide una validación.

## 4. Las dos reglas que vetan una variable

### El signo
Todos los coeficientes deben ser negativos: si el tramo es más seguro, la PD no puede subir. Un signo contrario no suele
significar que la economía funcione al revés, sino **supresión**: la variable corrige a otra con la que está muy
relacionada. En el test S06, `twin` acompaña al LTV (correlación de 0,8) y *sola* tiene el signo correcto; junto al LTV
cambia de signo. Podría subir el Gini, pero la scorecard diría que un tramo peor suma puntos: indefendible, y frágil en
cuanto cambie la relación entre las dos.

### El VIF
El VIF de una variable es `1 / (1 − R²)`, con el R² de explicarla con todas las demás. VIF 5 significa que el 80 % de
lo que dice ya está en las otras.

**No es lo mismo que el filtro de correlación (F3).** F3 mira parejas. En el test S07, una variable es casi la suma de
otras dos: ninguna pareja supera 0,65, pero su VIF es 6. Solo se ve mirando todas a la vez.

### Dónde se comprueban
En el ajuste con el desarrollo completo, que es el modelo que se usará (decisión 60). En los folds solo se cuentan los
signos incorrectos. El CSV enseña también el Gini de las descartadas: así se sabe qué cuesta cada regla.

## 5. El modelo final: qué dicen los errores estándar

El forward usa `scikit-learn` porque es rápido, con `alpha=0.0`, es decir, sin penalización (su valor por defecto,
1.0, sí penaliza y encoge los coeficientes). El modelo final usa `statsmodels`, que además da errores estándar. Son el
mismo logit, y un test comprueba que los coeficientes coinciden.

**Por qué agrupar por préstamo.** Un préstamo aparece en muchos trimestres, y un mismo default marca hasta cuatro. Contar
esas filas como independientes es como preguntar cuatro veces a la misma persona y decir que se ha encuestado a cuatro.
En el test K02 se repite cada préstamo 4 veces: el error sin agrupar sale la mitad de lo que debe y el agrupado apenas
cambia. Los coeficientes son los mismos; lo que cambia es cuánto se confía en ellos.

**Una variable con p > 0,05 no se quita** (decisión 62): la eligió su Gini fuera de tiempo. Se señala como hallazgo.
Además, los p-valores posteriores a una selección son optimistas, porque no descuentan que las variables se eligieron con
los mismos datos.

## 6. Los puntos

Los puntos son la misma PD en otra escala, más fácil de leer:

- 600 puntos equivalen a 50 préstamos buenos por cada malo (PD ≈ 2 %).
- Cada 20 puntos más, los odds se doblan: 620 puntos son 100 a 1 (PD ≈ 1 %).

El score es la suma de los puntos de los tramos en los que cae el préstamo. Para comparar variables hay que mirar **la
distancia entre su mejor y su peor tramo**, no los puntos sueltos: una variable que va de 150 a 230 puntos pesa mucho más
que otra que va de 180 a 190.

**El Missing pequeño.** Si una variable tiene tan pocos nulos que no se puede calcular un WoE fiable, se unen al tramo que
más se les parece y la etiqueta lo dice: `[643, 653), incluye Missing` (decisión 63).

## 7. Dónde mirar los resultados

| Pregunta | Fichero en `reports/pd_model/` |
|---|---|
| ¿Qué variables entraron y cuánto aportó cada una? | `scorecard_summary.md` |
| ¿Por qué no entró otra? | `variable_selection_{segment}.csv` (columnas `decision` y `reason`) |
| ¿Aporta siempre o solo en algunos años? | `variable_selection_{segment}.csv` (`gini_AAAA`, `folds_improved`) |
| ¿Cuántos puntos da cada tramo? | `scorecard_summary.md` o `scorecard_{segment}.json` |

**Lo que estos resultados todavía no dicen:** si el modelo es bueno fuera de la muestra. Eso lo miden el test in-time y el
OOT, que ni el forward ni la scorecard han tocado (§7).
