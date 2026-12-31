# Especificación de la Fase 4: pérdidas de la cartera y Monte Carlo

Este documento dice **qué** debe hacer la Fase 4 y cómo se comprueba. El **porqué** de cada decisión, lo que se descartó y el
vocabulario (PD, LGD, EAD, VaR…) están en [decisions/0004-perdidas-montecarlo.md](decisions/0004-perdidas-montecarlo.md)
(decisiones 94 a 127). El target es el de [SPEC.md](SPEC.md), la PD el de [SPEC_fase2.md](SPEC_fase2.md) y el índice del
ciclo el de [SPEC_fase3.md](SPEC_fase3.md); aquí no se redefinen, salvo el corte de información (§2.2).

Todo lo de este documento se fija **antes** de estimar ninguna pieza de la Fase 4 y de calcular ninguna pérdida. Este fichero y
la 0004 se commitean antes de cualquier cálculo.

## 1. Objetivo y alcance

**Objetivo.** Convertir la PD de la cartera viva a 2025-12 en **pérdidas en dólares** por escenario y en una **distribución de
pérdidas** (Monte Carlo), y decir cuánto se puede fiar uno de esas cifras.

```
pérdida esperada = Σ préstamos Σ trimestres  P(default en el trimestre) × EAD × LGD
```

**Dentro de la Fase 4:**
1. Corte de información a 2025-12 y piezas heredadas recalculadas con él (§2).
2. Cartera a 2025-12, con sus líneas aparte (§3).
3. Proyección a 3 años: PD, curas, prepago y saldo (§4 y §5).
4. LGD (§6).
5. Curados y stock en default (§7).
6. Correlación de activos (§8) y Monte Carlo (§9).
7. Escenarios, descomposición, rejilla de precios y sensibilidades (§10).
8. Criterios de aceptación, atribución y examen futuro (§11).

**Fuera:**

| Tema | Dónde |
|---|---|
| Informe final | Fase 5 |
| Reentrenar la scorecard o reespecificar el satélite | Prohibido (decisiones 73 y 92) |
| Concesiones nuevas (la cartera es cerrada) | Fuera |
| Provisiones IFRS 9 por *stages*, capital IRB oficial | Fuera: se usa la fórmula de Basilea solo como referencia |

**Lo que hereda.** La scorecard está **rechazada** (A2 y A3) y el satélite, **rechazado en los dos segmentos**. Todo informe de
la Fase 4 lo dice en la cabecera.

## 2. Entradas y corte de información

### 2.1 Entradas

| Entrada | Ruta | Origen |
|---|---|---|
| Rendimiento mensual tipado | `data/interim/` | Fase 1 |
| Tabla de modelización | `data/processed/modeling_table/variant={v}/` | Fase 1 |
| Tabla de variables | `data/processed/features/variant={v}/` | Fase 2 |
| Scorecards | `models/` | Fase 2 (congeladas) |
| PD por fila y celdas O/E | `data/processed/pd_scores/`, `data/processed/oe_cells/` | Fases 2 y 3 |
| HPI por zip3, estado y nacional | `data/external/hpi/`, `data/external/fred/USSTHPI.csv` | Fases 2 y 3 |
| PMMS 30 y 15 años | `data/external/fred/MORTGAGE30US`, `MORTGAGE15US` | Fase 2 |
| Escenarios e historia de la Fed | `data/external/fed/` | Fase 3 |
| Índice, efectos, overlay y veredicto publicados | `reports/satellite/` | Fase 3 (solo para comparar, §2.3) |
| Préstamos concedidos por año (opcional) | `data/external/freddie/` | Descarga manual de Clarity (§10.5) |

### 2.2 Corte de información (decisión 117)

**Regla.** Ninguna pieza (PD, matriz, prepago, recaída, LGD, enlace LGD-Z, ρ, persistencia) se **estima** con rendimiento
posterior a **2025-12**. El motivo es el examen (§11.4): se compara el escenario base con lo que pase desde 2026, así que el
motor no puede haber visto nada de 2026.

Como el target mira 12 meses hacia delante, el corte se traduce así:

| Pieza | Datos que puede usar |
|---|---|
| Índice del ciclo, edad y cosecha | Snapshots hasta 2024-12 |
| Matriz de curas, prepago y recaída | Snapshots `t` hasta 2024-12 (el estado en `t+12` llega a 2025-12) |
| LGD, etapa de liquidación | Primeros defaults hasta 2021-12 (48 meses de seguimiento) |
| LGD, severidad | Bajas hasta 2025-12 |
| ρ y persistencia | Snapshots de junio hasta 2024-06 |
| Enlace LGD-Z | Snapshots de junio hasta 2018-06 (defaults hasta 2019-06): el grupo de 2021 queda incompleto |
| Scorecard | Desarrollo 2002-03 a 2018-12 (rendimiento hasta 2019-12) |
| Overlay | OOT moratoria 2019-12 a 2021-03 (rendimiento hasta 2022-03) |
| Cartera | Estado a 2025-12 |

- El corte es del **rendimiento de los préstamos**. Las series macro (HPI, PMMS) de 2025 son las observadas.
- Los importes de pérdida son los que trae la Release 48 para las bajas hasta 2025-12: pueden incluir gastos o cobros
  informados después. Se declara.
- Cada pieza escribe en `information_cutoff.csv` su último snapshot y su **último mes de rendimiento usado**. Si alguna pieza
  heredada usa rendimiento posterior a 2025-12, se marca y se declara en el informe.
- **Lo que el corte no limpia:** varias **elecciones de diseño** se tomaron viendo datos de 2026 (scorecard campeona,
  veredictos, repliegue y P21, esta spec). El examen es limpio en la estimación, no en el diseño, y se declara.

### 2.3 El índice del ciclo cortado

La Fase 4 **no usa** las filas `used = true` de `reports/satellite/scenario_index.csv`: repite las mismas fórmulas de la
etapa 1 y del repliegue (SPEC_fase3 §3, §6.3 y P21) solo con snapshots hasta 2024-12. No cambia ninguna especificación,
criterio ni veredicto, y no modifica nada de `reports/satellite/`.

```
m  = media de z en la muestra (2002-03 a 2024-12 sin 2019-06 a 2021-03: 84 trimestres)
r  = media de z en los snapshots de 2024-03 a 2024-12
L0 = m + (r − m) · 0,5^(4/2)                                     nivel estimado en 2025T4

base:                 z(h) = m + (L0 − m) · 0,5^(h/2)
adverso y repetición: z(h) = z(2006T4+h) + (L0 − z(2006T4)) · 0,5^(h/2)        h = 0 a 10
```

