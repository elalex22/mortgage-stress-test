# Especificación de la Fase 1: ingesta, calidad y tabla de modelización

Este documento dice **qué** debe hacer la Fase 1 y cómo se comprueba. El **porqué** de cada decisión
está en [decisions/0001-definicion-default-y-poblacion.md](decisions/0001-definicion-default-y-poblacion.md).

Fuente del layout y de las definiciones: *General User Guide*, *File Layout* y *Release Notes* del SFLLD,
Release 48 (octubre de 2026).

## 1. Objetivo y alcance

**Objetivo.** Convertir los ficheros de texto del SFLLD en una tabla con una fila por préstamo y fecha de
snapshot, que contenga solo información conocida en esa fecha y el target `default_12m`.

Un **snapshot** es una foto de la cartera viva en un mes `t`. Desde ella se miran los 12 meses siguientes
para saber si el préstamo hace default.

**Dentro de la Fase 1:**
1. Ingesta de texto a Parquet tipado.
2. Controles de calidad, con un informe agregado.
3. Tabla de modelización, en las variantes `main` y `strict`.
4. EDA agregado (§8), README y CI.

**Fuera de la Fase 1:**

| Tema | Dónde se tratará |
|---|---|
| Modelo de PD y selección de variables | Fase 2 |
| LTV actualizado con un índice de precios de vivienda (FHFA) | Inicio de la Fase 2; aquí solo se conservan las claves de cruce |
| Modelo satélite y datos macro | Fase 3 |
| Cálculo de LGD, EAD y correlación | Fase 4; aquí solo se conservan sus campos |
| Reentrada en la población tras una cura (re-default) | Trabajo futuro |

## 2. Datos

### 2.1 Ficheros

- Dataset estándar, ficheros *sample*: muestra aleatoria simple de 50.000 préstamos por año completo de
  originación, y una cantidad proporcional en los años parciales.
- Cada `sample_YYYY.zip` contiene `sample_orig_YYYY.txt` (originación, una fila por préstamo) y
  `sample_perf_YYYY.txt` (rendimiento, una fila por préstamo y mes).
- Separador `|`, sin cabecera. 31 columnas de originación y 35 de rendimiento.
- Originaciones desde 01/1999 y rendimiento hasta **06/2026** (Release 48).
- Se descargan todos los vintages. `configs/` define dos listas: `vintages_dev` (2005-2008, 2012, 2019-2020),
  para desarrollar, y `vintages_full` (1999-2025), para los resultados. Los tests no dependen de ninguna.

**Dos avisos para interpretar los resultados:**
- **La muestra no pondera por volumen.** Hay 50.000 préstamos por año, se originaran muchos o pocos. Una tasa
  agregada de varios vintages no es la tasa de la cartera real de Freddie Mac. Se guarda `vintage` para poder
  ponderar después.
- **Las primeras fechas no son representativas.** En 1999-2001 solo hay préstamos muy jóvenes, que casi no
  impagan. Los snapshots se consideran representativos a partir de `representative_from`, cuando ya haya
  varios vintages anteriores cargados: en concreto, la **primera fecha con al menos 4 vintages que pesan un 5 % o
  más de la cartera viva** (§8.3). El EDA sugiere el valor y se fija en configs/ tras revisar la figura d. Con los
  datos reales es **2002-03**: 4 vintages con peso, 111.180 préstamos vivos y 17 meses de antigüedad media
  (decisión 29). Las filas anteriores se calculan igualmente, pero no se interpretan como tasa de la cartera.
  **17 meses no es una cartera madura** (48 meses en 2012-2015): la Fase 3 repetirá el satélite desde
  `sensitivity_from` = **2013-03**, la primera fecha en que la antigüedad media se estabiliza (§8.3).

### 2.2 Capas

| Capa | Ruta | Contenido | Regla |
|---|---|---|---|
| raw | `data/raw/` | Ficheros de texto originales | No se modifica. Se lee todo como `VARCHAR`, sin inferir tipos |
| interim | `data/interim/origination/vintage=YYYY/` y `data/interim/performance/vintage=YYYY/` | Parquet tipado | Conserva todas las filas y las 66 columnas raw, que pasan a ser 67: la mora se guarda en dos (§2.5). Los códigos "no disponible" pasan a `NULL` |
| processed | `data/processed/modeling_table/variant=main/` y `variant=strict/` | Tabla de modelización | Solo filas válidas según §Default |

Ninguna capa se commitea. A `reports/` solo llegan agregados.

### 2.3 Reglas de tipado

1. **Los códigos "no disponible" son propios de cada columna; nunca se aplica una lista global.** En la mora,
   `09` son 9 meses de impago y `99` es el tope de la escala (99 meses o más). Convertirlos en `NULL` borraría los impagos más graves.
2. El texto vacío pasa a `NULL` en todas las columnas.
3. Las fechas `YYYYMM` pasan a `DATE` con **día 1** (`202506` -> `2025-06-01`). Así se suman meses sin
   problemas de fin de mes. El día no tiene significado.
4. Los códigos de mora y de baja se normalizan: `3` y `03` son equivalentes, igual que `1` y `01`.
5. Un valor fuera del rango documentado genera un aviso, pero no se cambia.
6. Se quitan los espacios de los extremos antes de comparar códigos; si no queda nada, es `NULL`. Versiones antiguas
   usaban espacios como "no disponible", y el layout da a la mora 3 caracteres aunque sus códigos tengan 2.
7. MSA y Zero Balance Code se guardan como `VARCHAR` aunque el layout los declare numéricos: son etiquetas, no cantidades.

### 2.4 Originación: 31 columnas

