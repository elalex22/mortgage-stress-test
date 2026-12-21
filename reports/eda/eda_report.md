# EDA agregado de la Fase 1

Generado con `uv run python -m mortgage_stress_test.data.eda`. Reglas: `docs/SPEC.md` §8.

**Cómo leer las celdas ocultas.** `<10`: hay entre 1 y 9 préstamos detrás. `*`: celda oculta para que no se
pueda calcular otra por diferencia. Una tasa hereda la marca de sus recuentos, y en las figuras es un hueco.

**La muestra no pondera por volumen** (SPEC §2.1): cada vintage aporta unos 50.000 préstamos, se originaran
muchos o pocos. Las tasas agregadas no son las de la cartera real de Freddie Mac.

## a. Tasa de default por fecha de snapshot: main frente a strict

![a](default_rate_by_snapshot.png)

- Máximo de `main`: 3,39 % en el snapshot 2009-03.
- Máximo de `strict`: 4,09 % en el snapshot 2020-03.

Antes de 2014 las dos variantes coinciden, porque la ayuda no se informa (SPEC §4.5). Tasa anual:

| Año | Filas main | Defaults main | % main | Filas strict | Defaults strict | % strict | main − strict (pp) |
|---|---|---|---|---|---|---|---|
| 1999 | 81.329 | 254 | 0.31 | 81.329 | 254 | 0.31 | 0.00 |
| 2000 | 261.469 | 1.897 | 0.73 | 261.469 | 1.897 | 0.73 | 0.00 |
| 2001 | 387.741 | 3.526 | 0.91 | 387.741 | 3.526 | 0.91 | 0.00 |
| 2002 | 446.390 | 4.138 | 0.93 | 446.390 | 4.138 | 0.93 | 0.00 |
| 2003 | 411.212 | 3.495 | 0.85 | 411.212 | 3.495 | 0.85 | 0.00 |
| 2004 | 466.545 | 3.094 | 0.66 | 466.545 | 3.094 | 0.66 | 0.00 |
| 2005 | 575.146 | 3.574 | 0.62 | 575.146 | 3.574 | 0.62 | 0.00 |
| 2006 | 693.480 | 4.498 | 0.65 | 693.480 | 4.498 | 0.65 | 0.00 |
| 2007 | 816.524 | 8.835 | 1.08 | 816.524 | 8.835 | 1.08 | 0.00 |
| 2008 | 928.713 | 23.910 | 2.57 | 928.713 | 23.910 | 2.57 | 0.00 |
| 2009 | 948.201 | 29.664 | 3.13 | 948.201 | 29.664 | 3.13 | 0.00 |
| 2010 | 953.216 | 19.991 | 2.10 | 953.216 | 19.991 | 2.10 | 0.00 |
| 2011 | 955.046 | 16.077 | 1.68 | 955.046 | 16.077 | 1.68 | 0.00 |
| 2012 | 925.546 | 11.612 | 1.25 | 925.546 | 11.612 | 1.25 | 0.00 |
| 2013 | 885.196 | 7.862 | 0.89 | 885.196 | 7.928 | 0.90 | -0.01 |
| 2014 | 955.144 | 6.165 | 0.65 | 955.077 | 6.237 | 0.65 | -0.01 |
| 2015 | 1.023.234 | 5.326 | 0.52 | 1.023.092 | 5.359 | 0.52 | -0.00 |
| 2016 | 1.073.659 | 5.194 | 0.48 | 1.073.496 | 5.605 | 0.52 | -0.04 |
| 2017 | 1.122.443 | 5.806 | 0.52 | 1.121.788 | 6.751 | 0.60 | -0.08 |
| 2018 | 1.190.329 | 4.969 | 0.42 | 1.188.666 | 4.971 | 0.42 | -0.00 |
| 2019 | 1.255.441 | 4.812 | 0.38 | 1.254.005 | 29.918 | 2.39 | -2.00 |
| 2020 | 1.169.563 | 4.979 | 0.43 | 1.142.247 | 25.042 | 2.19 | -1.77 |
| 2021 | 1.000.363 | 5.764 | 0.58 | 961.724 | 4.896 | 0.51 | 0.07 |
| 2022 | 1.011.977 | 4.728 | 0.47 | 981.900 | 4.888 | 0.50 | -0.03 |
| 2023 | 1.126.930 | 6.650 | 0.59 | 1.099.104 | 6.282 | 0.57 | 0.02 |
| 2024 | 1.239.762 | 8.242 | 0.66 | 1.214.110 | 8.404 | 0.69 | -0.03 |
| 2025 | 653.743 | 4.343 | 0.66 | 641.448 | 4.361 | 0.68 | -0.02 |

