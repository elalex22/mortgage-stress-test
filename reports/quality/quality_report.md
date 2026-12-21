# Informe de calidad de datos (Fase 1)

- **Vintages incluidos:** 1999, 2000, 2001, 2002, 2003, 2004, 2005, 2006, 2007, 2008, 2009, 2010, 2011, 2012, 2013, 2014, 2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025.
- **Fin de datos:** 2026-06.
- **Reglas:** `docs/SPEC.md`, §5.2 y §5.3. Solo contiene agregados.

**Cómo leer las celdas ocultas**

- `<10`: hay entre 1 y 9 préstamos detrás, aunque la celda cuente meses. El 0 se muestra.
- `*`: celda oculta para que no se pueda calcular por diferencia otra marcada `<10`.
- Un porcentaje hereda la marca de los recuentos con los que se calcula.

Hay 50.000 préstamos por año completo en la muestra, se originaran muchos o pocos. Los porcentajes de varios
vintages juntos no son los de la cartera real.

## Controles W2-W10

| Control | Qué mide | Estado | Ámbitos con aviso | Avisa si |
|---|---|---|---|---|
| W2 | Valores fuera de rango | OK | 0 de 135 | > 0 |
| W3 | Originación sin rendimiento | OK | 0 de 27 | > 0.5 % |
| W4 | Préstamos con huecos | OK | 0 de 27 | > 1 % |
| W5 | Estado de mora desconocido | OK | 0 de 28 | > 1 % |
| W6 | Desapariciones sin código de baja | OK | 0 de 27 | > 0.5 % |
| W7 | Registros posteriores a la baja | OK | 0 de 27 | > 0 |
| W8 | Signo de las pérdidas | OK | 0 de 3 | > 5 % |
| W9 | Vintage incoherente con loan_id | OK | 0 de 27 | > 0.05 % |
| W10 | Inicio de la cobertura | OK | 0 de 3 | anterior a 2014-01, distinto de 2017-04 |

Un aviso no detiene el proceso: señala algo que conviene revisar. Detalle: [controls.csv](controls.csv).

### Detalle de los avisos

Sin datos.

## Cobertura

Porcentaje informado **sobre lo aplicable**, es decir, sin contar los nulos estructurales: los que faltan por
diseño y no por mala calidad. Se muestra el peor grupo visible de cada campo. *Grupos ocultos* son los que
tienen alguna parte con menos de 10 préstamos; en un vintage completo suele indicar una cobertura casi total.

### Originación, por vintage

| Campo | Peor % informado | Cuándo | Grupos ocultos | Nulos estructurales |
|---|---|---|---|---|
| `classic_fico` | 98.59 | 2000 | 7 | - |
| `vantage_score` | - | - | 0 | No se informa en ningún vintage hasta 2025 |
| `orig_ltv` | 100.00 | 2001 | 16 | - |
| `orig_cltv` | 100.00 | 2001 | 17 | - |
| `orig_dti` | 96.00 | 1999 | 14 | Refinanciaciones de ayuda: el programa no informa el DTI |
| `orig_upb` | 100.00 | 1999 | 0 | - |
| `orig_interest_rate` | 100.00 | 1999 | 0 | - |
| `orig_loan_term` | 100.00 | 1999 | 0 | - |
| `first_payment_date` | 100.00 | 1999 | 0 | - |
| `mi_pct` | 100.00 | 2003 | 8 | - |
| `num_units` | 99.88 | 2012 | 5 | - |
| `num_borrowers` | 99.94 | 1999 | 2 | - |
| `first_time_homebuyer` | 99.13 | 1999 | 8 | - |
| `occupancy_status` | 100.00 | 1999 | 0 | - |
| `property_type` | 99.96 | 2001 | 1 | - |
| `loan_purpose` | 100.00 | 2000 | 1 | - |
| `channel` | 99.96 | 2000 | 4 | - |
| `property_state` | 100.00 | 1999 | 0 | - |
| `msa` | 44.36 | 2003 | 0 | - |
| `zip3` | 99.81 | 2000 | 5 | - |
| `relief_refinance_indicator` | 100.00 | 1999 | 0 | - |
| `property_valuation_method` | 0.89 | 2017 | 0 | Solo se informa desde 2017 |

`first_time_homebuyer` y `msa` usan el mismo valor para "no aplicable" y "no disponible". No se pueden
separar, así que sus nulos figuran como reales.

Datos: [coverage_origination.csv](coverage_origination.csv).

### Rendimiento, por año natural