| Pos. | Nombre oficial | Columna | Tipo | Código -> `NULL` |
|---|---|---|---|---|
| 1 | Classic FICO | `classic_fico` | SMALLINT | 9999 |
| 2 | First Payment Date | `first_payment_date` | DATE | |
| 3 | First Time Homebuyer Indicator | `first_time_homebuyer` | VARCHAR | 9 |
| 4 | Maturity Date | `maturity_date` | DATE | |
| 5 | Metropolitan Statistical Area (MSA) Or Metropolitan Division | `msa` | VARCHAR | vacío |
| 6 | Mortgage Insurance Percentage (MI %) | `mi_pct` | SMALLINT | 999 (0 = sin seguro) |
| 7 | Number of Units | `num_units` | SMALLINT | 99 |
| 8 | Occupancy Status | `occupancy_status` | VARCHAR | 9 |
| 9 | Original Combined Loan-to-Value (CLTV) | `orig_cltv` | SMALLINT | 999 |
| 10 | Original Debt-to-Income (DTI) Ratio | `orig_dti` | SMALLINT | 999 |
| 11 | Original UPB | `orig_upb` | DECIMAL(14,2) | |
| 12 | Original Loan-to-Value (LTV) | `orig_ltv` | SMALLINT | 999 |
| 13 | Original Interest Rate | `orig_interest_rate` | DECIMAL(6,3) | |
| 14 | Channel | `channel` | VARCHAR | 9 |
| 15 | Prepayment Penalty Indicator | `prepayment_penalty` | VARCHAR | |
| 16 | Amortization Type | `amortization_type` | VARCHAR | |
| 17 | Property State | `property_state` | VARCHAR | |
| 18 | Property Type | `property_type` | VARCHAR | 99 |
| 19 | Postal Code | `zip3` | VARCHAR | 000 (conservar ceros a la izquierda) |
| 20 | Loan Identifier | `loan_id` | VARCHAR | |
| 21 | Loan Purpose | `loan_purpose` | VARCHAR | 9 |
| 22 | Original Loan Term | `orig_loan_term` | SMALLINT | |
| 23 | Number of Borrowers | `num_borrowers` | SMALLINT | 99 |
| 24 | Seller Name | `seller_name` | VARCHAR | 99 |
| 25 | Super Conforming Flag | `super_conforming` | VARCHAR | |
| 26 | Pre-HARP Loan Sequence Number | `pre_harp_loan_id` | VARCHAR | vacío |
| 27 | Special Eligibility Program | `special_eligibility_program` | VARCHAR | vacío |
| 28 | HARP Indicator | `relief_refinance_indicator` | VARCHAR | |
| 29 | Property Valuation Method | `property_valuation_method` | SMALLINT | 7 |
| 30 | Interest Only (I/O) Indicator | `interest_only` | VARCHAR | |
| 31 | VantageScore 4.0 | `vantage_score` | SMALLINT | 9999 |

La columna 28 se renombra porque su nombre oficial engaña: `Y` significa *Relief Refinance*. Solo es HARP si
además el LTV original supera el 80 %.

### 2.5 Rendimiento mensual: 35 columnas

| Pos. | Nombre oficial | Columna | Tipo | Código -> `NULL` |
|---|---|---|---|---|
| 1 | Loan Identifier | `loan_id` | VARCHAR | |
| 2 | Period | `period` | DATE | |
| 3 | Current Actual UPB | `current_upb` | DECIMAL(14,2) | |
| 4 | Current Loan Delinquency Status | `delinquency_code` y `delinquency_months` | VARCHAR y SMALLINT | **solo XX** (ver nota) |
| 5 | Loan Age | `loan_age_reported` | SMALLINT | |
| 6 | Remaining Months to Legal Maturity | `remaining_months` | SMALLINT | |
| 7 | Underwriting Defect and Major Servicing Defect Settlement Date | `defect_settlement_date` | DATE | vacío |
| 8 | Modification Flag | `modification_flag` | VARCHAR | vacío = no modificado |
| 9 | Zero Balance Code | `zero_balance_code` | VARCHAR | vacío = activo |
| 10 | Zero Balance Effective Date | `zero_balance_date` | DATE | vacío |
| 11 | Current Interest Rate | `current_interest_rate` | DECIMAL(8,3) | |
| 12 | Current Non-Interest Bearing UPB | `non_interest_bearing_upb` | DECIMAL(14,2) | |
| 13 | Due Date of Last Paid Installment (DDLPI) | `ddlpi` | DATE | |
| 14 | MI Recoveries | `mi_recoveries` | DECIMAL(14,2) | vacío |
| 15 | Net Sales Proceeds | `net_sales_proceeds` | DECIMAL(14,2) | vacío |
| 16 | Non MI Recoveries | `non_mi_recoveries` | DECIMAL(14,2) | vacío |
| 17 | Total Expenses | `total_expenses` | DECIMAL(14,2) | vacío |
| 18 | Legal Costs | `legal_costs` | DECIMAL(14,2) | vacío |
| 19 | Maintenance and Preservation Costs | `maintenance_costs` | DECIMAL(14,2) | vacío |
| 20 | Taxes and Insurance | `taxes_and_insurance` | DECIMAL(14,2) | vacío |
| 21 | Miscellaneous Expenses | `misc_expenses` | DECIMAL(14,2) | vacío |
| 22 | Actual Loss | `actual_loss` | DECIMAL(14,2) | vacío |
| 23 | Cumulative Modification Costs | `cumulative_modification_costs` | DECIMAL(14,2) | vacío |
| 24 | Interest Rate Step Indicator | `interest_rate_step` | VARCHAR | vacío = no modificado |
| 25 | Payment Deferral Flag | `payment_deferral_flag` | VARCHAR | vacío |
| 26 | Estimated Loan-to-Value (ELTV) | `eltv` | SMALLINT | 999 |
| 27 | Zero Balance Removal UPB | `zero_balance_removal_upb` | DECIMAL(14,2) | vacío |
| 28 | Delinquent Accrued Interest | `delinquent_accrued_interest` | DECIMAL(14,2) | vacío |
| 29 | Delinquency Due to Disaster | `disaster_flag` | VARCHAR | vacío |
| 30 | Borrower Assistance Plan | `assistance_plan` | VARCHAR | vacío |
| 31 | Current Period Modification Costs | `current_modification_costs` | DECIMAL(14,2) | vacío |
| 32 | Current Interest Bearing UPB | `interest_bearing_upb` | DECIMAL(14,2) | |
| 33 | Mortgage Insurance Cancellation Indicator | `mi_cancellation` | VARCHAR | 7 |
| 34 | Servicer Name | `servicer_name` | VARCHAR | |
| 35 | Bankruptcy Cramdown Costs | `cramdown_costs` | DECIMAL(14,2) | vacío |

**Nota sobre la mora (columna 4).** Mezcla números y letras, así que se guarda en dos columnas:

| Valor raw | `delinquency_code` | `delinquency_months` |
|---|---|---|
| `00`...`99` | el código normalizado a dos dígitos | 0...99 |
| `RA` | `RA` | `NULL` |
| `XX` o vacío | `NULL` | `NULL` |

Un estado es **conocido** si `delinquency_code` no es `NULL`. `RA` es un estado conocido.

### 2.6 Trampas de los datos

- **`loan_age_reported` se reinicia al modificar el préstamo.** La antigüedad se calcula desde `first_payment_date`.
- **El rendimiento empieza cuando Freddie Mac adquiere el préstamo**, no en la originación. Lo ocurrido antes no es observable.
- **Forbearance y desastre solo están informados desde 01/2014.** Antes, no se sabe si había ayuda.
- **ELTV solo está informado desde 04/2017.** No cubre la crisis de 2008.
- **El UPB se redondea a 1.000 $.** `orig_upb`, siempre. `current_upb`, mientras la antigüedad es de 6 meses o menos,
  salvo en saldos de hasta 500 $ y en préstamos modificados. `upb_ratio` puede superar ligeramente 1 sin ser un error.
- **`00` hasta 09/2025** puede significar "ciclo antes del primer pago".
- **`XX` antes del primer pago desde 10/2025.** Tras el cambio de ciclo, el mes previo al primer pago llega como `XX`
  en lugar de `00`: los 13.530 meses `XX` de los vintages 2024-2025 son de este tipo, uno por préstamo. Es un nulo
  estructural (§5.3) y no afecta al target, porque P2 deja fuera los meses anteriores al primer pago.