- **El residuo decae también por el hueco** (decisión 122). El residuo `r − m` está fechado en 2024T4 y `h = 0` es 2025T4:
  pasan 4 trimestres con la misma vida media de 2, así que en `h = 0` queda el **25 %**. A partir de ahí sigue decayendo.
- Los escenarios siguen arrancando en el mismo punto (`L0`), como en P21.
- El repliegue no usa la macro. Lo macro que sí entra en la PD (precios, por el LTV, y el tipo, por el incentivo) usa en 2025
  los **valores observados**.
- **Sensibilidad «residuo entero»:** `L0 = r`.
- `z`, edad y cosecha salen de la misma reestimación. `main` y `strict` tienen cada uno las suyas.
- El **overlay** se recalcula con el mismo corte. Sus datos acaban en 2022-03, así que debe salir **idéntico** al publicado; un
  test lo comprueba.
- Se publica `index_cut_vs_published.csv` (índice cortado frente al de la Fase 3, por segmento, escenario y `h`) y la pérdida
  esperada con cada uno.

## 3. Cartera a 2025-12

### 3.1 Grupos (decisiones 95, 118 y 119)

Todos los préstamos **vivos** a 2025-12 (con registro y sin código de baja) van a **un solo** grupo, el primero que cumplan:

| # | Grupo | Regla | Tratamiento |
|---|---|---|---|
| 1 | **Concesiones nuevas** (`performing_new`) | `t < first_payment_date` | Motor principal, como *performing* al corriente |
| 2 | Estado desconocido | Mora desconocida en `t` | Fuera; se publica su saldo |
| 3 | **Stock en default** | En `t` cumple E1 (no eximido) o E2 | Línea aparte, `PD = 1` (§7.2) |
| 4 | **Curados** | Algún default antes de `t` y hoy no cumple E1 ni E2 | Línea aparte, tasa de recaída (§7.1) |
| 5 | **Cartera al corriente de pagos** (*performing*) | El resto: la población P1-P6 de SPEC §4.3 | Motor principal |

`portfolio_bridge.csv` publica préstamos y saldo de cada grupo, y deben sumar la cartera viva. «Performing» incluye los dos
segmentos de la PD: al corriente y en mora de 1-2 meses (o 3+ bajo ayuda, en `main`).

**Concesiones nuevas** (decisión 127). Un préstamo al que todavía no le tocaba pagar es *performing* del segmento al
corriente, traiga el código de mora que traiga:

- Lo define **solo la fecha del primer pago**, posterior a la fecha de la foto. No se usa el código `XX`, que marca ese mes
  solo desde 10/2025; así la regla vale igual en 2006-12 y en 2015-12.
- Va antes que el estado desconocido.
- En `portfolio_bridge.csv` tiene fila propia (`performing_new`), aunque se calcula con *performing*.

- Cartera **cerrada**: sin concesiones nuevas.
- Cifra principal: la muestra **sin ponderar** (50.000 préstamos por año de concesión).
- En `strict`, los grupos se forman con su definición de default.
- **«En ayuda»** es `in_forbearance` (plan `F`), como en la Fase 3. Una mora por desastre no cuenta como ayuda.

## 4. Proyección

Horizonte de **3 años**, desde 2025T4: años `y` = 1, 2, 3 (2026, 2027, 2028); trimestres `h` = 1 a 12.

### 4.1 PD (decisiones 96 y 113)

La PD y el índice se toman **al inicio de cada año** (`h` = 0, 4, 8):

```
logit PD*(h) = logit PD_scorecard(variables en h)
               + z_segmento,escenario(h) + edad(antigüedad en h) + cosecha
               [+ overlay, si el préstamo está en ayuda a 2025-12; solo año 1]
               [+ ajuste sin HPI, SPEC_fase3 §7.5]
```

- Variables que cambian con `h`: `ltv_indexed` (saldo y precio del escenario, con el desfase de un trimestre de la decisión 36)
  y, en el segmento en mora, `delinquency_months` (1 o 2). El resto se mantiene.
- La antigüedad avanza y la cosecha se mantiene.
- **Concesiones nuevas** (§3.1): su antigüedad es del año 0 hasta que cumplen 12 meses desde el primer pago; antes de él
  cuenta como año 0. `ltv_indexed` sigue la regla de la decisión 36 (sin variación publicada desde la concesión, el
  cociente de precios vale 1).
- La PD de la cartera a 2025-12 no existe todavía (no tiene target): se calcula con las mismas funciones de `pd.features` y
  las scorecards congeladas.
- **Consecuencia que se declara (decisión 113):** en el año 1, base y adverso tienen **la misma PD** (mismo índice en `h = 0` y
  mismo LTV). Se diferencian en la LGD, y desde el año 2 en todo. La sensibilidad «estrés adelantado» (§10.5) mide cuánto
  pesa.

### 4.2 Estados y curas (decisión 97)

Cada préstamo tiene al inicio de cada año una probabilidad de estar en `c` (al corriente), `1` (1 mes) o `2` (2 o más). En el
año 1 es su estado real. Después:

```
default(y)      = Σ_s m_y(s) · PD_y(s)
prepago(y)      = Σ_s m_y(s) · (1 − PD_y(s)) · π_y
m_{y+1}(s')     = Σ_s m_y(s) · (1 − PD_y(s)) · (1 − π_y) · M_y(s, s')
```

`M_y(s, s')` es la probabilidad de pasar de `s` a `s'` en 12 meses **entre quienes ni impagan ni prepagan**.

- Filas: snapshots de la tabla de modelización con `default_12m = 0` y `prepaid_12m = 0`; estado en `t` de la tabla y en
  `t+12` del rendimiento mensual. Sin filas en ayuda en `t`; sin estado conocido en `t+12`, la fila no entra.
- **Base:** todos los snapshots hasta 2024-12 salvo 2019-06 a 2021-03.
- **Adverso y repetición:** el snapshot 2006T4 + 4(y−1): 2006-12, 2007-12 y 2008-12.

## 5. Prepago y saldo

### 5.1 Prepago (decisión 98)

`π` es la tasa observada de `prepaid_12m` entre los préstamos que **no** impagan en la ventana, por celda:

| Eje | Tramos (fijados a priori) |
|---|---|
| Incentivo = tipo actual − PMMS (15 años si el plazo original es ≤ 180 meses; 30 si no) | ≤ 0, (0, 1], (1, 2], > 2 puntos |
| Antigüedad en años | 0, 1-2, 3-5, 6+ |