Detalle por fecha: [default_rate_by_snapshot.csv](default_rate_by_snapshot.csv).

## b. Tasa de prepago por fecha de snapshot

![b](prepaid_rate_by_snapshot.png)

- Máximo de `main`: 54,07 % en el snapshot 2002-09. El prepago compite con el default:
  un préstamo que se refinancia ya no puede impagar.

## c. Curvas de seasoning por grupo de vintage

![c](seasoning_curves.png)

Variante `main`, snapshots desde 2002-03. Cada punto es la tasa de default a 12 meses de los préstamos que tenían
esa antigüedad en el snapshot. Datos: [seasoning_curves.csv](seasoning_curves.csv).

## d. Composición de la cartera y `representative_from`

![d](portfolio_composition.png)

- **Valor sugerido: `2002-03`** (primera fecha con al menos 4 vintages que pesan un 5 % o más de la cartera viva; decisión 29).
- Valor en `configs/phase1.yaml`: `2002-03`.

Primeras fechas (todas en [portfolio_composition.csv](portfolio_composition.csv)):

| Snapshot | Préstamos vivos | Vintages | Vintages ≥ 5 % | Cuota máx. (%) | Antigüedad media (meses) | Cumple |
|---|---|---|---|---|---|---|
| 1999-03-01 | 4.354 | 1 | 1 | 100.00 | 1.00 | no |
| 1999-06-01 | 18.472 | 1 | 1 | 100.00 | 2.50 | no |
| 1999-09-01 | 29.939 | 1 | 1 | 100.00 | 4.00 | no |
| 1999-12-01 | 39.068 | 1 | 1 | 100.00 | 5.60 | no |
| 2000-03-01 | 51.026 | 2 | 2 | 87.63 | 7.00 | no |
| 2000-06-01 | 62.140 | 2 | 2 | 72.24 | 8.50 | no |
| 2000-09-01 | 74.440 | 2 | 2 | 60.71 | 10.00 | no |
| 2000-12-01 | 85.757 | 2 | 2 | 52.68 | 11.40 | no |
| 2001-03-01 | 91.844 | 3 | 3 | 47.92 | 13.10 | no |
| 2001-06-01 | 98.648 | 3 | 3 | 42.41 | 14.30 | no |
| 2001-09-01 | 106.328 | 3 | 3 | 37.51 | 15.40 | no |
| 2001-12-01 | 106.015 | 4 | 3 | 39.43 | 16.50 | no |
| 2002-03-01 | 111.180 | 4 | 4 | 41.40 | 17.10 | sí |
| 2002-06-01 | 118.053 | 4 | 4 | 38.29 | 18.10 | sí |
| 2002-09-01 | 119.177 | 4 | 4 | 35.44 | 19.00 | sí |
| 2002-12-01 | 116.245 | 4 | 4 | 35.64 | 19.20 | sí |

## e. Tasa de default por tramos de FICO, LTV y DTI

![e](default_rate_by_bucket.png)

El DTI ausente en Relief Refinance es un nulo estructural y va en su propia categoría: imputarlo con la
mediana mezclaría un programa de refinanciación con prestatarios sin dato (SPEC §2.6).