- **`vantage_score` está vacío** en todos los vintages de la Release 48 (1999-2025). La Fase 2 no puede usarlo:
  la puntuación disponible es `classic_fico`.
- **`msa` falta en muchos préstamos:** entre el 44 % y el 92 % de cobertura según el vintage. Para cruzar con el índice
  de precios de la vivienda se usa `zip3` o `property_state`.
- **Signo de las pérdidas (Release 47+):** recuperaciones negativas, gastos y pérdidas positivos.
- **`actual_loss` es nulo** en las bajas de los tres meses anteriores al fin de los datos. Afecta a la LGD de la Fase 4.
- **El ciclo contable cambió** en 05/2019 y en 10/2025, lo que puede desplazar algunos eventos un mes.
- **`num_borrowers` cambia de significado.** Hasta 2018Q1, `2` es "más de 1"; después es el número exacto. Para comparar
  épocas hay que agrupar en 1 y 2 o más.
- **El rango de LTV y CLTV cambia.** Hasta 2018Q1 solo se informan 6-105 % y 6-200 % (salvo HARP); después, 1-998 %.
  Fuera de rango son nulos.
- **Otras coberturas parciales:** `property_valuation_method` desde 2017, `special_eligibility_program` desde 03/2015,
  `mi_cancellation` desde 2015 y `cramdown_costs` solo en bajas posteriores a 09/2025.
- **`NULL` no siempre es un dato perdido.** El `9` de `first_time_homebuyer` y el `7` de `mi_cancellation` también
  significan "no aplicable".
- **El DTI ausente de las refinanciaciones de ayuda es un nulo estructural.** Falta en el 100 % de los préstamos con
  `relief_refinance_indicator = 'Y'`, sean HARP o no, frente a un 0,0-0,2 % en el resto (vintages 2009-2018). No es un
  dato perdido al azar: depende del programa. **La Fase 2 necesita un tratamiento explícito**: ni eliminar esas filas
  ni imputar la media o la mediana sin más. `is_relief_refinance` identifica el grupo; `is_harp` no basta, y
  `exclude_harp` tampoco elimina el problema, porque deja dentro las de LTV <= 80.

## 3. Esquema de la tabla de modelización

Clave única: (`loan_id`, `snapshot_date`) dentro de cada variante.

| Columna | Tipo | Significado |
|---|---|---|
| **Identificación** | | |
| `loan_id` | VARCHAR | Identificador del préstamo. Sirve para agrupar, no es un predictor |
| `snapshot_date` | DATE | Mes del snapshot (`t`), con día 1 |
| `vintage` | SMALLINT | Año del fichero de originación |
| **Originación** | | |
| `classic_fico`, `vantage_score` | SMALLINT | Puntuaciones de crédito. `vantage_score` es siempre nulo en la Release 48 |
| `orig_ltv`, `orig_cltv`, `orig_dti` | SMALLINT | Ratios en %. El DTI es siempre nulo en Relief Refinance, sea HARP o no (§2.6) |
| `orig_upb` | DECIMAL(14,2) | Importe original |
| `orig_interest_rate` | DECIMAL(6,3) | Tipo de interés original, en % |
| `orig_loan_term` | SMALLINT | Plazo original, en meses |
| `mi_pct` | SMALLINT | Cobertura del seguro hipotecario, en % |
| `num_units`, `num_borrowers` | SMALLINT | Viviendas del inmueble y titulares |
| `first_time_homebuyer`, `occupancy_status`, `property_type`, `loan_purpose`, `channel` | VARCHAR | Códigos originales |
| `first_payment_date` | DATE | Primer pago exigible |
| `property_state`, `msa`, `zip3` | VARCHAR | Geografía: satélite por estado y cruce con el índice de precios |
| **Comportamiento en `t`** | | |
| `delinquency_months` | SMALLINT | Mora en `t`, en meses |
| `max_delinquency_12m` | SMALLINT | Peor mora conocida entre `t-11` y `t` |
| `months_delinquent_12m` | SMALLINT | Meses con mora >= 1 entre `t-11` y `t` |
| `months_observed_12m` | SMALLINT | Meses con estado conocido entre `t-11` y `t` (1 a 12) |
| `loan_age_months` | SMALLINT | Meses desde `first_payment_date`, más 1. Vale 1 en el primer pago |
| `remaining_months` | SMALLINT | Meses hasta el vencimiento. Usa el vencimiento modificado si lo hay |
| `current_upb` | DECIMAL(14,2) | Saldo vivo |
| `upb_ratio` | DOUBLE | `current_upb / orig_upb` |
| `current_interest_rate` | DECIMAL(8,3) | Tipo de interés vigente, en % |
| `eltv` | SMALLINT | LTV estimado por Freddie Mac. `NULL` antes de 04/2017 |
| **Flags en `t`** | | |
| `is_relief_refinance` | BOOLEAN | `relief_refinance_indicator = 'Y'` |
| `is_harp` | BOOLEAN | Relief Refinance y `orig_ltv > 80`. `NULL` si es Relief Refinance y falta el LTV |
| `is_modified` | BOOLEAN | `modification_flag` es `Y` o `P` |
| `in_forbearance` | BOOLEAN | `assistance_plan = 'F'`. `NULL` antes de 01/2014 |
| `is_disaster_delinquency` | BOOLEAN | `disaster_flag = 'Y'`. `NULL` antes de 01/2014 |
| **Resultados: nunca son predictores** | | |
| `default_12m` | TINYINT | Target, 0 o 1, sin nulos |
| `prepaid_12m` | TINYINT | 1 si hay ZBC 01 en la ventana sin default en ese mes ni antes. Incluye vencimientos |

`months_observed_12m` acompaña a las dos variables de mora: "0 meses en mora" no significa lo mismo con 2
meses de historial que con 12.

**El historial empieza en el primer pago.** Las tres columnas `_12m` solo cuentan meses con `period >= first_payment_date`.
Antes del primer pago no se exigía nada: su `00` (o su `XX` desde 10/2025) no describe el comportamiento del
prestatario. Por eso `months_observed_12m <= loan_age_months`.

**Regla contra la fuga de información:** todas las columnas, salvo las de resultados, se calculan con datos de
periodo menor o igual que `t`.

## 4. §Default

Los nombres en `código` de esta sección son parámetros de `configs/` (§6). Se escriben los valores por defecto.

### 4.1 Evento de default

Un préstamo tiene un evento en el mes `m` si se cumple al menos una condición:

| Regla | Condición |
|---|---|
| E1 | `delinquency_months >= 3` (`dpd_threshold`) y el mes **no está eximido** |
| E2 | `delinquency_code = 'RA'` (adquisición REO) |
| E3 | `zero_balance_code` en {02, 03, 09, 15} (`default_zbc`) |