- Misma muestra y mismos periodos que la matriz (base y adverso).
- Una celda con **menos de 1.000 filas** toma la tasa de su tramo de incentivo.
- En la proyección, el incentivo usa el tipo del escenario al inicio del año. A 15 años: tipo a 30 del escenario menos el
  diferencial 30-15 observado en 2025T4.
- Tipo de la repetición: `m(2025T4) + m(2006T4+h) − m(2006T4)` (regla aditiva de SPEC_fase3 §12, P6).

### 5.2 Reparto por trimestres

Con `E = 1 − (1 − PD)(1 − π)` la salida total del año y `S0` la masa viva al empezarlo:

```
S_q       = S0 · (1 − E)^(q/4)                         q = 1 a 4
default_q = (S_{q−1} − S_q) · PD / E
prepago_q = (S_{q−1} − S_q) · (1 − PD) · π / E
```

Así los 4 trimestres suman exactamente la PD anual y el prepago anual. Si `E = 0`, no sale nadie.

### 5.3 Saldo al default, EAD (decisión 99)

Cuadro de amortización francés desde el saldo, el tipo y los meses restantes a 2025-12:

```
B(k) = B0 · ((1+i)^n − (1+i)^k) / ((1+i)^n − 1)      i = tipo/1200, n = meses restantes, k = meses transcurridos
```

- `EAD` del trimestre `q` = saldo programado al **inicio** del trimestre. Con `i = 0`, amortización lineal.
- Al vencimiento el saldo es 0 (el préstamo sale).
- Sin pagos anticipados parciales. Los intereses atrasados **no** se suman: ya están en la LGD.
- **Concesiones nuevas:** el saldo no se amortiza antes del primer pago. `k` cuenta los pagos vencidos desde él y `n` es
  el plazo original.

## 6. LGD (decisiones 100 a 104)

```
LGD = P(liquidación | default) × severidad
```

### 6.1 Población y desenlace

- **Default:** el **primer** mes de cada préstamo con E1, E2 o E3 (SPEC §4.1).
- **Liquidado:** baja con ZBC 02, 03, 09 o 15 en los **48 meses** siguientes (incluido el propio mes).
- **No liquidado:** se cura, prepaga (01), ZBC 16, o sigue abierto a los 48 meses.
- **Excluido:** ZBC 96 o desaparición sin código antes de una liquidación.
- **Etapa 1 (liquidación):** defaults hasta 2021-12.
- **Etapa 2 (severidad):** todas las liquidaciones de préstamos con default, con baja hasta 2025-12 y `actual_loss` no nulo.

### 6.2 Medida (decisión 101)

`severidad = actual_loss / zero_balance_removal_upb`, recortada a [0, 150 %] y modelada dividida por 1,5. Se publica qué
parte se recorta por arriba y por abajo.

### 6.3 Modelos (decisión 103)

| Etapa | Modelo | Variables |
|---|---|---|
| Liquidación | Logística | LTV al default, `mi_pct` (0 sin seguro), ocupación, ln(saldo al default) |
| Severidad | Logit fraccional (cuasiverosimilitud) | Las mismas |

- **LTV al default:** como `ltv_indexed` (SPEC_fase2 §2.2), con el saldo y el precio del mes del default (un trimestre de
  desfase). Si el saldo es nulo o 0, el de la baja.
- **Sin variables de calendario** (ni las que lo encubren).
- **Sin HPI** (Puerto Rico, Guam): fuera de la estimación. Al proyectar, su LTV usa la tasación de origen y se les suma, en
  cada etapa, el cambio medio del predictor por precios de los préstamos con HPI (la regla de la decisión 86).
- Sin `orig_ltv`: el LTV medio de su segmento.

### 6.4 Recargo de crisis (*downturn*, decisión 104)

Para cada año natural de default `y` y cada etapa, el residuo `δ_y` es el desplazamiento en logit que iguala lo previsto a lo
observado (como el overlay de SPEC_fase3 §7.4).

| Escenario | `δ` que se suma, por año de proyección |
|---|---|
| Base | Media de `δ_2015` a `δ_2019` en los tres años |
| Adverso y repetición | `δ_2007`, `δ_2008`, `δ_2009` |
| Monte Carlo incondicional | Media de `δ_y` de todos los años completos (2002-2021), cada año con el mismo peso |

- **Sensibilidad «solo precios»:** el adverso con el `δ` del base.
- **Control de doble conteo:** se publica `δ_y` junto a la caída de precios de ese año y su correlación. Informa, no decide.

## 7. Curados y stock en default

### 7.1 Curados (decisión 119)

**Tasa de recaída:** proporción de préstamos curados en `t` que vuelven a cumplir E1, E2 o E3 en `t+1…t+12`.

- **Curado en `t`:** vivo, con primer pago, estado conocido, algún default en un mes anterior y sin cumplir E1 ni E2 en `t`.
- **Desenlace:** las reglas R1-R4 de SPEC §4.4 (salida ambigua y exceso de meses desconocidos excluyen la fila; un prepago sin
  recaída es 0).
- **Celdas:** estado en `t` (al corriente o en mora) × tiempo desde la cura (`≤ 12` o `> 12` meses). Con `m*` el último mes
  `≤ t` que cumplió E1 o E2, el tiempo es `t − m*`; 12 cuenta como `≤ 12`.
- **Muestra y periodos:** como la matriz (sin filas en ayuda en `t`; base sin COVID; adverso, 2006T4 + 4(y−1)).
- **Celda mínima:** con menos de 1.000 filas, la tasa de su **estado** (juntando los dos tiempos).
- **Años 2 y 3:** quien sobrevive 12 meses lleva `> 12` meses curado. Su estado (al corriente o en mora) sale de las mismas
  filas: la proporción en cada estado en `t+12` entre quienes ni recaen ni prepagan.
- **Prepago, saldo y LGD:** los mismos de la cartera (§5 y §6). Sin overlay.
- **Curados en ayuda** (decisión 126): un curado de la cartera que está en ayuda a 2025-12 recibe la tasa de su celda
  (estado actual × tiempo desde la cura), sin overlay ni otro ajuste. La tabla se estima sin filas en ayuda, y
  `portfolio_bridge.csv` publica cuántos son y su saldo.
- **Cotas de los curados en ayuda:** se les da la tasa de la celda «al corriente» y la de «en mora», con su mismo tiempo
  desde la cura, y se publica la pérdida esperada de la línea de curados con cada una. Cambia el estado con el que arrancan;
  desde ahí la proyección sigue igual. Los demás curados no cambian.

La línea de curados publica su saldo, su pérdida por escenario y, en el Monte Carlo, su propio VaR y ES.