| Campo | Peor % informado | Cuándo | Grupos ocultos | Nulos estructurales |
|---|---|---|---|---|
| `current_upb` | 100.00 | 1999 | 0 | - |
| `delinquency_code` | 100.00 | 1999 | 0 | Mes anterior al primer pago: desde 10/2025 llega como XX |
| `remaining_months` | 100.00 | 1999 | 16 | - |
| `current_interest_rate` | 100.00 | 1999 | 0 | - |
| `ddlpi` | 0.01 | 1999 | 0 | - |
| `eltv` | 84.21 | 2018 | 0 | Solo se informa desde 04/2017 |
| `assistance_plan` | 100.00 | 2014 | 0 | Antes de 2014 no se informa; después, vacío significa que no hay |
| `disaster_flag` | 100.00 | 2014 | 0 | Antes de 2014 no se informa; después, vacío significa que no hay |
| `zero_balance_date` | 100.00 | 1999 | 0 | Solo aplica a bajas |
| `zero_balance_removal_upb` | 100.00 | 1999 | 0 | Solo aplica a bajas |
| `net_sales_proceeds` | 39.00 | 2026 | 8 | Solo aplica a bajas con código 02, 03, 09 o 15 |
| `mi_recoveries` | 39.00 | 2026 | 8 | Solo aplica a bajas con código 02, 03, 09 o 15 |
| `non_mi_recoveries` | 39.00 | 2026 | 8 | Solo aplica a bajas con código 02, 03, 09 o 15 |
| `total_expenses` | 39.00 | 2026 | 8 | Solo aplica a bajas con código 02, 03, 09 o 15 |
| `actual_loss` | 70.37 | 2001 | 9 | Solo aplica a bajas con código 02, 03, 09 o 15, y falta en los tres últimos meses de datos |

Datos: [coverage_performance.csv](coverage_performance.csv).

## Mora por año

Meses-préstamo por código. `03+` reúne de 3 a 99 meses; `XX` incluye el código vacío y los meses anteriores al primer pago, que la cobertura separa como estructurales. Datos: [delinquency_by_year.csv](delinquency_by_year.csv).