**Mes eximido.** Solo en la variante `main`: el mes tiene `assistance_plan = 'F'` o `disaster_flag = 'Y'`.
- La exención afecta solo a E1. E2 y E3 cuentan siempre.
- Los planes `R` (repago) y `T` (periodo de prueba) no eximen.
- Se evalúa mes a mes. Si la ayuda termina y la mora sigue en 3 o más, hay evento en el primer mes sin ayuda.

Modificar el préstamo no es un evento de default.

### 4.2 Fechas de snapshot

- `snapshot_frequency: quarterly` usa marzo, junio, septiembre y diciembre. `monthly` usa todos los meses.
- La ventana de resultado va de `t+1` a `t+12` (`horizon_months`). El mes `t` no pertenece a ella.
- **Censura por la derecha:** si `t+12` es posterior a `performance_cutoff`, se descarta la fecha **entera**,
  incluidos los defaults ya observados. Conservar solo esos inflaría la tasa.
- Con la Release 48, el último snapshot válido es **2025-06**.

### 4.3 Población

Un préstamo está en la población de `t` si cumple **todas** las condiciones:

| Regla | Condición | Motivo de exclusión |
|---|---|---|
| P1 | Tiene registro en `t` | No genera fila candidata |
| P2 | `t >= first_payment_date` | `before_first_payment` |
| P3 | Sin código de baja en `t` | `terminated_at_snapshot` |
| P4 | Sin evento de default en ningún mes `<= t` | `prior_default` |
| P5 | Estado de mora conocido en `t` | `unknown_status_at_snapshot` |
| P6 | Si `exclude_harp` es verdadero, `is_harp` no es verdadero | `harp_excluded` |

P6 solo excluye los HARP confirmados. Una Relief Refinance sin LTV tiene `is_harp` nulo y se queda: no se descarta un
préstamo por algo que no se puede comprobar.

P4 hace el default **absorbente**: tras el primer evento, el préstamo no vuelve aunque se cure. Como depende
de §4.1, la población de `strict` es distinta de la de `main`.

Consecuencia: en `main`, un préstamo en forbearance con 4 meses de mora sigue en la población. Se identifica
con `in_forbearance`.

### 4.4 Resultado de la ventana

Se aplica la **primera** regla que se cumpla:

| Regla | Situación en `t+1...t+12` | Resultado |
|---|---|---|
| R1 | Hay un evento de default | `default_12m = 1` |
| R2 | Salida ambigua: ZBC 96 o 16 (`ambiguous_exit_zbc`), o desaparición sin código | Fila excluida: `ambiguous_exit` |
| R3 | Más de 2 meses desconocidos (`max_unknown_months`) | Fila excluida: `too_many_unknown_months` |
| R4 | Ninguna de las anteriores | `default_12m = 0` |

**Precisiones:**
- **Mismo mes:** si coinciden un evento de default y una baja con otro código, gana el default (R1).
- **Desaparición:** el último registro del préstamo es anterior a `t+12` y no tiene código de baja.
- **Mes desconocido:** mes de la ventana con estado desconocido, o sin registro cuando el préstamo reaparece después.
- **No son desconocidos** el mes de una baja con código ni los posteriores a ella: el desenlace ya se conoce.
- R2 y R3 excluyen **solo esa fila**. Los snapshots anteriores del préstamo se conservan si su ventana es válida.
- **Prepago:** un ZBC 01 sin default en ese mes ni antes lleva a R4, con `prepaid_12m = 1`.

### 4.5 Variantes

| Variante | `exempt_forbearance` | Uso |
|---|---|---|
| `main` | `true` | Definición principal |
| `strict` | `false` | Sensibilidad: cualquier mora de 90+ días cuenta |

Cada ejecución genera la tabla de una variante. No se combinan como dos columnas, porque también cambia la población.

Propiedades que deben cumplirse:
- Todo préstamo que supera P1-P6 en `strict` también las supera en `main`.
- En las filas comunes, `default_12m` de `main` es menor o igual que el de `strict`.
- Si la ventana termina antes de 01/2014, ambas variantes coinciden, porque la ayuda no está informada.

### 4.6 Embudo de exclusiones

Las filas excluidas no llegan a la tabla. Se genera un informe agregado por variante, `snapshot_date` y motivo.
Cada fila excluida tiene **un solo motivo**: el primero en el orden P2, P3, P4, P5, P6, R2, R3.
Debe cumplirse: `candidatas = filas finales + suma de exclusiones`.

Las fechas censuradas se listan aparte, con el motivo `incomplete_window`.

`uv run python -m mortgage_stress_test.data.target --variant main` (o `strict`) lee interim y escribe:

| Fichero | Contenido |
|---|---|
| `data/processed/modeling_table/variant={v}/data.parquet` | La tabla de la variante |
| `reports/target/funnel_{v}.csv` | Una fila por `snapshot_date`: candidatas, filas excluidas por motivo y filas finales |
| `reports/target/censored_{v}.csv` | Fechas censuradas, con los préstamos que tienen registro en ellas |

Los CSV aplican la supresión de celdas pequeñas de §5.3; Q9 comprueba el embudo con los valores reales. Se publica
todo o nada: con un error Q9, processed y reports quedan como estaban.

### 4.7 Limitaciones conocidas

- **Salida del forbearance.** Puede pasar algún mes entre el fin de la ayuda y la regularización de la deuda.
  En ese intervalo `main` marca default aunque el préstamo acabe al corriente. El EDA lo mide de forma agregada
  (decisión 4): de los préstamos que `strict` da por impagados en 2020-2021, un 7-9 % acaba en default en `main`;
  en 2014-2016, un 55-66 %. Separar los que pasan a un aplazamiento del pago (`payment_deferral_flag`) queda para
  la Fase 2.
- **Cartera joven al principio.** En `representative_from` (2002-03) la antigüedad media es de 17 meses; se
  estabiliza en unos 48 en 2013. La Fase 3 hará una sensibilidad desde `sensitivity_from` (§8.3).
- **Antes de 2014** no se pueden separar las moras con ayuda pactada. La definición es más estricta en 2008 que en 2020.
- **Defaults no observables:** los anteriores a la adquisición por Freddie Mac y los ocultos en meses desconocidos.
- **Ventanas solapadas.** Con frecuencia trimestral, un default aparece en hasta 4 snapshots. La Fase 2 debe
  agrupar por `loan_id` al estimar errores y dejar 12 meses de separación entre entrenamiento y validación.

## 5. Controles de calidad de datos

Hay dos niveles. Un **error** detiene el proceso y no se escribe la capa siguiente. Un **aviso** se anota en el
informe y el proceso continúa. El informe contiene solo recuentos y porcentajes, nunca filas de préstamos.

### 5.1 Errores