### 7.2 Stock en default (decisión 118)

```
pérdida = EAD (saldo a 2025-12) × LGD del modelo
```

Se trata como un default del primer trimestre: `PD = 1`, LTV a 2025-12 y el `δ` del año 1 de cada escenario (el de largo plazo
junto a la distribución incondicional). Publica su peso en saldo y su pérdida en **línea aparte**. Como usa el LTV de hoy, **no
depende de la senda de precios**. La probabilidad de liquidación del modelo es la de un default recién producido, no la de uno
que lleva años abierto. Las dos cosas se declaran.

**En el Monte Carlo** (decisión 125) su `PD` es 1 en todas las simulaciones y su LGD lleva el enlace de §8.5, con el `Z` del
año 1 de esa simulación:

```
pérdida_stock(z) = Σ EAD · mín( LGD · m(z), 150 % )
```

- `m(z)` tiene media 1: la pérdida **media** del stock no cambia (salvo lo que recorte el tope); sube en años malos y baja en
  buenos.
- En las condicionadas se centra en la LGD del escenario, con su `δ` (como la decisión 121).
- La EL determinista de los escenarios no lleva `m(z)`.

## 8. Correlación de activos (decisiones 106 a 109)

### 8.1 Modelo

Vasicek de un factor, con `Z` común a los dos segmentos y una `ρ` por segmento. Para una celda `g` de un año `y`:

```
p_g(z) = N( (N⁻¹(PD_g) + √ρ_s · z) / √(1 − ρ_s) )      z ~ N(0, 1); z alto = año malo
L(ρ, μ) = Π_y ∫ Π_s Π_g Binomial(d_gy ; n_gy, p_g(z)) · φ(z) dz
```

- `N` es la distribución normal acumulada y `φ` su densidad.
- Celdas: `oe_cells` (sin filas en ayuda), agregadas por segmento, edad, cosecha y tramo de PD.
- `PD_g = sigmoide(logit(expected/rows) + edad + cosecha + μ_s)`: lo que ya explica el modelo, con un nivel libre `μ_s`.
- **Datos:** un snapshot por año sin solapar: junio de 2002 a 2024, sin 2019 ni 2020 (21 años).
- **Integración:** cuadratura de Gauss-Hermite **adaptativa** (centrada en el pico del integrando), con 40 nodos.

### 8.2 Las tres ρ que se publican

| Versión | `PD_g` | Uso |
|---|---|---|
| Sobre el índice | Scorecard + edad + cosecha | **La que se usa** |
| Sin cosecha | Scorecard + edad (efectos `no_cohort`, cortados) | Comparación |
| Cruda | Una sola PD por segmento | Comparación con el 15 % de Basilea |

### 8.3 Control, sesgo e intervalo

- **Momentos:** `ρ` que reproduce la varianza de las tasas anuales, como comprobación.
- **Bootstrap paramétrico:** 500 series simuladas con los parámetros estimados (semilla 42), reestimadas. Se publican el sesgo
  (`media(ρ*) − ρ̂`), la `ρ` corregida y el intervalo del 2,5 al 97,5 %.
- **La central es la de máxima verosimilitud, sin corregir.** La corregida se publica al lado y aparece en la curva.

### 8.4 Persistencia

Con `F_y = E[Z_y | datos]` del modelo principal:

```
F_y = φ · F_{y−1} + error            solo entre años consecutivos (19 parejas)
```

Intervalo por bootstrap paramétrico (2.000 réplicas, semilla 42). Si `φ̂ < 0`, se usa 0 y se declara.

### 8.5 Enlace LGD-Z (decisiones 110 y 121)

Para los defaults de julio del año `y` a junio del siguiente (**solo grupos completos**: snapshots de junio de 2002 a 2018):

```
r_y = pérdida observada / pérdida prevista por el modelo con los precios del inicio del año (sin δ)
ln r_y = a + b · F_y
m(z) = exp(b·z − b²/2)          de media 1 con z ~ N(0,1)
LGD(z) = mín( LGD_escenario · m(z), 150 % )
```

- El enlace **no mueve la media**: solo sube la LGD en años malos y la baja en buenos. Se publica qué parte toca el tope.
- **En las distribuciones condicionadas** se centra en la LGD del escenario, con su `δ`. El posible doble conteo (el `δ` de
  crisis más la subida por `Z`) **forma parte de la cota alta** y se declara.

## 9. Monte Carlo (decisiones 105, 106, 111 y 120)

### 9.1 Las dos distribuciones

| Distribución | PD central | LGD central | Matriz, prepago, precios y tipo | Qué es |
|---|---|---|---|---|
| **Incondicional** | TTC: media sobre los 21 años de las **probabilidades** con el índice de cada año | `δ` de largo plazo | Históricos (base); precios y tipo fijos en 2025-12 | **Capital** |
| Condicionada a base | PD del base, año a año | La del base | Los del base | Cota alta |
| Condicionada a adverso | PD del adverso, año a año | La del adverso | Los del adverso | Cota alta |

- La TTC se calcula como `media_y(sigmoide(...))`, no como la PD del índice medio.
- Curados: su tasa de recaída histórica (o la del escenario, en las condicionadas) actúa como PD media y se condiciona al mismo
  `Z` con la `ρ` de su segmento (al corriente o en mora).
- En los préstamos en ayuda a 2025-12, el overlay en el año 1, como en los escenarios.
- El stock en default, con `PD = 1` y su LGD movida por `Z` (§7.2).

### 9.2 Simulación

- Se sortea `Z` (**100.000** simulaciones, semilla 42) y, para cada una, la pérdida se calcula **préstamo a préstamo** como
  pérdida esperada condicionada: `PD(z)`, reparto trimestral (§5.2), EAD y `LGD(z)`.
- **1 año:** un `Z`. **3 años:** `Z_t = φ·Z_{t−1} + √(1−φ²)·ε_t`, con `Z_1 ~ N(0,1)`. Cotas: `φ = 0` (años independientes) y
  `φ = 1` (factor único).
- Se puede interpolar en una rejilla de `Z` de −6 a 6 (fuera, se recorta). La interpolación debe coincidir con el cálculo
  directo dentro del **0,1 %** (test).
- La pérdida a 3 años es la suma de los tres años, sin descontar.

### 9.3 Medidas

| Medida | Definición |
|---|---|
| EL | Media de la pérdida |
| VaR | Cuantil al 99,9 % (se informa también el 99 %) |
| ES | Media de las pérdidas iguales o mayores que el VaR |
| Capital | VaR − EL |