| Variable | Tramo | Filas | Defaults | % default |
|---|---|---|---|---|
| classic_fico | <620 | 411.372 | 16.968 | 4.12 |
| classic_fico | 620-659 | 1.273.255 | 40.321 | 3.17 |
| classic_fico | 660-699 | 2.883.439 | 54.176 | 1.88 |
| classic_fico | 700-739 | 4.491.003 | 46.836 | 1.04 |
| classic_fico | 740-779 | 6.308.991 | 31.014 | 0.49 |
| classic_fico | ≥780 | 6.436.897 | 14.098 | 0.22 |
| classic_fico | Nulo | 22.846 | 315 | 1.38 |
| orig_ltv | ≤60 | 5.720.474 | 25.861 | 0.45 |
| orig_ltv | 61-70 | 3.180.964 | 27.146 | 0.85 |
| orig_ltv | 71-80 | 8.108.256 | 83.172 | 1.03 |
| orig_ltv | 81-90 | 2.092.848 | 29.087 | 1.39 |
| orig_ltv | 91-95 | 1.836.795 | 24.173 | 1.32 |
| orig_ltv | >95 | 887.698 | 14.289 | 1.61 |
| orig_ltv | Nulo | 768 | 0 | 0.00 |
| orig_dti | ≤20 | 2.625.433 | 10.897 | 0.42 |
| orig_dti | 21-30 | 5.015.327 | 30.824 | 0.61 |
| orig_dti | 31-36 | 3.593.343 | 31.271 | 0.87 |
| orig_dti | 37-43 | 4.306.049 | 47.701 | 1.11 |
| orig_dti | 44-50 | 3.101.157 | 41.718 | 1.35 |
| orig_dti | >50 | 784.006 | 21.867 | 2.79 |
| orig_dti | Nulo estructural (Relief Refinance) | 2.209.838 | 16.124 | 0.73 |
| orig_dti | Nulo | 192.650 | 3.326 | 1.73 |

## f. Diferencia main − strict por estado

![f](main_minus_strict_by_state.png)

Hipótesis: en 2017 la diferencia se concentra en TX y FL (huracanes Harvey e Irma, agosto y septiembre); en
2020 es general (COVID). Una diferencia negativa significa que main conserva préstamos con forbearance que
strict ya había excluido por default previo, y que una parte de ellos acaba en default.

- 2017, mayores |diferencias|: PR (-4,22 pp), FL (-0,86 pp), TX (-0,32 pp), LA (+0,07 pp), MS (+0,05 pp).
- 2020, mayores |diferencias|: NJ (-2,74 pp), LA (-2,64 pp), NY (-2,55 pp), TX (-2,39 pp), FL (-2,39 pp).

Detalle: [main_minus_strict_by_state.csv](main_minus_strict_by_state.csv).

## Efecto de salir del forbearance (SPEC §4.7)

Comparación fila a fila de las dos tablas por año de snapshot. *Solo en main*: préstamos que strict ya daba
por impagados (mora de 90+ días con ayuda) y main mantiene; su tasa de default mide sobre todo qué ocurre al
terminar la ayuda. *Exentos*: filas comunes con default en strict y no en main. *Solo en strict*: por P1-P6
debe ser 0 (SPEC §4.5); solo aparece por R2/R3, cuando strict ve un default antes de una salida ambigua o de
meses desconocidos que en main excluyen la fila.