| Control | Condición que detiene el proceso |
|---|---|
| Q1 Estructura | Alguna línea no tiene 31 o 35 columnas |
| Q2 Conversión | Un valor no vacío no se puede convertir a su tipo |
| Q3 Recuento | Las filas de interim no coinciden con las de raw |
| Q4 Clave de originación | `loan_id` nulo o duplicado |
| Q5 Clave de rendimiento | (`loan_id`, `period`) nulo o duplicado |
| Q6 Huérfanos de rendimiento | Registros de rendimiento sin originación |
| Q7 Dominio crítico | Código de mora distinto de `00`-`99`, `RA`, `XX` o vacío; o ZBC distinto de 01, 02, 03, 09, 15, 16, 96 o vacío |
| Q8 Fin de datos | El periodo máximo no coincide con `performance_cutoff` |
| Q9 Tabla final | Clave duplicada, target nulo o embudo que no cuadra |

Q7 es un error porque un código nuevo cambiaría el target sin que nadie lo notara. Q8 solo se comprueba sobre
el conjunto de vintages cargados, no en cada fichero.

### 5.2 Avisos

| Control | Qué se mide | Umbral inicial |
|---|---|---|
| W1 Nulos | % de nulos por columna y vintage | > 10 % en FICO, LTV o DTI (DTI sin contar Relief Refinance, sea HARP o no) |
| W2 Rangos | FICO 300-850; DTI 0-65; LTV 1-998; tipo de interés > 0 | > 0 filas |
| W3 Originación sin rendimiento | Préstamos sin ningún mes | > 0,5 % |
| W4 Huecos | Préstamos con meses intermedios ausentes | > 1 % |
| W5 Estado desconocido | % de meses con `XX` o vacío posteriores al primer pago, por año | > 1 % |
| W6 Desapariciones | Préstamos sin código de baja que terminan antes del fin de datos | > 0,5 % |
| W7 Tras la baja | Registros posteriores a un ZBC | > 0 filas |
| W8 Signo de pérdidas | `net_sales_proceeds` o `mi_recoveries` positivos; `total_expenses` negativo | > 5 % de los informados |
| W9 Vintage | Préstamos cuyo año de `loan_id` no coincide con el del fichero | > 0,05 % del vintage |
| W10 Cobertura | Primer periodo con datos en forbearance, desastre y ELTV | Anterior a 01/2014, anterior a 01/2014 y distinto de 04/2017 |

W1 excluye del DTI a todo el grupo Relief Refinance porque ahí el nulo es estructural (§2.6): contarlo mediría el peso
del programa en el vintage, no la calidad del dato. Un préstamo con el indicador nulo sí se cuenta.

Los umbrales son un **punto de partida por juicio experto**. Se revisarán tras la primera carga real.

### 5.3 Informe de calidad

`uv run python -m mortgage_stress_test.data.quality_report` lee interim y escribe en `reports/quality/` un resumen
(`quality_report.md`) y las tablas CSV: controles W2-W10, cobertura, mora por año, bajas por año, meses desconocidos y
signo de las pérdidas. W1 lo da la ingesta; aquí se ve su detalle en la cobertura.

**Supresión de celdas pequeñas.** El informe se puede publicar, así que ninguna celda describe a pocos préstamos:
- Una celda con 1 a 9 préstamos se muestra como `<10`, aunque cuente meses. El 0 se muestra.
- Si el total de la fila permitiera deducirla, se ocultan más celdas, marcadas con `*`, hasta que haya al menos dos
  ocultas que sumen 10 préstamos o más.
- El estado OK o AVISO se decide con los valores reales.
- El límite de 10 es una constante del código, no un parámetro.
- La protección actúa dentro de cada fila. No descarta deducciones que combinen márgenes distintos (vintage y año).

**Nulos estructurales.** Se separan de los reales, y la cobertura se da también sobre lo aplicable:

| Campo | El nulo es estructural si |
|---|---|
| `orig_dti` | `relief_refinance_indicator = 'Y'` |
| `property_valuation_method` | Vintage anterior a 2017 |
| `eltv` | Periodo anterior a 04/2017 |
| `assistance_plan`, `disaster_flag` | Siempre: antes de 2014 no se informan y después el vacío significa "no hay" |
| `zero_balance_date`, `zero_balance_removal_upb` | Mes sin baja |
| `delinquency_code` | Periodo anterior a `first_payment_date` (§2.6) |
| `vantage_score` | Vintage hasta 2025 (§2.6) |
| Campos de pérdidas | Mes sin baja con ZBC 02, 03, 09 o 15 |
| `actual_loss` | Además, en los tres últimos meses de datos |

**Ámbito de los controles.** W2, W3, W4, W6, W7 y W9 se evalúan por vintage; W5, por año natural; W8 y W10, sobre el
conjunto cargado, porque un vintage con pocas liquidaciones daría avisos por azar. La base de W3, W4 y W6 son los
préstamos originados. W2 incluye también el CLTV, con el rango del LTV. W10 es "no evaluable" si los datos cargados no
contienen el mes esperado.

**W10 distingue dos tipos de campo.** El ELTV se calcula para todos los préstamos desde 04/2017, así que debe empezar
justo ese mes. Forbearance y desastre son indicadores de evento: el primer caso depende de cuándo ocurre uno (el primer
desastre de la muestra es de 2014-06), así que solo avisan si aparecen **antes** de 01/2014. Sin ningún caso, avisan.

**W9 tiene un umbral relativo.** En la primera carga, el vintage 2008 tiene menos de 10 préstamos con otro año en el
`loan_id`. Con un umbral de "> 0", ese aviso se repetiría en cada ejecución y acabaría ignorándose.

## 6. Parámetros en `configs/`

Fichero previsto: `configs/phase1.yaml`. El código no contiene estos valores; los lee y los valida al arrancar.

```yaml
data:
  release: 48
  performance_cutoff: "2026-06"
  vintage_set: dev                 # dev | full
  vintages_dev: [2005, 2006, 2007, 2008, 2012, 2019, 2020]
  vintages_full: {from: 1999, to: 2025}

snapshots:
  snapshot_frequency: quarterly    # quarterly | monthly
  horizon_months: 12
  representative_from: "2002-03"   # sugerido por el EDA (§8.3) y fijado tras revisar la figura d
  sensitivity_from: "2013-03"      # inicio posterior para la sensibilidad de la Fase 3 (§8.3); null si no hay

default:
  dpd_threshold: 3                 # meses de mora (90+ días)
  default_zbc: ["02", "03", "09", "15"]
  ambiguous_exit_zbc: ["16", "96"]
  max_unknown_months: 2
  prior_default_policy: absorbing  # único valor admitido en la Fase 1
  exempt_assistance_plans: ["F"]
  exempt_disaster: true

population:
  exclude_harp: false

variants:
  main: {exempt_forbearance: true}
  strict: {exempt_forbearance: false}

quality_thresholds:
  max_null_pct_key_fields: 10.0
  max_orig_without_perf_pct: 0.5
  max_loans_with_gaps_pct: 1.0
  max_unknown_status_pct: 1.0
  max_disappeared_pct: 0.5
  max_wrong_loss_sign_pct: 5.0
  max_loan_id_mismatch_pct: 0.05
```