En dólares y en % de la EAD a 2025-12, a 1 y 3 años, con las líneas y el total de §12.3. La suma de las tres líneas se hace
**en cada simulación**. Además, el **percentil** de la distribución incondicional en el que cae la pérdida de cada escenario, por
línea y para el total.

### 9.4 Comparación con Basilea (decisión 109)

- **Capital económico:** con la `ρ` estimada.
- **Referencia de Basilea:** fórmula de CRE31.14 préstamo a préstamo con `R = 0,15`, PD TTC y LGD *downturn* fija (precios en el
  mínimo del adverso y `δ` medio de 2007-2009), a 1 año, sin ajuste por vencimiento. Se aplica también a los curados, con su
  tasa de recaída TTC como PD. El stock entra con la LGD *downturn* fija; con `PD = 1` la fórmula le da capital cero.
- **Curva** del VaR frente a `ρ` de 0,01 a 0,30, con la estimada, su intervalo, la corregida y 0,15 marcadas.

### 9.5 Comprobación de granularidad (decisión 120)

Con **los mismos 10.000 valores de `Z`** (los primeros de la secuencia), a 1 año:

- versión A: pérdida esperada condicionada;
- versión B: se sortea el impago de cada préstamo (`u_i < PD_i(z)`, semilla propia) y pierde su EAD × LGD.

Se publican VaR y ES al **99 %** y al **99,9 %** de las dos y su diferencia. Informa, no es criterio.

## 10. Escenarios y sensibilidades

### 10.1 Escenarios

| Escenario | Ciclo | Precios | Tipo hipotecario |
|---|---|---|---|
| Base (Fed 2026) | Índice base, matriz, prepago y recaída históricos, `δ` base | Fed base | Fed base |
| Severamente adverso (Fed 2026) | Índice adverso, matriz, prepago y recaída de 2006T4+, `δ` 2007-2009 | Fed adverso (−30 %) | Fed adverso |
| Repetición 2007-2011 | El mismo ciclo del adverso | Repetición (−14 %) | Aditivo (§5.1) |

El paro de los escenarios **no interviene**: el índice sale de lo observado (repliegue, decisión 92).

Traducción de precios: SPEC_fase3 §7.1.

### 10.2 Descomposición base → adverso (decisión 94)

«Ciclo» es índice, matriz, prepago, recaída, tipo y `δ`. «Precios» es el índice de precios en la PD y la LGD. Con
`EL(ciclo, precios)`:

```
efecto ciclo    = EL(A, B) − EL(B, B)
efecto precios  = EL(B, A) − EL(B, B)
interacción     = EL(A, A) − EL(B, B) − efecto ciclo − efecto precios
```

Por año y total. La repetición se presenta como «mismo ciclo, caída de precios a la mitad»; cambia además el tipo
hipotecario, que solo mueve el prepago.

### 10.3 Rejilla de caídas de precios

Caídas máximas de 0, 10, 20, 30, 40 y 50 % sobre el ciclo adverso, **solo pérdida esperada**. La senda de cada punto es la del
adverso reescalada:

```
H_x(q) = H(2025T4) · [1 − x · (H(2025T4) − H_adv(q)) / (H(2025T4) − mín H_adv)]
```

- Los puntos de **40 y 50 %** se marcan como **extrapolación**.
- El informe explica que la PD **se satura** en el último tramo de `ltv_indexed` de la scorecard (≥ 93,1 al corriente, ≥ 99,7 en
  mora): a partir de ahí, más caída solo sube la LGD.

### 10.4 `strict` (decisión 116)

Solo **pérdida esperada** (base y adverso), reestimando las mismas piezas sin elegir nada nuevo (el overlay es el de `main`).
Se publica la descomposición `main` frente a `strict`: PD, probabilidad de liquidación, LGD y EL neta, en la cartera
*performing* y en el total con curados y stock. **Lectura esperada, no criterio:** la EL de `strict` debería parecerse a la de
`main`, porque la pérdida observada no depende de la definición de default (más defaults, pero más curas sin pérdida).

### 10.5 Sensibilidades

Todas sobre la pérdida esperada salvo que se diga otra cosa. **Ninguna sustituye al principal.**

| Sensibilidad | Qué cambia |
|---|---|
| Ponderada por cosecha | Cada préstamo pesa `concedidos_v / 50.000` (EL y Monte Carlo). Si no se consigue la tabla, se declara no hecha |
| Estrés adelantado | El estado sigue anual; el trimestre `k` usa índice y LTV de `h = k−1` (el 12 repite `h = 10`) |
| LGD descontada | `EAD − (EAD − (actual_loss − intereses atrasados)) / (1 + tipo)^(meses/12)`, con tipo = letra a 3 meses en el default + 5 puntos |
| Coste de modificación | Los curados de la LGD cargan su coste acumulado de modificación hasta el mes 48 (o 2025-12) |
| Ventana de 36 y 72 meses | Etapa de liquidación (defaults hasta 2022-12 y 2019-12) |
| *Downturn* solo precios | §6.4 |
| Sin cosecha | Índice, edad y PD sin efecto de cosecha |
| Índice publicado en la Fase 3 | §2.3 |
| Residuo entero | `L0 = r`, sin decaer por el hueco (§2.3) |
| Curados en ayuda | Tasa de la celda «al corriente» y de «en mora» (§7.1) |
| Adverso con ayudas | Overlay a la proporción de la moratoria: año 1 entero, año 2 a la mitad (equivale a `h` = 1 a 6) |
| LGD constante y Frye-Jacobs | Solo Monte Carlo (§10.6) |
| `ρ`, `φ` | Curva de VaR y cotas (§9) |

### 10.6 Frye-Jacobs

Sensibilidad del enlace LGD-Z, préstamo a préstamo:

```
LGD(z) = N(N⁻¹(PD(z)) − k) / PD(z),     k = (N⁻¹(PD) − N⁻¹(PD·LGD)) / √(1 − ρ)
```

Sin parámetros que estimar; `PD` y `LGD` son las centrales de la distribución. La `LGD` se limita aquí al 100 %, porque la
fórmula trabaja con tasas. Al stock no se le aplica (con `PD = 1` no está definida): conserva su LGD, como en la sensibilidad de
LGD constante.

## 11. Aceptación

### 11.1 Criterios (decisión 112)

Fijados antes de calcular. Los márgenes son juicio experto.