| Año | Meses | n_00 | n_01 | n_02 | n_03+ | n_RA | n_XX | pct_00 | pct_01 | pct_02 | pct_03+ | pct_RA | pct_XX |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1999 | 233.486 | 231.962 | 1.382 | 111 | 31 | 0 | 0 | 99.35 | 0.59 | 0.05 | 0.01 | 0.00 | 0.00 |
| 2000 | 780.781 | 772.016 | 7.072 | 979 | 670 | 44 | 0 | 98.88 | 0.91 | 0.13 | 0.09 | 0.01 | 0.00 |
| 2001 | 1.228.105 | 1.204.978 | 16.142 | 3.269 | 3.325 | 391 | 0 | 98.12 | 1.31 | 0.27 | 0.27 | 0.03 | 0.00 |
| 2002 | 1.424.643 | 1.393.873 | 19.697 | 4.435 | 5.606 | 1.032 | 0 | 97.84 | 1.38 | 0.31 | 0.39 | 0.07 | 0.00 |
| 2003 | 1.350.409 | 1.316.061 | 20.143 | 4.996 | 7.661 | 1.548 | 0 | 97.46 | 1.49 | 0.37 | 0.57 | 0.11 | 0.00 |
| 2004 | 1.459.122 | 1.428.382 | 17.992 | 4.053 | 6.784 | 1.911 | 0 | 97.89 | 1.23 | 0.28 | 0.46 | 0.13 | 0.00 |
| 2005 | 1.782.314 | 1.750.348 | 19.422 | 4.429 | 6.492 | 1.623 | 0 | 98.21 | 1.09 | 0.25 | 0.36 | 0.09 | 0.00 |
| 2006 | 2.129.557 | 2.093.440 | 22.737 | 4.712 | 7.202 | 1.466 | 0 | 98.30 | 1.07 | 0.22 | 0.34 | 0.07 | 0.00 |
| 2007 | 2.505.082 | 2.458.622 | 29.119 | 6.619 | 8.778 | 1.944 | 0 | 98.15 | 1.16 | 0.26 | 0.35 | 0.08 | 0.00 |
| 2008 | 2.871.877 | 2.795.707 | 41.119 | 11.354 | 20.173 | 3.524 | 0 | 97.35 | 1.43 | 0.40 | 0.70 | 0.12 | 0.00 |
| 2009 | 3.050.460 | 2.901.548 | 57.428 | 21.197 | 63.584 | 6.703 | 0 | 95.12 | 1.88 | 0.69 | 2.08 | 0.22 | 0.00 |
| 2010 | 3.122.638 | 2.936.574 | 58.014 | 21.603 | 93.721 | 12.726 | 0 | 94.04 | 1.86 | 0.69 | 3.00 | 0.41 | 0.00 |
| 2011 | 3.131.426 | 2.959.142 | 53.429 | 18.597 | 86.677 | 13.581 | 0 | 94.50 | 1.71 | 0.59 | 2.77 | 0.43 | 0.00 |
| 2012 | 3.089.165 | 2.930.949 | 46.816 | 16.231 | 81.371 | 13.798 | 0 | 94.88 | 1.52 | 0.53 | 2.63 | 0.45 | 0.00 |
| 2013 | 2.928.971 | 2.795.050 | 43.072 | 14.290 | 64.681 | 11.878 | 0 | 95.43 | 1.47 | 0.49 | 2.21 | 0.41 | 0.00 |
| 2014 | 3.087.144 | 2.977.075 | 39.672 | 12.461 | 48.605 | 9.331 | 0 | 96.43 | 1.29 | 0.40 | 1.57 | 0.30 | 0.00 |
| 2015 | 3.294.688 | 3.204.615 | 37.187 | 10.896 | 36.870 | 5.120 | 0 | 97.27 | 1.13 | 0.33 | 1.12 | 0.16 | 0.00 |
| 2016 | 3.447.383 | 3.369.765 | 36.185 | 10.277 | 27.617 | 3.539 | 0 | 97.75 | 1.05 | 0.30 | 0.80 | 0.10 | 0.00 |
| 2017 | 3.566.863 | 3.491.366 | 37.938 | 10.926 | 24.006 | 2.627 | 0 | 97.88 | 1.06 | 0.31 | 0.67 | 0.07 | 0.00 |
| 2018 | 3.750.891 | 3.678.418 | 36.422 | 10.182 | 23.872 | 1.997 | 0 | 98.07 | 0.97 | 0.27 | 0.64 | 0.05 | 0.00 |
| 2019 | 3.959.334 | 3.889.285 | 39.283 | 9.829 | 19.206 | 1.731 | 0 | 98.23 | 0.99 | 0.25 | 0.49 | 0.04 | 0.00 |
| 2020 | 3.787.530 | 3.639.182 | 50.449 | 24.587 | 72.331 | 981 | 0 | 96.08 | 1.33 | 0.65 | 1.91 | 0.03 | 0.00 |
| 2021 | 3.239.819 | 3.136.621 | 25.101 | 7.452 | 70.234 | 411 | 0 | 96.81 | 0.77 | 0.23 | 2.17 | 0.01 | 0.00 |
| 2022 | 3.169.965 | 3.109.081 | 26.112 | 6.223 | 28.092 | 457 | 0 | 98.08 | 0.82 | 0.20 | 0.89 | 0.01 | 0.00 |
| 2023 | 3.499.356 | 3.440.416 | 30.989 | 7.447 | 19.855 | 649 | 0 | 98.32 | 0.89 | 0.21 | 0.57 | 0.02 | 0.00 |
| 2024 | 3.854.996 | 3.786.948 | 38.209 | 9.455 | 19.684 | 700 | 0 | 98.23 | 0.99 | 0.25 | 0.51 | 0.02 | 0.00 |
| 2025 | 4.127.543 | 4.040.831 | 40.946 | 10.804 | 23.807 | 865 | 10.290 | 97.90 | 0.99 | 0.26 | 0.58 | 0.02 | 0.25 |
| 2026 | 2.065.602 | 2.021.345 | 21.560 | 5.634 | 13.371 | 452 | 3.240 | 97.86 | 1.04 | 0.27 | 0.65 | 0.02 | 0.16 |

## Bajas por año

Préstamos por Zero Balance Code, según el año de la baja. Datos: [zero_balance_by_year.csv](zero_balance_by_year.csv).