- `exempt_forbearance` activa o desactiva la exención completa. `exempt_assistance_plans` y `exempt_disaster`
  concretan qué exime cuando está activa.
- Los códigos ZBC van entre comillas: sin ellas, YAML puede leer `02` como el número 2.
- Un valor no admitido produce un error claro al arrancar. En particular, `prior_default_policy` solo acepta
  `absorbing`.
- El nombre `default_12m` supone un horizonte de 12. Con otro `horizon_months`, la Fase 1 debe dar error en
  lugar de guardar un target mal etiquetado.
- Otras reglas de validación: los ZBC deben estar en el dominio de Q7, sin `01` (es un prepago) y sin repetirse entre
  `default_zbc` y `ambiguous_exit_zbc`; `dpd_threshold >= 1`; `0 <= max_unknown_months < horizon_months`;
  `exempt_assistance_plans` solo admite F, R y T; `variants` tiene exactamente `main` y `strict`. Cada mensaje de error
  nombra la clave que falla.
- El vintage 2026 no se carga: con la Release 48 no aportaría filas a la tabla, porque aún no tiene ventanas completas.

## 7. Criterios de aceptación

Hay un test por regla, siempre con fixtures sintéticos.

**Préstamo base**, salvo que el caso diga otra cosa:
- Primer pago en 2010-01, un registro mensual hasta el fin de datos (2026-06), mora `00`, sin ayudas ni bajas.
- Snapshot `t` = 2015-03, con ventana de 2015-04 a 2016-03. Variante `main`.
- En los casos de forbearance y desastre, `t` = 2020-03, con ventana de 2020-04 a 2021-03.
- Cada caso indica solo lo que cambia. Tras una baja no hay más registros.

### 7.1 Disparo del default (`tests/test_target.py`)

| ID | Regla | Caso | Esperado |
|---|---|---|---|
| D01 | R4 | Siempre al corriente | 0 |
| D02 | E1 | Mora 1, 2, 3 en 2015-04, 05 y 06; después 0 | 1 |
| D03 | E1, umbral | Mora 1, 2 en 2015-04 y 05; después 0 | 0 |
| D04 | Ventana, borde final | Primera mora 3 en 2016-03 (`t+12`) | 1 |
| D05 | Ventana, borde final | Primera mora 3 en 2016-04 (`t+13`) | 0 |
| D06 | Ventana, borde inicial | Mora 2 en 2015-03 (`t`) y 3 en 2015-04 (`t+1`) | 1 |
| D07 | E2 | `RA` en 2015-08 | 1 |
| D08 | E3 | Baja en 2015-08 con ZBC 02, 03, 09 y 15 (un caso por código), mora 0 | 1 en los cuatro |
| D09 | Tipado de la mora | Mora `09` en 2015-08 | 1 |
| D10 | Tipado de la mora | Mora `99` en 2015-08 | 1 |
| D11 | Normalización | Mora `3` en lugar de `03` en 2015-08 | 1 |
| D12 | Modificación | `modification_flag = Y` en 2015-06, mora máxima 2 | 0 |

### 7.2 Población

| ID | Regla | Caso | Esperado |
|---|---|---|---|
| P01 | P4 | Mora 3 en `t` | Excluida: `prior_default` |
| P02 | P4, absorbente | Mora 3 en 2012-06, al corriente desde 2012-09 | Excluida: `prior_default` |
| P03 | P4 | El caso P02 visto desde `t` = 2012-03 | Incluida, 1 |
| P04 | P5 | `XX` en `t` | Excluida: `unknown_status_at_snapshot` |
| P05 | P2 | Primer pago en 2015-04, con registros desde 2015-03 | Excluida: `before_first_payment` |
| P06 | P2, borde | Primer pago en 2015-03 | Incluida, `loan_age_months` = 1 |
| P07 | P3 | ZBC 01 en `t` | Excluida: `terminated_at_snapshot` |
| P08 | P1 | Baja en 2014-12 | Sin fila candidata en `t` |
| P09 | Mora leve | Mora 2 en `t`, después 0 | Incluida, 0 |
| P10 | P6 | Préstamo HARP con `exclude_harp` falso y verdadero | Incluida; excluida: `harp_excluded` |
| P11 | P6, nulo | Relief Refinance sin LTV (`is_harp` nulo), con `exclude_harp` verdadero | Incluida, 0 |
| P12 | P2 antes que P5 | Primer pago en 2015-04, registros desde 2015-03 y `XX` en 2015-03 | Excluida: `before_first_payment` |

### 7.3 Prepago

| ID | Caso | `default_12m` | `prepaid_12m` |
|---|---|---|---|
| C01 | ZBC 01 en 2015-09 | 0 | 1 |
| C02 | Mora 3 en 2015-07 y ZBC 01 en 2015-09 | 1 | 0 |
| C03 | Mora 3 y ZBC 01 en el mismo mes, 2015-09 | 1 | 0 |
| C04 | ZBC 01 en 2015-05: los meses posteriores no cuentan como desconocidos | 0 | 1 |
| C05 | ZBC 01 en 2016-04 (`t+13`) | 0 | 0 |

### 7.4 Forbearance, desastre y variantes (`t` = 2020-03)

| ID | Regla | Caso | `main` | `strict` |
|---|---|---|---|---|
| F01 | Exención | Mora 1, 2, 3, 4 de 2020-04 a 07, todos con plan `F`; después 0 | 0 | 1 |
| F02 | Fin de la ayuda | Mora 3 con `F` en 2020-06 y mora 4 sin ayuda en 2020-07 | 1 | 1 |
| F03 | `R` no exime | Mora 3 con plan `R` | 1 | 1 |
| F04 | `T` no exime | Mora 3 con plan `T` | 1 | 1 |
| F05 | Desastre | Mora 3 con `disaster_flag = Y`; después 0 | 0 | 1 |
| F06 | E2 siempre cuenta | `RA` con plan `F` | 1 | 1 |
| F07 | E3 siempre cuenta | ZBC 03 con plan `F` | 1 | 1 |
| F08 | Default previo a la ayuda | Mora 3 sin ayuda en 2020-06 y plan `F` desde 2020-07 | 1 | 1 |
| F09 | Población | F01 visto desde `t` = 2020-06 (mora 3 con `F`) | Incluida, 0, `in_forbearance` verdadero | Excluida: `prior_default` |
| F10 | Antes de 2014 | Mora 3 en 2009-06, primer pago 2005-01, `t` = 2009-03 | 1 | 1, misma fila |

### 7.5 Salidas ambiguas y meses desconocidos