| Año | Solo en main | Defaults | % default | Exentos | Solo en strict | En forbearance en t | Defaults | % default |
|---|---|---|---|---|---|---|---|---|
| 1999 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2000 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2001 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2002 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2003 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2004 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2005 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2006 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2007 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2008 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2009 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2010 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2011 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2012 | 0 | 0 | - | 0 | 0 | 0 | 0 | - |
| 2013 | 0 | 0 | - | 66 | 0 | 0 | 0 | - |
| 2014 | 67 | 44 | 65.67 | 116 | 0 | 121 | 66 | 54.55 |
| 2015 | 142 | 89 | 62.68 | 122 | 0 | 153 | 106 | 69.28 |
| 2016 | 163 | 89 | 54.60 | 500 | 0 | 183 | 105 | 57.38 |
| 2017 | 655 | 264 | 40.31 | 1.209 | 0 | 1.001 | 360 | 35.96 |
| 2018 | 1.663 | 245 | 14.73 | 247 | 0 | 497 | 198 | 39.84 |
| 2019 | 1.441 | 165 | 11.45 | 25.266 | \<10 | 285 | 139 | 48.77 |
| 2020 | 27.337 | 1.897 | 6.94 | 21.939 | 21 | 33.941 | 1.995 | 5.88 |
| 2021 | 38.643 | 3.629 | 9.39 | 2.757 | \<10 | 16.556 | 2.635 | 15.92 |
| 2022 | 30.081 | 1.679 | 5.58 | 1.835 | \<10 | 2.768 | 643 | 23.23 |
| 2023 | 27.833 | 1.603 | 5.76 | 1.228 | \<10 | 1.723 | 692 | 40.16 |
| 2024 | 25.659 | 1.345 | 5.24 | 1.500 | \<10 | 1.542 | 795 | 51.56 |
| 2025 | 12.298 | 640 | 5.20 | 655 | \<10 | 775 | 401 | 51.74 |

Limitación: no se distingue si el préstamo se regulariza después con un aplazamiento del pago
(`payment_deferral_flag`); esa medida fina necesitaría seguir cada préstamo en interim y queda para la Fase 2.

## g. Embudo de exclusiones por año

![g](exclusion_funnel_by_year.png)

Se reconstruye desde los embudos publicados: por fecha, *ocultas* = candidatas − celdas visibles. Por año, cada
celda se vuelve a proteger suponiendo el mínimo de préstamos posible (un préstamo por fecha).