| Año de baja | Bajas | n_01 | n_02 | n_03 | n_09 | n_15 | n_16 | n_96 | pct_01 | pct_02 | pct_03 | pct_09 | pct_15 | pct_16 | pct_96 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1999 | 573 | 563 | 0 | 0 | 0 | 0 | 0 | 10 | 98.25 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.75 |
| 2000 | 3.314 | 3.271 | \<10 | \<10 | \<10 | 0 | 0 | \* | 98.70 | \<10 | \<10 | \<10 | 0.00 | 0.00 | \* |
| 2001 | 32.259 | 32.114 | \* | \<10 | 36 | 0 | 0 | 91 | 99.55 | \* | \<10 | 0.11 | 0.00 | 0.00 | 0.28 |
| 2002 | 40.931 | 40.636 | 22 | 12 | 117 | 0 | 0 | 144 | 99.28 | 0.05 | 0.03 | 0.29 | 0.00 | 0.00 | 0.35 |
| 2003 | 59.463 | 59.006 | 41 | 24 | 215 | 0 | 0 | 177 | 99.23 | 0.07 | 0.04 | 0.36 | 0.00 | 0.00 | 0.30 |
| 2004 | 24.641 | 24.171 | 36 | 20 | 276 | 0 | 0 | 138 | 98.09 | 0.15 | 0.08 | 1.12 | 0.00 | 0.00 | 0.56 |
| 2005 | 22.312 | 21.946 | 43 | 15 | 237 | 0 | 0 | 71 | 98.36 | 0.19 | 0.07 | 1.06 | 0.00 | 0.00 | 0.32 |
| 2006 | 17.131 | 16.815 | 34 | 11 | 206 | 0 | 0 | 65 | 98.16 | 0.20 | 0.06 | 1.20 | 0.00 | 0.00 | 0.38 |
| 2007 | 18.722 | 18.430 | 38 | 17 | 204 | 0 | 0 | 33 | 98.44 | 0.20 | 0.09 | 1.09 | 0.00 | 0.00 | 0.18 |
| 2008 | 22.849 | 22.198 | 34 | 77 | 379 | 0 | 0 | 161 | 97.15 | 0.15 | 0.34 | 1.66 | 0.00 | 0.00 | 0.70 |
| 2009 | 50.591 | 49.180 | 111 | 297 | 807 | 0 | 0 | 196 | 97.21 | 0.22 | 0.59 | 1.60 | 0.00 | 0.00 | 0.39 |
| 2010 | 49.802 | 47.189 | 226 | 628 | 1.404 | 0 | 0 | 355 | 94.75 | 0.45 | 1.26 | 2.82 | 0.00 | 0.00 | 0.71 |
| 2011 | 43.234 | 40.041 | 340 | 807 | 1.711 | 0 | 0 | 335 | 92.61 | 0.79 | 1.87 | 3.96 | 0.00 | 0.00 | 0.77 |
| 2012 | 63.115 | 59.741 | 414 | 984 | 1.667 | 0 | 0 | 309 | 94.65 | 0.66 | 1.56 | 2.64 | 0.00 | 0.00 | 0.49 |
| 2013 | 50.023 | 47.510 | 212 | 732 | 1.320 | 0 | 0 | 249 | 94.98 | 0.42 | 1.46 | 2.64 | 0.00 | 0.00 | 0.50 |
| 2014 | 28.716 | 26.671 | 348 | 308 | 1.154 | 68 | 0 | 167 | 92.88 | 1.21 | 1.07 | 4.02 | 0.24 | 0.00 | 0.58 |
| 2015 | 36.430 | 34.855 | 408 | 201 | 580 | 291 | 0 | 95 | 95.68 | 1.12 | 0.55 | 1.59 | 0.80 | 0.00 | 0.26 |
| 2016 | 42.411 | 41.100 | 279 | 173 | 425 | 280 | 98 | 56 | 96.91 | 0.66 | 0.41 | 1.00 | 0.66 | 0.23 | 0.13 |
| 2017 | 35.312 | 34.064 | 184 | 101 | 298 | 60 | 517 | 88 | 96.47 | 0.52 | 0.29 | 0.84 | 0.17 | 1.46 | 0.25 |
| 2018 | 31.841 | 30.202 | 130 | 45 | 218 | 101 | 1.064 | 81 | 94.85 | 0.41 | 0.14 | 0.68 | 0.32 | 3.34 | 0.25 |
| 2019 | 46.351 | 44.400 | 111 | 36 | 220 | 36 | 1.433 | 115 | 95.79 | 0.24 | 0.08 | 0.47 | 0.08 | 3.09 | 0.25 |
| 2020 | 92.287 | 90.703 | 50 | 26 | 137 | 110 | 1.134 | 127 | 98.28 | 0.05 | 0.03 | 0.15 | 0.12 | 1.23 | 0.14 |
| 2021 | 79.635 | 78.554 | 33 | 13 | 44 | 153 | 721 | 117 | 98.64 | 0.04 | 0.02 | 0.06 | 0.19 | 0.91 | 0.15 |
| 2022 | 30.303 | 29.746 | 60 | \* | 30 | \<10 | 287 | 168 | 98.16 | 0.20 | \* | 0.10 | \<10 | 0.95 | 0.55 |
| 2023 | 19.104 | 18.525 | 80 | \<10 | \* | 78 | 125 | 246 | 96.97 | 0.42 | \<10 | \* | 0.41 | 0.65 | 1.29 |
| 2024 | 24.180 | 23.537 | 65 | 10 | 57 | 32 | 262 | 217 | 97.34 | 0.27 | 0.04 | 0.24 | 0.13 | 1.08 | 0.90 |
| 2025 | 31.654 | 30.899 | 61 | 21 | 75 | 82 | 284 | 232 | 97.61 | 0.19 | 0.07 | 0.24 | 0.26 | 0.90 | 0.73 |
| 2026 | 19.252 | 19.086 | \* | \<10 | 52 | 0 | 0 | 67 | 99.14 | \* | \<10 | 0.27 | 0.00 | 0.00 | 0.35 |

## Meses desconocidos por vintage

`XX` es un registro sin estado de mora posterior al primer pago: los anteriores son estructurales y no cuentan. Un mes sin registro es un hueco entre el primero y el último. Datos: [unknown_months_by_vintage.csv](unknown_months_by_vintage.csv).