| # | Se cumple si |
|---|---|
| A1 | **Reconciliación dentro de muestra** (§11.2): en 2006-12 **y** 2015-12, default y prepago acumulados a 36 meses dentro de **±15 %** de lo observado y pérdida dentro de **±25 %** |
| A2 | Signos de la LGD: LTV positivo en las dos etapas; `mi_pct` negativo en la severidad |
| A3 | EL del adverso ≥ EL del base en **cada** año (cartera *performing*) |
| A4 | La EL de la rejilla no baja al aumentar la caída |
| A5 | El Monte Carlo reproduce la fórmula de Basilea en una cartera homogénea (**±2 %**) y el VaR 99,9 % cambia **≤ 2 %** con otra semilla (43) |

El error es relativo: `previsto / observado − 1`.

### 11.2 Reconciliación dentro de muestra

El motor completo sobre la cartera *performing* de 2006-12 (con la configuración del adverso) y de 2015-12 (con la del base),
ambas con su **índice, precios y tipos observados**.

- Se llama así, y no *backtest*, porque las piezas se estimaron con esos años.
- La cartera se forma con las reglas de §3.1, así que incluye las concesiones nuevas de esa fecha (decisión 127). Su
  desenlace observado se cuenta con las mismas reglas E1-E3.
- Observado: default (primer evento) y prepago antes de default en los 36 meses; un préstamo con salida ambigua se quita de
  numerador y denominador.
- Pérdida observada: `actual_loss` de los defaults de esos 36 meses liquidados en sus 48 meses.
- **`actual_loss` vacío** (decisión 123): se imputa `severidad media × saldo de baja`, donde la media es
  `Σ actual_loss / Σ saldo de baja` de las bajas informadas del mismo año. Se publica cuántas son, **qué parte de la pérdida
  observada sale de la imputación** y dos cotas: imputando **0** y **el doble de la media**, cada una con su error relativo.
  A1 se juzga con la media.
- Curados y stock se comparan también, y el total, solo como información.

### 11.3 Si falla (decisión 115)

- **A1-A4:** los resultados se publican **marcados como rechazados**, sin recalibrar ni reespecificar, y el programa devuelve 0.
- **A5:** es un error de código. Se corrige.
- **Atribución**, en A1, sustituyendo piezas modeladas por observadas, en este orden y publicando el error de pérdida tras cada
  paso:

| Paso | Se sustituye |
|---|---|
| 0 | Nada: el motor |
| 1 | Default: las PD se reescalan para reproducir los defaults observados por año y segmento |
| 2 | Además, curas y prepago observados de la cartera |
| 3 | Además, LGD observada de sus defaults (liquidación y severidad) |

Lo que quede tras el paso 3 es estructura (saldo y calendario).

### 11.4 Examen futuro (prerregistrado, decisiones 112 y 114)

- **Qué:** cartera *performing* a 2025-12, escenario **base** del motor frente a lo observado.
- **Congelar antes de abrir:** el motor se commitea antes de cargar rendimiento posterior a 2026-06. Los dos primeros
  trimestres de 2026 ya están en los datos y se declara.
- **A los 3 años** (rendimiento hasta 2028-12): default y prepago, ±15 %. Se publica sin veredicto la pérdida parcial frente a la
  prevista para esa fecha, con la distribución histórica de meses hasta la liquidación (supuesto **solo** para esa tabla) y qué
  parte de los defaults ya está resuelta.
- **Pérdida (±25 %):** cuando todos los defaults lleven 48 meses, con la misma imputación y las mismas cotas que §11.2.
- **Lectura intermedia**, sin veredicto: la pérdida de los defaults de 2026 cuando esté completa.
- Al lado, un **diagnóstico** con precios y tipos realizados, que no decide.
- Curados y stock: informativos.

## 12. Salidas

### 12.1 Comandos

| Comando (`uv run python -m mortgage_stress_test.loss.<...>`) | Qué hace |
|---|---|
| `inputs` | Índice, edad, cosecha y overlay cortados; cuadre de la cartera |
| `transitions --variant {main,strict}` | Matriz, prepago y recaída |
| `lgd --variant {main,strict}` | Modelos de LGD y residuos |
| `correlation` | ρ, persistencia y enlace LGD-Z |
| `scenarios` | EL por escenario, descomposición, rejilla y sensibilidades |
| `montecarlo` | Distribuciones, VaR, ES, Basilea, curva y granularidad |
| `reconcile` | Reconciliación, criterios, atribución e informe |

Todos aceptan `--config` (por defecto `configs/phase4.yaml`). Código en `src/mortgage_stress_test/loss/`. Códigos: 0 publica
(también si hay rechazo), 1 los datos no cumplen la spec, 2 falta una entrada. Con 1 y 2 no escribe nada. El comando del examen
se escribe cuando haya datos.

### 12.2 Ficheros (`reports/portfolio_loss/`)

| Fichero | Contenido |
|---|---|
| `information_cutoff.csv` | Pieza, último snapshot, último mes de rendimiento, si respeta el corte |
| `index_by_quarter_{v}.csv`, `age_cohort_effects_{v}.csv`, `overlay.csv` | Piezas cortadas |
| `index_cut_vs_published.csv` | Índice y EL con cada índice |
| `portfolio_bridge.csv` | Préstamos y saldo por grupo (§3.1) |
| `transition_matrix.csv`, `prepayment_rates.csv`, `relapse_rates.csv` | Tasas por celda, con sus filas |
| `lgd_coefficients.csv`, `lgd_residuals.csv`, `lgd_liquidation_time.csv` | Modelos, `δ_y` con la caída de precios y meses hasta liquidar |
| `correlation.csv` | ρ (tres versiones), momentos, sesgo, intervalo, `φ` y enlace |
| `expected_loss.csv` | EL por escenario, año, grupo y variante |
| `decomposition.csv`, `price_grid.csv`, `sensitivities.csv` | §10 |
| `loss_distribution.csv`, `var_rho_curve.csv`, `granularity.csv` | §9 |
| `reconciliation.csv`, `criteria.csv`, `attribution.csv`, `verdict.csv` | §11 |
| `loss_report.md` y figuras | Informe: veredicto, limitaciones y lectura |

### 12.3 La pérdida total, siempre (decisión 124)

Toda cifra de pérdida del informe y de sus tablas (EL, VaR, ES, capital, escenarios, descomposición, rejilla, sensibilidades,
`strict`, Basilea y reconciliación) se da con **tres líneas y su total**:

| Línea | De dónde sale |
|---|---|
| Cartera *performing* | Motor y Monte Carlo |
| Curados | Tasa de recaída; también en el Monte Carlo |
| Stock en default | `EAD × LGD`; en el Monte Carlo la LGD se mueve con `Z` |
| **Total** | La suma |