| variant | year | dates | unreadable_dates | candidates | before_first_payment | terminated_at_snapshot | prior_default | unknown_status_at_snapshot | harp_excluded | ambiguous_exit | too_many_unknown_months | hidden | final_rows |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main | 1999 | 4 | 0 | 92.071 | 9.241 | 122 | 0 | 0 | 0 | 0 | 0 | 1.379 | 81.329 |
| main | 2000 | 4 | 0 | 274.577 | 11.442 | 1.189 | 387 | 0 | 0 | 40 | 0 | 50 | 261.469 |
| main | 2001 | 4 | 0 | 414.735 | 12.918 | 11.892 | 2.095 | 0 | 0 | \<10 | 0 | \* | 387.741 |
| main | 2002 | 4 | 0 | 478.624 | 13.973 | 13.959 | 4.196 | 0 | 0 | 0 | 0 | 106 | 446.390 |
| main | 2003 | 4 | 0 | 446.826 | 12.096 | 17.776 | 5.679 | 0 | 0 | \<10 | 0 | \* | 411.212 |
| main | 2004 | 4 | 0 | 494.648 | 13.886 | 8.385 | 4.349 | 0 | 0 | \<10 | 0 | \* | 466.545 |
| main | 2005 | 4 | 0 | 602.913 | 14.113 | 7.600 | 5.934 | 0 | 0 | 120 | 0 | 0 | 575.146 |
| main | 2006 | 4 | 0 | 720.161 | 13.733 | 2.974 | 6.880 | 0 | 0 | 61 | 0 | 3.033 | 693.480 |
| main | 2007 | 4 | 0 | 845.190 | 13.116 | 6.204 | 9.207 | 0 | 0 | 139 | 0 | 0 | 816.524 |
| main | 2008 | 4 | 0 | 967.124 | 14.071 | 7.790 | 16.201 | 0 | 0 | 349 | 0 | 0 | 928.713 |
| main | 2009 | 4 | 0 | 1.017.170 | 15.622 | 17.376 | 35.818 | 0 | 0 | 153 | 0 | 0 | 948.201 |
| main | 2010 | 4 | 0 | 1.041.250 | 14.489 | 17.742 | 55.470 | 0 | 0 | 333 | 0 | 0 | 953.216 |
| main | 2011 | 4 | 0 | 1.045.413 | 13.548 | 14.625 | 61.807 | 0 | 0 | 387 | 0 | 0 | 955.046 |
| main | 2012 | 4 | 0 | 1.024.830 | 14.271 | 21.343 | 63.389 | 0 | 0 | 281 | 0 | 0 | 925.546 |
| main | 2013 | 4 | 0 | 975.979 | 14.692 | 15.289 | 60.559 | 0 | 0 | 243 | 0 | 0 | 885.196 |
| main | 2014 | 4 | 0 | 1.035.733 | 13.798 | 9.979 | 56.643 | 0 | 0 | 169 | 0 | 0 | 955.144 |
| main | 2015 | 4 | 0 | 1.102.859 | 14.150 | 12.972 | 52.372 | 0 | 0 | 131 | 0 | 0 | 1.023.234 |
| main | 2016 | 4 | 0 | 1.151.014 | 14.089 | 15.030 | 48.058 | 0 | 0 | 178 | 0 | 0 | 1.073.659 |
| main | 2017 | 4 | 0 | 1.193.676 | 14.596 | 11.975 | 44.277 | 0 | 0 | 385 | 0 | 0 | 1.122.443 |
| main | 2018 | 4 | 0 | 1.256.081 | 14.744 | 10.599 | 40.009 | 0 | 0 | 400 | 0 | 0 | 1.190.329 |
| main | 2019 | 4 | 0 | 1.321.479 | 14.889 | 15.783 | 34.820 | 0 | 0 | 546 | 0 | 0 | 1.255.441 |
| main | 2020 | 4 | 0 | 1.248.734 | 15.347 | 32.932 | 30.427 | 0 | 0 | 465 | 0 | 0 | 1.169.563 |
| main | 2021 | 4 | 0 | 1.070.567 | 15.990 | 27.354 | 26.479 | 0 | 0 | 381 | 0 | 0 | 1.000.363 |
| main | 2022 | 4 | 0 | 1.063.174 | 15.697 | 9.567 | 25.471 | 0 | 0 | 462 | 0 | 0 | 1.011.977 |
| main | 2023 | 4 | 0 | 1.176.646 | 16.020 | 6.541 | 26.612 | 0 | 0 | 543 | 0 | 0 | 1.126.930 |
| main | 2024 | 4 | 0 | 1.293.486 | 15.752 | 8.079 | 29.313 | 0 | 0 | 580 | 0 | 0 | 1.239.762 |
| main | 2025 | 2 | 0 | 682.429 | 7.671 | 4.572 | 16.159 | 0 | 0 | 284 | 0 | 0 | 653.743 |
| strict | 1999 | 4 | 0 | 92.071 | 9.241 | 122 | 0 | 0 | 0 | 0 | 0 | 1.379 | 81.329 |
| strict | 2000 | 4 | 0 | 274.577 | 11.442 | 1.189 | 387 | 0 | 0 | 40 | 0 | 50 | 261.469 |
| strict | 2001 | 4 | 0 | 414.735 | 12.918 | 11.892 | 2.095 | 0 | 0 | \<10 | 0 | \* | 387.741 |
| strict | 2002 | 4 | 0 | 478.624 | 13.973 | 13.959 | 4.196 | 0 | 0 | 0 | 0 | 106 | 446.390 |
| strict | 2003 | 4 | 0 | 446.826 | 12.096 | 17.776 | 5.679 | 0 | 0 | \<10 | 0 | \* | 411.212 |
| strict | 2004 | 4 | 0 | 494.648 | 13.886 | 8.385 | 4.349 | 0 | 0 | \<10 | 0 | \* | 466.545 |
| strict | 2005 | 4 | 0 | 602.913 | 14.113 | 7.600 | 5.934 | 0 | 0 | 120 | 0 | 0 | 575.146 |
| strict | 2006 | 4 | 0 | 720.161 | 13.733 | 2.974 | 6.880 | 0 | 0 | 61 | 0 | 3.033 | 693.480 |
| strict | 2007 | 4 | 0 | 845.190 | 13.116 | 6.204 | 9.207 | 0 | 0 | 139 | 0 | 0 | 816.524 |
| strict | 2008 | 4 | 0 | 967.124 | 14.071 | 7.790 | 16.201 | 0 | 0 | 349 | 0 | 0 | 928.713 |
| strict | 2009 | 4 | 0 | 1.017.170 | 15.622 | 17.376 | 35.818 | 0 | 0 | 153 | 0 | 0 | 948.201 |
| strict | 2010 | 4 | 0 | 1.041.250 | 14.489 | 17.742 | 55.470 | 0 | 0 | 333 | 0 | 0 | 953.216 |
| strict | 2011 | 4 | 0 | 1.045.413 | 13.548 | 14.625 | 61.807 | 0 | 0 | 387 | 0 | 0 | 955.046 |
| strict | 2012 | 4 | 0 | 1.024.830 | 14.271 | 21.343 | 63.389 | 0 | 0 | 281 | 0 | 0 | 925.546 |
| strict | 2013 | 4 | 0 | 975.979 | 14.692 | 15.289 | 60.559 | 0 | 0 | 243 | 0 | 0 | 885.196 |
| strict | 2014 | 4 | 0 | 1.035.733 | 13.798 | 9.979 | 56.710 | 0 | 0 | 169 | 0 | 0 | 955.077 |
| strict | 2015 | 4 | 0 | 1.102.859 | 14.150 | 12.972 | 52.514 | 0 | 0 | 131 | 0 | 0 | 1.023.092 |
| strict | 2016 | 4 | 0 | 1.151.014 | 14.089 | 15.030 | 48.221 | 0 | 0 | 178 | 0 | 0 | 1.073.496 |
| strict | 2017 | 4 | 0 | 1.193.676 | 14.596 | 11.975 | 44.932 | 0 | 0 | 385 | 0 | 0 | 1.121.788 |
| strict | 2018 | 4 | 0 | 1.256.081 | 14.744 | 10.599 | 41.696 | 0 | 0 | 376 | 0 | 0 | 1.188.666 |
| strict | 2019 | 4 | 0 | 1.321.479 | 14.889 | 15.783 | 36.382 | 0 | 0 | 420 | 0 | 0 | 1.254.005 |
| strict | 2020 | 4 | 0 | 1.248.734 | 15.347 | 32.932 | 57.852 | 0 | 0 | 356 | 0 | 0 | 1.142.247 |
| strict | 2021 | 4 | 0 | 1.070.567 | 15.990 | 27.354 | 65.211 | 0 | 0 | 288 | 0 | 0 | 961.724 |
| strict | 2022 | 4 | 0 | 1.063.174 | 15.697 | 9.567 | 55.672 | 0 | 0 | 338 | 0 | 0 | 981.900 |
| strict | 2023 | 4 | 0 | 1.176.646 | 16.020 | 6.541 | 54.593 | 0 | 0 | 388 | 0 | 0 | 1.099.104 |
| strict | 2024 | 4 | 0 | 1.293.486 | 15.752 | 8.079 | 55.141 | 0 | 0 | 404 | 0 | 0 | 1.214.110 |
| strict | 2025 | 2 | 0 | 682.429 | 7.671 | 4.572 | 28.519 | 0 | 0 | 219 | 0 | 0 | 641.448 |