| Vintage | Registros | Meses XX | % XX | Meses sin registro | % sin registro |
|---|---|---|---|---|---|
| 1999 | 2.503.826 | 0 | 0.00 | \<10 | \<10 |
| 2000 | 1.443.310 | 0 | 0.00 | 115 | 0.01 |
| 2001 | 1.977.801 | 0 | 0.00 | 68 | 0.00 |
| 2002 | 2.497.266 | 0 | 0.00 | \<10 | \<10 |
| 2003 | 4.080.343 | 0 | 0.00 | \<10 | \<10 |
| 2004 | 3.988.198 | 0 | 0.00 | 162 | 0.00 |
| 2005 | 3.880.689 | 0 | 0.00 | 196 | 0.01 |
| 2006 | 3.206.738 | 0 | 0.00 | 152 | 0.00 |
| 2007 | 3.015.985 | 0 | 0.00 | 254 | 0.01 |
| 2008 | 2.459.814 | 0 | 0.00 | 39 | 0.00 |
| 2009 | 3.166.993 | 0 | 0.00 | \<10 | \<10 |
| 2010 | 3.455.416 | 0 | 0.00 | \<10 | \<10 |
| 2011 | 3.645.574 | 0 | 0.00 | \<10 | \<10 |
| 2012 | 4.538.907 | 0 | 0.00 | 0 | 0.00 |
| 2013 | 4.228.916 | 0 | 0.00 | 0 | 0.00 |
| 2014 | 3.420.282 | 0 | 0.00 | 0 | 0.00 |
| 2015 | 3.501.425 | 0 | 0.00 | \<10 | \<10 |
| 2016 | 3.421.458 | 0 | 0.00 | 0 | 0.00 |
| 2017 | 2.837.053 | 0 | 0.00 | \<10 | \<10 |
| 2018 | 2.089.132 | 0 | 0.00 | 0 | 0.00 |
| 2019 | 1.977.122 | 0 | 0.00 | 0 | 0.00 |
| 2020 | 2.611.030 | 0 | 0.00 | 0 | 0.00 |
| 2021 | 2.657.066 | 0 | 0.00 | 0 | 0.00 |
| 2022 | 2.151.863 | 0 | 0.00 | 0 | 0.00 |
| 2023 | 1.567.055 | 0 | 0.00 | 0 | 0.00 |
| 2024 | 1.074.005 | 0 | 0.00 | 0 | 0.00 |
| 2025 | 541.883 | 0 | 0.00 | 0 | 0.00 |

## Meses desconocidos por año

Los mismos meses, según el año natural en que ocurren. Datos: [unknown_months_by_year.csv](unknown_months_by_year.csv).

| Año | Registros | Meses XX | % XX | Meses sin registro | % sin registro |
|---|---|---|---|---|---|
| 1999 | 233.486 | 0 | 0.00 | 0 | 0.00 |
| 2000 | 780.781 | 0 | 0.00 | 26 | 0.00 |
| 2001 | 1.228.105 | 0 | 0.00 | \<10 | \<10 |
| 2002 | 1.424.643 | 0 | 0.00 | 25 | 0.00 |
| 2003 | 1.350.409 | 0 | 0.00 | 36 | 0.00 |
| 2004 | 1.459.122 | 0 | 0.00 | \<10 | \<10 |
| 2005 | 1.782.314 | 0 | 0.00 | 0 | 0.00 |
| 2006 | 2.129.557 | 0 | 0.00 | 0 | 0.00 |
| 2007 | 2.505.082 | 0 | 0.00 | \<10 | \<10 |
| 2008 | 2.871.877 | 0 | 0.00 | 34 | 0.00 |
| 2009 | 3.050.460 | 0 | 0.00 | 103 | 0.00 |
| 2010 | 3.122.638 | 0 | 0.00 | 159 | 0.01 |
| 2011 | 3.131.426 | 0 | 0.00 | 100 | 0.00 |
| 2012 | 3.089.165 | 0 | 0.00 | 82 | 0.00 |
| 2013 | 2.928.971 | 0 | 0.00 | 95 | 0.00 |
| 2014 | 3.087.144 | 0 | 0.00 | 120 | 0.00 |
| 2015 | 3.294.688 | 0 | 0.00 | 80 | 0.00 |
| 2016 | 3.447.383 | 0 | 0.00 | 73 | 0.00 |
| 2017 | 3.566.863 | 0 | 0.00 | \<10 | \<10 |
| 2018 | 3.750.891 | 0 | 0.00 | \<10 | \<10 |
| 2019 | 3.959.334 | 0 | 0.00 | \<10 | \<10 |
| 2020 | 3.787.530 | 0 | 0.00 | \<10 | \<10 |
| 2021 | 3.239.819 | 0 | 0.00 | \<10 | \<10 |
| 2022 | 3.169.965 | 0 | 0.00 | \<10 | \<10 |
| 2023 | 3.499.356 | 0 | 0.00 | \<10 | \<10 |
| 2024 | 3.854.996 | 0 | 0.00 | 0 | 0.00 |
| 2025 | 4.127.543 | 0 | 0.00 | 0 | 0.00 |
| 2026 | 2.065.602 | 0 | 0.00 | 0 | 0.00 |

