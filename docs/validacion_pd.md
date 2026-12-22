# Cómo se valida la PD y cómo se lee el informe

Explica con calma lo que hace `pd.validate`. Las reglas están en [SPEC_fase2.md](SPEC_fase2.md) (§7) y su porqué, en
[la decisión 0002](decisions/0002-modelo-pd.md) (49-51 y 64-66). Antes conviene leer
[forward_y_scorecard.md](forward_y_scorecard.md). Los ejemplos numéricos son inventados.

## 1. Tres preguntas distintas

| Pregunta | Dimensión | Medida |
|---|---|---|
| ¿Ordena bien, con los que impagan arriba? | Discriminación | Gini, KS |
| ¿Acierta el nivel? Si dice 2 %, ¿impaga un 2 %? | Calibración | O/E, Brier, Jeffreys |
| ¿Se parece la cartera a la del entrenamiento? | Estabilidad | PSI, CSI |

Son independientes. Si se multiplican por dos todas las PD, el Gini no cambia (el orden es el mismo) y el O/E se reduce a
la mitad. Por eso no hay una nota única.

- **Gini:** `2·AUC − 1`. 0 es ordenar al azar; 100 %, ordenar perfectamente.
- **KS:** la mayor distancia entre las curvas acumuladas de los que impagan y los que no.
- **O/E:** defaults observados entre esperados (la suma de las PD). Con 120 observados y 100 esperados, 1,20: el modelo se
  queda corto un 20 %. Por debajo de 1, le sobra PD.
- **PSI:** compara el reparto por grados con el del train. Si un grado pasa del 10 % al 15 % de las filas y el resto baja
  del 90 % al 85 %, el PSI es 0,023: un cambio pequeño. El **CSI** es lo mismo con los tramos de una variable, y sirve
  para saber cuál causa el cambio.
- **Jeffreys:** probabilidad de que la tasa real de un grado sea menor o igual que su PD. Cerca de 0, la PD se queda corta.
  Solo informa: con millones de filas detecta diferencias sin importancia.

## 2. Qué enseña cada muestra

| Muestra | Préstamos | Años | Qué prueba |
|---|---|---|---|
| Train | Los del ajuste | 2002-2018 | Nada por sí solo: es la referencia |
| Validación cruzada | Los del ajuste, un año posterior | 2005-2018 | Si aguanta al pasar el tiempo, con un modelo reajustado en cada año |
| Test in-time | Otros | 2002-2018 | Si vale para préstamos que no vio, en la misma época |
| OOT normal | Otra época | 2021-2025 | Si vale en el futuro: lo más parecido a usarlo de verdad |
| OOT moratoria | Otra época | 2019-2021 | Cuánto cambió la moratoria la relación entre mora y default |

El test in-time detecta el sobreajuste; el OOT, que el mundo ha cambiado. Si el modelo aguanta en el primero y falla en el
segundo, no ha memorizado: ha cambiado la relación entre las variables y el default.

**Por qué el test se abre una sola vez.** Si se mira el resultado, se cambia el modelo y se vuelve a mirar, el test pasa a
ser otro conjunto de entrenamiento. Por eso `--mode dev` no lo lee, y `--mode full` exige que el modelo de `models/` sea el
publicado.

## 3. Por qué el modelo debe fallar por año

La PD está anclada a la media de 2002-2018. En la crisis se quedará corta y en los años buenos le sobrará, aunque el modelo
esté bien. Un ejemplo: con una PD media del 1 % todos los años y tasas del 0,5 %, 2 % y 0,5 %, el O/E total es 1,00 y los
anuales, 0,5, 2 y 0,5.

Esa diferencia es la materia prima de la Fase 3: el satélite explica el O/E de cada trimestre con la macro. Recalibrar por
año la borraría. De ahí que los rojos de calibración por año se listen como evidencia y no bloqueen. Los del test in-time sí:
allí la época es la misma que en el ajuste y el nivel tiene que cuadrar.

## 4. Por qué se remuestrean préstamos y no filas

Cada préstamo aparece en varios trimestres y sus filas se parecen mucho. Tratarlas como independientes es creer que se
sabe más de lo que se sabe: con 4 filas idénticas por préstamo, el error estándar saldría la mitad del real (`1/√4`).

El **bootstrap** imita repetir el estudio con otra cartera del mismo tamaño:

1. se extraen préstamos al azar, con reemplazo: unos salen varias veces y otros ninguna;
2. cada préstamo entra con **todas** sus filas;
3. se calcula el Gini, y se repite 1.000 veces;
4. la desviación de los 1.000 valores es el error estándar; los percentiles 2,5 y 97,5, el intervalo al 95 %.

En cada réplica se usa la misma extracción para el train y las demás muestras, así que también se obtiene el intervalo de
la caída.