- En la EL el total es la suma de las tres.
- En el VaR y el ES, el total es el cuantil (o la cola) de la suma de las tres líneas **de cada simulación**.
- El capital total es `VaR total − EL total`.
- El stock cuenta en el año 1 y en el acumulado.
- Los criterios de §11.1 se siguen juzgando sobre la cartera *performing*.

### 12.4 Protección de los datos

- Las reglas de SPEC_fase2 §8.5: recuentos por `data/disclosure.py`, sin `loan_id` y sin figuras de préstamos.
- Nada por préstamo se publica: las pérdidas por préstamo se quedan en `data/processed/loss/`.
- Dos ejecuciones con la misma configuración y entradas producen ficheros idénticos.

## 13. Limitaciones conocidas

- **Dos modelos rechazados** por debajo: la scorecard (A2, A3) y el satélite (repliegue). El paro de los escenarios no
  interviene.
- **Una sola crisis:** el índice adverso, la matriz, el prepago, la recaída, el `δ`, `ρ`, `φ` y el enlace salen sobre todo de
  2007-2011.
- **21 años para `ρ` y `φ`:** intervalos anchos; 17 para el enlace.
- **Año 1 igual en PD** en base y adverso (decisión 113).
- **Prepago y curas** sin distinguir por LTV ni puntuación; en la proyección el prepago no depende del LTV.
- **`actual_loss` nulo** en una parte de las liquidaciones (20-30 % en 2001-04, 5-14 % en 2008-14, menos del 2 % desde 2015) y sin
  coste de modificaciones ni descuento.
- **48 meses** dejan como no liquidadas las ejecuciones muy largas.
- **Saldo sin pagos parciales** (EAD algo alta) y sin tratar la parte sin interés de los préstamos modificados.
- **Cosecha frente a periodo:** el supuesto pesa mucho (0003); por eso la sensibilidad sin cosecha.
- **Stock:** el enlace LGD-Z se estima con defaults recién producidos y se le aplica con el `Z` del año 1, aunque se liquide a
  lo largo de varios años.
- **Concesiones nuevas:** la scorecard no se estimó con préstamos sin primer pago, y su PD a 12 meses les queda algo alta:
  tienen menos de 12 meses en los que podrían llegar a impagar.
- **Basilea** se usa como referencia, no como cálculo regulatorio.
- **El examen** es limpio en estimación, no en diseño (§2.2).

## 14. Parámetros en `configs/phase4.yaml`

El código no contiene estos valores: los lee y los valida al arrancar.

```yaml
inputs:
  phase3_config: configs/phase3.yaml

cutoff: "2025-12"                        # último mes de rendimiento que puede usar una estimación
portfolio_snapshot: "2025-12"

index:
  anchor_observed: {from: "2024-03", to: "2024-12"}   # el hueco hasta portfolio_snapshot y la vida media (phase3) se derivan

projection:
  years: 3
  excluded_snapshots: {from: "2019-06", to: "2021-03"}
  adverse_from: "2006-12"

prepayment:
  incentive_edges: [0.0, 1.0, 2.0]
  age_year_lower: [0, 1, 3, 6]
  min_cell_rows: 1000

relapse:
  recent_months: 12
  min_cell_rows: 1000

lgd:
  window_months: 48
  window_sensitivities: [36, 72]
  severity_cap: 1.5
  discount_spread: 0.05
  downturn_years: {baseline: [2015, 2019], severely_adverse: [2007, 2008, 2009]}
  long_run_years: [2002, 2021]

correlation:
  annual_month: 6
  years: [2002, 2024]
  excluded_years: [2019, 2020]
  quadrature_nodes: 40
  bootstrap_replicates: 500
  persistence_replicates: 2000
  seed: 42
  basel_rho: 0.15
  rho_curve: {from: 0.01, to: 0.30, step: 0.01}

montecarlo:
  simulations: 100000
  z_range: [-6.0, 6.0]
  quantiles: [0.99, 0.999]
  seed: 42
  check_seed: 43
  granularity_simulations: 10000

price_grid:
  drops: [0.0, 0.1, 0.2, 0.3, 0.4, 0.5]
  extrapolated_from: 0.4

acceptance:
  reconciliation_snapshots: ["2006-12", "2015-12"]
  horizon_months: 36
  default_tolerance: 0.15
  prepayment_tolerance: 0.15
  loss_tolerance: 0.25
  analytic_tolerance: 0.02
  seed_tolerance: 0.02
```

## 15. Criterios de aceptación y tests

Solo con datos sintéticos (`tests/fixtures/`). Los tests de más de 1 s se marcan `@pytest.mark.slow`.

### 15.1 Configuración y corte (`test_loss_config.py`, `test_loss_cutoff.py`)

| ID | Caso | Esperado |
|---|---|---|
| LC01 | `configs/phase4.yaml` | Carga |
| LC02 | Clave desconocida | Error que la nombra |
| LC03 | `adverse_from` + 2 años o `years` posteriores al corte | Error |
| LW01 | Cambiar **todo** el rendimiento posterior a 2025-12 por valores absurdos | Todas las piezas estimadas, idénticas |
| LW02 | `information_cutoff.csv` | Ninguna pieza supera 2025-12 |
| LW03 | Ventana de la scorecard: `development.to` de `phase2.yaml` + 12 meses | ≤ corte; con un desarrollo hasta 2025-06, se marca y se declara |
| LW04 | Ventana del overlay: fin de `oot_moratorium` + 12 meses | ≤ corte, y el overlay cortado igual al de la Fase 3 |
| LW05 | Default en 2022-01 | Fuera de la etapa de liquidación |
| LW06 | Índice cortado con datos generados | Se recuperan `z`, `m` y `r`; el ancla usa 2024-03 a 2024-12 |
| LW07 | Decaimiento del hueco | En `h = 0` queda el 25 % de `r − m`, en base y adverso iguales; con «residuo entero», el 100 % |

### 15.2 Cartera, curados y stock (`test_loss_portfolio.py`)

Es lógica de default: estos casos se escriben **antes** que el código.