## Signo de las pérdidas

Desde la Release 47, las recuperaciones son negativas y los gastos y pérdidas, positivos. Datos: [loss_signs_by_year.csv](loss_signs_by_year.csv).

| Año de baja | Campo | Signo esperado | Total | Negativos | Ceros | Positivos | Nulos |
|---|---|---|---|---|---|---|---|
| 2000 | net_sales_proceeds | negative | \<10 | \<10 | 0 | 0 | \<10 |
| 2000 | mi_recoveries | negative | \<10 | \<10 | \<10 | 0 | \<10 |
| 2000 | non_mi_recoveries | negative | \<10 | \<10 | 0 | 0 | \<10 |
| 2000 | total_expenses | positive | \<10 | 0 | 0 | \<10 | \<10 |
| 2000 | actual_loss | any | \<10 | \<10 | 0 | \<10 | \<10 |
| 2001 | net_sales_proceeds | negative | 54 | 38 | 0 | 0 | 16 |
| 2001 | mi_recoveries | negative | 54 | 13 | 25 | 0 | 16 |
| 2001 | non_mi_recoveries | negative | 54 | 27 | 11 | 0 | 16 |
| 2001 | total_expenses | positive | 54 | 0 | \<10 | 36 | \* |
| 2001 | actual_loss | any | 54 | \* | \<10 | 27 | 16 |
| 2002 | net_sales_proceeds | negative | 151 | 110 | 0 | 0 | 41 |
| 2002 | mi_recoveries | negative | 151 | 57 | 53 | 0 | 41 |
| 2002 | non_mi_recoveries | negative | 151 | 86 | 24 | 0 | 41 |
| 2002 | total_expenses | positive | 151 | \<10 | \<10 | 105 | \* |
| 2002 | actual_loss | any | 151 | \* | \<10 | 74 | 41 |
| 2003 | net_sales_proceeds | negative | 280 | 215 | \<10 | 0 | \* |
| 2003 | mi_recoveries | negative | 280 | 109 | 110 | 0 | 61 |
| 2003 | non_mi_recoveries | negative | 280 | 165 | 54 | 0 | 61 |
| 2003 | total_expenses | positive | 280 | \<10 | \<10 | 208 | 61 |
| 2003 | actual_loss | any | 280 | \* | \<10 | 158 | 61 |
| 2004 | net_sales_proceeds | negative | 332 | 262 | \<10 | \<10 | \* |
| 2004 | mi_recoveries | negative | 332 | 124 | 141 | 0 | 67 |
| 2004 | non_mi_recoveries | negative | 332 | 213 | 52 | 0 | 67 |
| 2004 | total_expenses | positive | 332 | \<10 | \* | 252 | 67 |
| 2004 | actual_loss | any | 332 | 41 | 12 | 212 | 67 |
| 2005 | net_sales_proceeds | negative | 295 | 265 | \<10 | \<10 | \* |
| 2005 | mi_recoveries | negative | 295 | 117 | 154 | 0 | 24 |
| 2005 | non_mi_recoveries | negative | 295 | 213 | 57 | \<10 | \* |
| 2005 | total_expenses | positive | 295 | \<10 | \* | 256 | 24 |
| 2005 | actual_loss | any | 295 | 31 | 14 | 226 | 24 |
| 2006 | net_sales_proceeds | negative | 251 | 232 | \<10 | \<10 | \* |
| 2006 | mi_recoveries | negative | 251 | 94 | 141 | 0 | 16 |
| 2006 | non_mi_recoveries | negative | 251 | 185 | 50 | 0 | 16 |
| 2006 | total_expenses | positive | 251 | \<10 | \<10 | 225 | 16 |
| 2006 | actual_loss | any | 251 | 39 | \<10 | 191 | \* |
| 2007 | net_sales_proceeds | negative | 259 | 234 | \<10 | \<10 | \* |
| 2007 | mi_recoveries | negative | 259 | 90 | 148 | 0 | 21 |
| 2007 | non_mi_recoveries | negative | 259 | 191 | 47 | 0 | 21 |
| 2007 | total_expenses | positive | 259 | \<10 | \<10 | 230 | \* |
| 2007 | actual_loss | any | 259 | 33 | \<10 | 199 | \* |
| 2008 | net_sales_proceeds | negative | 490 | 415 | \<10 | \<10 | \* |
| 2008 | mi_recoveries | negative | 490 | 138 | 286 | 0 | 66 |
| 2008 | non_mi_recoveries | negative | 490 | 356 | 68 | 0 | 66 |
| 2008 | total_expenses | positive | 490 | \<10 | \<10 | 413 | 66 |
| 2008 | actual_loss | any | 490 | \* | \<10 | 384 | 66 |
| 2009 | net_sales_proceeds | negative | 1.215 | 1.033 | \* | \<10 | 168 |
| 2009 | mi_recoveries | negative | 1.215 | 291 | 756 | 0 | 168 |
| 2009 | non_mi_recoveries | negative | 1.215 | 865 | 182 | 0 | 168 |
| 2009 | total_expenses | positive | 1.215 | \<10 | \* | 1.034 | 168 |
| 2009 | actual_loss | any | 1.215 | \* | \<10 | 1.000 | 168 |
| 2010 | net_sales_proceeds | negative | 2.258 | 1.934 | \* | \<10 | 271 |
| 2010 | mi_recoveries | negative | 2.258 | 511 | 1.476 | 0 | 271 |
| 2010 | non_mi_recoveries | negative | 2.258 | 1.629 | 358 | 0 | 271 |
| 2010 | total_expenses | positive | 2.258 | \<10 | \* | 1.974 | 271 |
| 2010 | actual_loss | any | 2.258 | \* | \<10 | 1.923 | 271 |
| 2011 | net_sales_proceeds | negative | 2.858 | 2.608 | \* | \<10 | 209 |
| 2011 | mi_recoveries | negative | 2.858 | 652 | 1.997 | 0 | 209 |
| 2011 | non_mi_recoveries | negative | 2.858 | 2.322 | 327 | 0 | 209 |
| 2011 | total_expenses | positive | 2.858 | \<10 | \* | 2.634 | 209 |
| 2011 | actual_loss | any | 2.858 | 35 | 10 | 2.604 | 209 |
| 2012 | net_sales_proceeds | negative | 3.065 | 2.817 | \* | \<10 | 208 |
| 2012 | mi_recoveries | negative | 3.065 | 724 | 2.133 | 0 | 208 |
| 2012 | non_mi_recoveries | negative | 3.065 | 2.519 | 338 | 0 | 208 |
| 2012 | total_expenses | positive | 3.065 | \<10 | \<10 | 2.847 | 208 |
| 2012 | actual_loss | any | 3.065 | \* | \<10 | 2.811 | 208 |
| 2013 | net_sales_proceeds | negative | 2.264 | 2.120 | 11 | 11 | 122 |
| 2013 | mi_recoveries | negative | 2.264 | 550 | 1.592 | 0 | 122 |
| 2013 | non_mi_recoveries | negative | 2.264 | 1.887 | 253 | \<10 | \* |
| 2013 | total_expenses | positive | 2.264 | \<10 | \* | 2.126 | 122 |
| 2013 | actual_loss | any | 2.264 | 51 | 10 | 2.081 | 122 |
| 2014 | net_sales_proceeds | negative | 1.878 | 1.742 | \* | \<10 | 117 |
| 2014 | mi_recoveries | negative | 1.878 | 381 | 1.380 | 0 | 117 |
| 2014 | non_mi_recoveries | negative | 1.878 | 1.542 | 212 | \<10 | \* |
| 2014 | total_expenses | positive | 1.878 | \* | \<10 | 1.750 | 117 |
| 2014 | actual_loss | any | 1.878 | 36 | 0 | 1.725 | 117 |
| 2015 | net_sales_proceeds | negative | 1.480 | 1.439 | \* | \<10 | 25 |
| 2015 | mi_recoveries | negative | 1.480 | 267 | 1.188 | 0 | 25 |
| 2015 | non_mi_recoveries | negative | 1.480 | 1.188 | 264 | \<10 | \* |
| 2015 | total_expenses | positive | 1.480 | \<10 | 0 | 1.453 | \* |
| 2015 | actual_loss | any | 1.480 | 27 | 0 | 1.428 | 25 |
| 2016 | net_sales_proceeds | negative | 1.157 | 1.118 | 19 | \<10 | \* |
| 2016 | mi_recoveries | negative | 1.157 | 210 | 934 | 0 | 13 |
| 2016 | non_mi_recoveries | negative | 1.157 | 856 | 288 | 0 | 13 |
| 2016 | total_expenses | positive | 1.157 | 13 | 20 | 1.111 | 13 |
| 2016 | actual_loss | any | 1.157 | 20 | 0 | 1.124 | 13 |
| 2017 | net_sales_proceeds | negative | 643 | \* | \<10 | \<10 | 0 |
| 2017 | mi_recoveries | negative | 643 | 141 | 502 | 0 | 0 |
| 2017 | non_mi_recoveries | negative | 643 | 553 | 90 | 0 | 0 |
| 2017 | total_expenses | positive | 643 | \<10 | \<10 | \* | 0 |
| 2017 | actual_loss | any | 643 | 20 | 0 | 623 | 0 |
| 2018 | net_sales_proceeds | negative | 494 | \* | \<10 | \<10 | \<10 |
| 2018 | mi_recoveries | negative | 494 | \* | 396 | 0 | \<10 |
| 2018 | non_mi_recoveries | negative | 494 | 351 | \* | 0 | \<10 |
| 2018 | total_expenses | positive | 494 | \<10 | 0 | \* | \<10 |
| 2018 | actual_loss | any | 494 | \* | 0 | 474 | \<10 |
| 2019 | net_sales_proceeds | negative | 403 | 391 | \<10 | 0 | \<10 |
| 2019 | mi_recoveries | negative | 403 | \* | 317 | 0 | \<10 |
| 2019 | non_mi_recoveries | negative | 403 | 295 | \* | 0 | \<10 |
| 2019 | total_expenses | positive | 403 | \<10 | \<10 | 392 | \<10 |
| 2019 | actual_loss | any | 403 | \* | 0 | 375 | \<10 |
| 2020 | net_sales_proceeds | negative | 323 | \* | \<10 | \<10 | \<10 |
| 2020 | mi_recoveries | negative | 323 | \* | 266 | 0 | \<10 |
| 2020 | non_mi_recoveries | negative | 323 | 232 | \* | \<10 | \<10 |
| 2020 | total_expenses | positive | 323 | \<10 | \<10 | \* | \<10 |
| 2020 | actual_loss | any | 323 | \* | 0 | 300 | \<10 |
| 2021 | net_sales_proceeds | negative | 243 | \* | \<10 | 0 | \<10 |
| 2021 | mi_recoveries | negative | 243 | \* | 220 | 0 | \<10 |
| 2021 | non_mi_recoveries | negative | 243 | 174 | \* | 0 | \<10 |
| 2021 | total_expenses | positive | 243 | \<10 | 0 | \* | \<10 |
| 2021 | actual_loss | any | 243 | \* | 0 | 208 | \<10 |
| 2022 | net_sales_proceeds | negative | 102 | \* | \<10 | 0 | \<10 |
| 2022 | mi_recoveries | negative | 102 | \<10 | 91 | 0 | \<10 |
| 2022 | non_mi_recoveries | negative | 102 | 73 | \* | 0 | \<10 |
| 2022 | total_expenses | positive | 102 | \<10 | \<10 | \* | \<10 |
| 2022 | actual_loss | any | 102 | \* | \<10 | 89 | \<10 |
| 2023 | net_sales_proceeds | negative | 208 | \* | \<10 | 0 | 0 |
| 2023 | mi_recoveries | negative | 208 | 24 | 184 | 0 | 0 |
| 2023 | non_mi_recoveries | negative | 208 | \* | 114 | \<10 | 0 |
| 2023 | total_expenses | positive | 208 | \<10 | 0 | \* | 0 |
| 2023 | actual_loss | any | 208 | 11 | 0 | 197 | 0 |
| 2024 | net_sales_proceeds | negative | 164 | \* | \<10 | \<10 | \<10 |
| 2024 | mi_recoveries | negative | 164 | \* | 135 | 0 | \<10 |
| 2024 | non_mi_recoveries | negative | 164 | 108 | \* | 0 | \<10 |
| 2024 | total_expenses | positive | 164 | \<10 | \<10 | \* | \<10 |
| 2024 | actual_loss | any | 164 | \* | 0 | 149 | \<10 |
| 2025 | net_sales_proceeds | negative | 239 | 226 | \<10 | \<10 | \<10 |
| 2025 | mi_recoveries | negative | 239 | \* | 169 | 0 | \<10 |
| 2025 | non_mi_recoveries | negative | 239 | 124 | \* | 0 | \<10 |
| 2025 | total_expenses | positive | 239 | \<10 | \<10 | \* | \<10 |
| 2025 | actual_loss | any | 239 | \* | 0 | 210 | \<10 |
| 2026 | net_sales_proceeds | negative | 99 | \* | \<10 | 0 | 61 |
| 2026 | mi_recoveries | negative | 99 | 18 | 20 | 0 | 61 |
| 2026 | non_mi_recoveries | negative | 99 | \* | \<10 | 0 | 61 |
| 2026 | total_expenses | positive | 99 | 0 | 0 | 38 | 61 |
| 2026 | actual_loss | any | 99 | \<10 | 0 | \* | 61 |

## Limitaciones

- La supresión protege dentro de cada fila. No descarta deducciones que combinen tablas con márgenes
  distintos, como vintage y año natural. Por eso no se publican totales generales.
- La base de W3, W4, W6 y W9 son los préstamos originados, tengan o no rendimiento.
- W10 exige que el ELTV empiece justo en la fecha esperada. Forbearance y desastre son eventos: basta con que
  no aparezcan antes, porque su primer caso depende de cuándo ocurren.