**Qué no mide.** El modelo está fijo: faltan la incertidumbre de haber elegido otras variables y la de vivir otra época. El
intervalo dice cuánto podría moverse el Gini con otros préstamos, no con otra crisis.

## 5. Cómo leer el veredicto

El modelo se rechaza si falla una sola comprobación:

- **A1:** ningún rojo en el test in-time, tampoco en los grados con defaults suficientes;
- **A2:** ningún rojo de Gini ni de PSI en el OOT normal;
- **A3:** Gini de al menos el 60 % en `current`, en las dos muestras.

**Un rechazo no es un error del programa.** Se publica igual y el comando devuelve 0. El umbral se fijó antes de ver los
resultados; bajarlo después para aprobar le quitaría el sentido.

**Junto a A3 está el Gini con su intervalo.** Decide el valor puntual; el intervalo dice si la distancia es clara:

- `54 % [53, 55]`: no llega, y otra muestra de préstamos tampoco lo cambiaría;
- `59 % [57, 61]`: no llega, pero la distancia al 60 % no se distingue del ruido.

**Si A3 falla, ¿de quién es la culpa?** El LightGBM ayuda a separarlo, porque encuentra solo las interacciones y las formas
que la scorecard no puede representar. Si gana con claridad, el límite era la forma del modelo. Si se queda igual, apunta
a la información: el SFLLD no tiene ingresos actuales, empleo ni otras deudas. Cómo se lee, en la sección 6.

**Dos trampas al leer la caída de Gini.** El train mezcla 17 años, y ordenar entre años malos y buenos es más fácil que
ordenar dentro de uno solo: parte de la caída de un año suelto viene de ahí. Y el Gini de la validación cruzada es algo
optimista, porque las variables se eligieron con cinco de esos años.

## 6. Cómo leer la comparación con el retador

**La pregunta.** La scorecard no llega al Gini mínimo. ¿Es porque suma puntos y no ve combinaciones, o porque los datos no dan
más? Se entrena un modelo que no tiene la primera limitación y se mira si gana.

| Modelo | Variables | Si gana a la scorecard... |
|---|---|---|
| LGBM-A | Las mismas que la scorecard | Le falta **forma**: curvas o combinaciones |
| LGBM-B | Todas las candidatas | Le falta forma, o dejó fuera variables útiles |
| LGBM-C (`current`) | Las de B, sin la mora pasada | Con B − C se mide lo que aporta esa mora |

**La diferencia se mide por parejas.** Dos Gini de 52 % y 54 %, cada uno con ±1,4 puntos, parecen indistinguibles. Pero los dos
modelos puntúan los mismos préstamos: si una réplica saca una muestra difícil, bajan los dos. Al restar réplica a réplica, esa
suerte común se cancela y el intervalo de la diferencia es mucho más estrecho que el de cada Gini.

**El orden de la lectura importa:**

1. si el intervalo contiene el 0, no hay diferencia demostrable, aunque el valor puntual sea alto;
2. si está todo por debajo de 0, el retador es peor. Eso habla de sobreajuste, no de los datos;
3. si la diferencia supera 5 puntos, la ventaja es grande;
4. lo demás es intermedio.

Solo se lee en `current`, OOT normal, que es donde falla A3. La regla y lo que se esperaba ver se escribieron antes de entrenar.

**Qué significa "con reserva".** Los hiperparámetros se eligen de una lista cerrada. Si gana el valor más complejo de la lista, uno
mayor quizá habría ganado más: el retador pudo quedarse corto, y un empate suyo no prueba que falte información. Mira cuánto
Gini ganó ese valor al anterior. Si fue casi nada, la lista ya era suficiente.

**Tres trampas:**

- **En el train el retador siempre gana.** Puntúa las filas con las que se ajustó. Esa ventaja no prueba nada.
- **SHAP no mide lo mismo que el Gini.** Dice cuánto mueve cada variable la predicción, de media. Una que afecta mucho a pocos
  préstamos sale pequeña aunque ayude a ordenar.
- **El reparto depende del orden.** "Forma, selección, historial" suma exactamente B − S, pero cada parte es lo que se añade a la
  anterior.

## 7. O/E por antigüedad

Ninguna scorecard usa la edad del préstamo. Los impagos suelen subir en los primeros años y bajar después (seasoning). Si el
O/E cambia mucho con la edad, el satélite podría atribuir a la macro lo que solo es una cartera que envejece. Es un indicio y
no una prueba: los préstamos de 3 años de 2009 son también los de la cosecha de 2006.

## 8. Celdas ocultas

Con menos de 10 préstamos se publica `<10`, y otra celda se oculta con `*` para que la primera no se pueda despejar
restando. También se ocultan sus tasas y su O/E, incluido el del veredicto: con las filas y la PD, el O/E da los defaults. Los
cálculos usan siempre los datos completos.