| ID | Caso | Esperado |
|---|---|---|
| LP01 | Un préstamo de cada grupo | Cada uno en su grupo; las sumas cuadran |
| LP02 | Mora 3 sin ayuda a 2025-12 | Stock en default |
| LP03 | Mora 4 bajo plan `F` sin default previo | *Performing*, segmento en mora (en `strict`, stock) |
| LP04 | Mora 3 en 2012-06 y al corriente desde 2012-09 | Curado, al corriente, `> 12` |
| LP05 | Curado que hoy tiene mora 2 | Curado, en mora |
| LP06 | Tiempo desde la cura de 12 y de 13 meses | `≤ 12` y `> 12` |
| LP07 | Curado que vuelve a mora 3 en `t+5` | Recaída |
| LP08 | Curado con ZBC 01 en la ventana | No recae; cuenta como prepago |
| LP09 | Curado con ZBC 96 en la ventana | Fila excluida |
| LP10 | Curado en ayuda en `t` | No entra en la tabla de recaída |
| LP11 | Celda de recaída con 999 filas | Toma la tasa de su estado |
| LP12 | Stock: saldo 100.000 y LGD 0,3 | Pérdida 30.000, en línea aparte |
| LP13 | Curado hoy en plan `F`, con mora 2 | La tasa de su celda, como un curado sin ayuda; cotas con «al corriente» y «en mora», con su mismo tiempo |
| LP14 | Curado que llega a 90+ días con plan `F` dentro de la ventana | En `main` no es recaída (E1 eximido); en `strict`, sí |
| LP15 | Sin primer pago a 2025-12, con `XX` | *Performing* al corriente; en la fila `performing_new` |
| LP16 | Sin primer pago a 2006-12, sin código `XX` | *Performing* al corriente; en la fila `performing_new` |

### 15.3 Proyección (`test_loss_projection.py`)

| ID | Caso | Esperado |
|---|---|---|
| LJ01 | Reparto trimestral | Suman la PD y el prepago anuales |
| LJ02 | Cuadro francés a mano, con tipo 0 y con vencimiento dentro del horizonte | Valores exactos; saldo 0 al vencer |
| LJ03 | Matriz a mano de 3 estados | Masas del año 2 exactas |
| LJ04 | Matriz y prepago | Solo entre no impagados (y la matriz, no prepagados) |
| LJ05 | Celda de prepago con 999 filas | Tasa del tramo de incentivo |
| LJ06 | Bordes de incentivo y antigüedad | Tramo correcto |
| LJ07 | Año 1 | PD idéntica en base y adverso |
| LJ08 | Overlay y «adverso con ayudas» | Año 1; y año 1 entero más año 2 a la mitad |
| LJ09 | Préstamo sin HPI | Ajuste de SPEC_fase3 §7.5 |
| LJ10 | Concesión nueva | Antigüedad del año 0 y saldo sin amortizar hasta el primer pago |

### 15.4 LGD (`test_loss_lgd.py`)

| ID | Caso | Esperado |
|---|---|---|
| LG01 | Liquidación en el mes 48 y en el 49 | Liquidado y no liquidado |
| LG02 | Severidad −10 % y 180 % | 0 y 150 %, contadas |
| LG03 | ZBC 96 antes de liquidar | Excluido |
| LG04 | Dos episodios de default | Solo cuenta el primero |
| LG05 | Datos generados con coeficientes conocidos | Se recuperan |
| LG06 | `δ_y` | Reproduce lo observado del año |
| LG07 | LTV al default: cambiar precios del trimestre del default y posteriores | No cambia |
| LG08 | LGD descontada con 0 meses | Igual a la nominal sin intereses atrasados |

### 15.5 Correlación y Monte Carlo (`test_loss_correlation.py`, `test_loss_montecarlo.py`)

| ID | Caso | Esperado |
|---|---|---|
| LR01 | Defaults generados con `ρ` conocida y muchos años | Se recupera |
| LR02 | Doblar los nodos de cuadratura | Cambio despreciable |
| LR03 | Persistencia con hueco | Solo parejas consecutivas |
| LR04 | `φ̂` negativo | Se usa 0 |
| LR05 | `m(z)` | Media 1 sobre `z` normal |
| LM01 | Cartera homogénea, LGD constante | Basilea ±2 % |
| LM02 | Dos semillas | VaR 99,9 % a menos del 2 % |
| LM03 | Interpolación frente a cálculo directo | Diferencia ≤ 0,1 % |
| LM04 | `ρ = 0` | Sin dispersión: VaR = EL |
| LM05 | `φ = 1` | Los tres `Z` iguales |
| LM06 | Condicionada: media de `LGD(z)` | La LGD del escenario, con su `δ` |
| LM07 | Granularidad | Las dos versiones reciben los mismos `Z`; salen 99 y 99,9 % |
| LM08 | Cartera con curados | La suma por simulación; `ρ` del segmento |
| LM09 | Stock en el Monte Carlo | Media de la pérdida igual a `EAD × LGD`; crece con `z`; el mismo `z` del año 1 que el resto |

### 15.6 Escenarios, aceptación y salidas (`test_loss_scenarios.py`, `test_loss_acceptance.py`, `test_loss_reports.py`)

| ID | Caso | Esperado |
|---|---|---|
| LE01 | Descomposición | Ciclo + precios + interacción = diferencia total |
| LE02 | Rejilla | El mínimo de la senda es la caída pedida; 40 y 50 % marcados |
| LE03 | Sensibilidad ponderada sin la tabla de Clarity | Declarada como no hecha |
| LA01 | A1 en el borde de cada margen | Cumple y no cumple |
| LA02 | A2, A3 y A4 en casos construidos | Cumple y no cumple |
| LA03 | Rechazo | Informe marcado y código 0 |
| LA04 | Atribución con un error sembrado en una pieza | Desaparece en su paso |
| LA05 | Liquidaciones con `actual_loss` vacío, a mano | Parte imputada exacta; cota con 0 ≤ media ≤ doble |
| LO03 | Cada tabla de pérdidas | Tres líneas y el total; VaR total = cuantil de la suma simulada de las tres |
| LO01 | Salidas | Sin `loan_id` y con las marcas de `disclosure` |
| LO02 | Dos ejecuciones | Ficheros idénticos |

### 15.7 La Fase 4 está terminada cuando

- [ ] **1.** Esta spec y la 0004 estaban commiteadas antes del primer cálculo.
- [ ] **2.** Los tests de §15 pasan y la suite completa sigue en verde.
- [ ] **3.** `information_cutoff.csv` confirma el corte y el overlay cortado coincide con el publicado.
- [ ] **4.** El cuadre de la cartera suma, y toda pérdida se da con sus tres líneas y el total (§12.3).
- [ ] **5.** Están publicados EL, descomposición, rejilla, **todas** las sensibilidades, distribuciones, `ρ`, criterios,
  atribución (si toca) y veredicto, sea cual sea.
- [ ] **6.** La 0004 recoge la lectura de los resultados, sin cambiar los criterios.
- [ ] **7.** Ni los ficheros ni el historial contienen datos de préstamos, modelos ni la clave de FRED.

### 15.8 Qué hereda la Fase 5

El veredicto, las tablas de `reports/portfolio_loss/`, las limitaciones de §13 y el examen de §11.4.