| ID | Regla | Caso | Esperado |
|---|---|---|---|
| A01 | R2 | ZBC 96 en 2015-09 | Excluida: `ambiguous_exit` |
| A02 | R2 | ZBC 16 en 2015-09 | Excluida: `ambiguous_exit` |
| A03 | R2 | Último registro en 2015-09, sin código | Excluida: `ambiguous_exit` |
| A04 | R2 frente a R3 | Último registro en 2016-02, sin código (falta un solo mes) | Excluida: `ambiguous_exit` |
| A05 | R1 antes que R2 | Mora 3 en 2015-07 y ZBC 96 en 2015-09 | 1 |
| A06 | R1, mismo mes | Mora 3 y ZBC 96 en 2015-09 | 1 |
| A07 | Solo esa fila | A01 visto desde `t` = 2014-06 (ventana hasta 2015-06) | Incluida, 0 |
| A08 | R3, borde | 2 meses `XX` | 0 |
| A09 | R3 | 3 meses `XX` | Excluida: `too_many_unknown_months` |
| A10 | R1 antes que R3 | 3 meses `XX` y mora 3 en otro mes | 1 |
| A11 | Hueco | Sin registro 2 meses y después reaparece al corriente | 0 |
| A12 | Hueco | Sin registro 3 meses y después reaparece al corriente | Excluida: `too_many_unknown_months` |
| A13 | Suma | 2 meses `XX` y 1 mes sin registro | Excluida: `too_many_unknown_months` |
| A14 | Desaparición, borde | Último registro en 2016-03 (`t+12`), sin código | Incluida, 0 |
| A15 | R2 antes que R3 | 3 meses `XX` desde 2015-05 y ZBC 96 en 2015-09 | Excluida: `ambiguous_exit` |

P12 es el patrón real de los vintages 2024-2025 (decisión 17 del registro): el mes previo al primer pago llega como `XX`.

### 7.6 Fechas y censura

| ID | Caso | Esperado |
|---|---|---|
| S01 | `quarterly` en 2015 | 4 fechas: marzo, junio, septiembre y diciembre |
| S02 | `monthly` en 2015 | 12 fechas |
| S03 | `t` = 2025-06 con fin de datos 2026-06 | La fecha existe |
| S04 | `t` = 2025-09, con mora 3 en 2025-12 | La fecha no existe, pese al default observado |
| S05 | `prior_default_policy: cure` | Error al validar la configuración |
| S06 | `horizon_months: 24` | Error al validar la configuración |

S05 y S06 están en `tests/test_config.py`: son errores de la configuración, que se valida al arrancar.

### 7.7 Variables (`tests/test_target.py`)

| ID | Caso | Esperado |
|---|---|---|
| V01 | Sin fuga: cambiar todos los datos posteriores a `t` | Solo pueden cambiar las columnas de resultados y que la fila siga o no incluida |
| V02 | Mora 2 en `t-11` | `max_delinquency_12m` = 2 |
| V03 | Mora 2 en `t-12` y 0 después | `max_delinquency_12m` = 0 |
| V04 | Mora 1 en tres meses de los últimos 12 | `months_delinquent_12m` = 3 |
| V05 | Primer registro en `t-4`, todos conocidos | `months_observed_12m` = 5 |
| V06 | Modificación en 2013 con `loan_age_reported` reiniciado | `loan_age_months` en `t` = 63 |
| V07 | Relief Refinance `Y` con LTV 80, 81 y nulo | `is_harp` falso, verdadero y `NULL` |
| V08 | Relief Refinance `N` con LTV 95 | `is_harp` falso |
| V09 | `t` = 2013-12 y `t` = 2014-03 | `in_forbearance` e `is_disaster_delinquency` son `NULL`; después, falsos |
| V10 | `modification_flag` vacío, `Y` y `P` en `t` | `is_modified` falso, verdadero y verdadero |
| V11 | Registros desde 2015-03, primer pago en 2015-04, `t` = 2015-06 | `months_observed_12m` = 3 |

En V01, los motivos de exclusión de la población (P2-P6) tampoco pueden cambiar, porque dependen solo de datos hasta `t`;
solo pueden cambiar R2 y R3.

### 7.8 Ingesta y calidad (`tests/test_ingest.py`, `tests/test_quality.py`, `tests/test_quality_report.py`)

| ID | Caso | Esperado |
|---|---|---|
| I01 | FICO 9999, DTI 999, ELTV 999, mora `XX` | `NULL` en interim; el texto raw no cambia |
| I02 | Mora `09` y `99`; seguro hipotecario 0 | Se conservan 9, 99 y 0 |
| I03 | `zip3` = `006` | Se conserva como texto `006` |
| I04 | `202506` en una fecha | `2025-06-01` |
| I05 | Pérdidas y UPB | Presentes en interim con su signo original |
| I06 | Línea con 34 columnas en rendimiento | Error Q1 |
| I07 | (`loan_id`, `period`) duplicado | Error Q5 |
| I08 | Rendimiento sin originación | Error Q6 |
| I09 | ZBC `42` | Error Q7 |
| I10 | 20 % de FICO nulo | Aviso W1 y el proceso continúa |
| I11 | 50 % de DTI nulo, todo en Relief Refinance con LTV 95 u 80 | Sin aviso W1 |
| I12 | 50 % de DTI nulo con indicador `N` o vacío y LTV 95 | Aviso W1 |
| I13 | 3 FICO nulos de 30 préstamos en el informe | Nulos `<10`, informados `*`; con 10 nulos se publican |
| I14 | 1 y 2 préstamos con huecos de 100 | Recuento `<10` en ambos; W4 avisa solo con 2 |
| I15 | Informe con todos los defectos, incluidos `loan_id` anómalos | Ningún `loan_id` en los ficheros ni en la terminal |
| I16 | Un defecto W2-W9 por vintage o año | Avisa solo el ámbito defectuoso |
| I17 | W10: ELTV en 04/2017 o más tarde; desastre en 2014-06 o en 2013; datos que empiezan después | OK, aviso; OK, aviso; no evaluable |
| I18 | `XX` en el mes anterior al primer pago y `XX` posterior | Estructural y real en la cobertura; W5 cuenta solo el segundo |
| I19 | W9 con 0,05 % y con más del 0,05 % del vintage | Sin aviso y con aviso |

### 7.9 Propiedades de la tabla completa

| ID | Propiedad |
|---|---|
| G01 | La clave (`loan_id`, `snapshot_date`) es única |
| G02 | Cada préstamo tiene target 1 en 4 snapshots trimestrales como máximo |
| G03 | El embudo cuadra en cada fecha y variante |
| G04 | Se cumplen las propiedades entre `main` y `strict` de §4.5 |
| G05 | Dos ejecuciones con la misma configuración producen la misma tabla |
| G06 | Ningún `loan_id` en `reports/target/` ni en la terminal |

### 7.10 EDA (`tests/test_eda.py`)

Entradas sintéticas mínimas: Parquet de processed e interim con solo las columnas que lee el EDA.

| ID | Caso | Esperado |
|---|---|---|
| E01 | 60 filas por fecha; en 2020, 30 defaults en main y 40 en strict | Tasas 50 % y 66,7 %, por fecha y variante |
| E02 | 5 defaults de 100; 95 de 100; 5 filas; 40 defaults de 4 préstamos | Tasa oculta (`<10`) y `NaN` en la figura; se cuentan préstamos, no filas |
| E03 | DTI nulo con Relief Refinance `Y`, `N` y vacío | `Nulo estructural (Relief Refinance)`, `Nulo`, `Nulo` |
| E04 | FICO 619/620/780, LTV 80/81/96, DTI 43/44 | Tramo correcto en cada borde |
| E05 | `loan_age_months` 12 y 13 | Años de antigüedad 0 y 1 |
| E06 | 3 vintages ≥ 5 %; 4; uno de 4,9 % | Sin fecha; la primera con 4; el de 4,9 % no cuenta |
| E07 | Embudo con celdas `<10` y `*` | *Ocultas* = candidatas − visibles; la celda anual se protege con `filas / fechas` préstamos |
| E08 | Diferencia main − strict por estado | −50 pp en TX 2020; oculta si alguna de las dos tasas lo está |
| E09 | Ejecución completa, dos veces | 7 PNG, las tablas CSV y `eda_report.md`; ningún `loan_id`; ficheros idénticos |
| E10 | Falta la tabla de una variante | Código 2 y nada escrito |

### 7.11 La Fase 1 está terminada cuando

1. Pasan todos los tests anteriores y `ruff` no da errores.
2. La ingesta completa de `vintages_full` termina sin errores Q1-Q9.
3. Existen las tablas `main` y `strict`, con su embudo de exclusiones.
4. El EDA ha fijado `representative_from`, ha medido el efecto de salir del forbearance y ha comparado la
   tasa de default trimestral de ambas variantes.
5. Los umbrales de los avisos se han revisado con los datos reales.
6. El repositorio no contiene ningún dato de Freddie Mac.
7. Existe un workflow de CI que ejecuta la suite completa y `ruff` en cada push.

## 8. EDA

`uv run python -m mortgage_stress_test.data.eda` lee las tablas de las dos variantes (`data/processed`), la capa
interim (solo para la composición de la cartera) y `reports/target/funnel_{v}.csv`, y escribe en `reports/eda/`
figuras PNG, sus tablas CSV y `eda_report.md`. Opciones: `--config`, `--interim-dir`, `--processed-dir`,
`--target-report-dir`, `--output-dir` y `--state-years` (por defecto 2017 y 2020). Devuelve 0 si escribe el informe y
2 si falta una entrada. Solo lee datos: nunca modifica configs/.

### 8.1 Figuras

| Fig. | Fichero | Contenido | Fuente |
|---|---|---|---|
| a | `default_rate_by_snapshot.png` | Tasa de `default_12m` por `snapshot_date`, main y strict | processed |
| b | `prepaid_rate_by_snapshot.png` | Tasa de `prepaid_12m` por `snapshot_date` | processed |
| c | `seasoning_curves.png` | Tasa por año de antigüedad, `(loan_age_months − 1) // 12`, en 5 grupos de vintage | processed, main |
| d | `portfolio_composition.png` | Cuota de cada grupo de vintage en la cartera viva y nº de vintages ≥ 5 % | interim |
| e | `default_rate_by_bucket.png` | Tasa por tramos de FICO, LTV y DTI; nulos aparte | processed, main |
| f | `main_minus_strict_by_state.png` | main − strict en puntos, por estado, snapshots de los años pedidos | processed |
| g | `exclusion_funnel_by_year.png` | % de candidatas excluidas por motivo y año | embudos publicados |

- **Cartera viva** (figura d): préstamos con registro en `t` y sin código de baja en ese mes, en cada fecha válida.
- **Tramos** (figura e): FICO < 620, 620-659, 660-699, 700-739, 740-779, ≥ 780; LTV ≤ 60, 61-70, 71-80, 81-90,
  91-95, > 95; DTI ≤ 20, 21-30, 31-36, 37-43, 44-50, > 50. El DTI nulo con `is_relief_refinance` verdadero es la
  categoría `Nulo estructural (Relief Refinance)` (§2.6); los demás nulos, `Nulo`.
- Si `representative_from` está fijado, las figuras c y e solo usan snapshots desde esa fecha; a y b la sombrean.
- El informe incluye además la tasa anual de ambas variantes y el **efecto de la exención** por año: filas que solo
  están en main y su tasa de default, filas comunes con default solo en strict, filas solo en strict y filas en
  forbearance en `t` con su tasa.
- **Filas solo en strict.** Por P1-P6 son 0 (§4.5), pero R2 y R3 se evalúan en la ventana y pueden diferir: con mora 3
  bajo plan `F` y después ZBC 96, `strict` marca default (R1 gana a R2) y `main` excluye la fila por `ambiguous_exit`.
  Con los datos reales son unas pocas por año desde 2019 (máximo 21 en 2020); el embudo lo confirma, porque
  `ambiguous_exit` es mayor en `main` que en `strict` desde 2018.

### 8.2 Protección de los datos

- Toda celda pasa por `disclosure` (§5.3). Una tasa se publica junto con sus filas y sus eventos: eventos y no eventos
  se protegen como una fila con `mask_row`, y si alguno queda oculto la tasa también.
- Detrás de cada recuento se cuentan **préstamos distintos**, no filas: un préstamo aparece en varios snapshots.
- **Una figura nunca muestra lo que su CSV oculta:** un valor oculto es un hueco en la línea, una barra marcada
  "oculto" o un segmento sin dibujar.
- Embudo por año (decisión 30): por fecha, lo oculto es `candidatas − celdas visibles`; cada celda anual se protege
  suponiendo `filas / fechas` préstamos, la cota inferior.
- Ni los ficheros ni la terminal contienen `loan_id`. Dos ejecuciones con las mismas entradas dan ficheros idénticos.

### 8.3 Regla de `representative_from`

El EDA sugiere la **primera fecha válida en la que al menos 4 vintages (`MIN_VINTAGES`) pesan un 5 % o más
(`MIN_SHARE`) de la cartera viva** (decisión 29). Son constantes del EDA, no parámetros. El valor sugerido se
revisa con la figura d y se copia a `snapshots.representative_from` en configs/.

**Valor fijado: `2002-03`** (EDA del 2026-12-21, vintages 1999-2025). Desde esa fecha la regla se cumple en todas
las fechas hasta el fin de datos: el número de vintages con un 5 % o más nunca baja de 4.

**Inicio de la sensibilidad (`sensitivity_from`).** La regla anterior asegura varias cohortes, no su madurez: en
2002-03 la antigüedad media (`mean_loan_age_months` de `portfolio_composition.csv`) es de 17,1 meses. Se fija
también la **primera fecha en la que la antigüedad media cambia menos de 1 mes respecto al mismo trimestre del año
anterior**: **`2013-03`** (48,3 frente a 47,6 meses). La Fase 3 estima el satélite desde `representative_from` y lo
repite desde `sensitivity_from`. Si se fija, debe ser posterior a `representative_from`, y la configuración lo
comprueba al cargar. Esa muestra excluye la crisis de 2008-2009, así que sirve como prueba de robustez y no como
estimación principal (decisión 29).
