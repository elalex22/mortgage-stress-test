# Binning con WoE y filtros previos al forward

- Modo de muestreo: `full`
- Filas: snapshots del desarrollo con split `train` y target informado, por segmento.
- optbinning 1.1.0, solver `cp`. Convención: `WoE = ln(%no eventos / %eventos)`; un WoE alto es un tramo seguro (§4.2).
- Filtros (§4.4): F1 IV ≥ 0.02; F2 PSI máximo por año < 0.25 (suelo de 0.0001 en las proporciones); F3 |ρ de Spearman| ≤ 0.7, voraz: obligatorias primero y después por IV. VIF informativo (decisión 56; el límite 5.0 se aplica en el forward). Obligatorias: `ltv_indexed`. Exentas de F2 por composición de la cartera (decisión 59; su PSI se publica): `loan_age_months`, `upb_ratio`. El PSI del DTI excluye las Relief Refinance (decisión 57).

## Segmento `current`

3.547.953 filas, 234.233 préstamos y 25.300 defaults.

| Paso | Variables |
|---|---|
| Candidatas | 24 |
| Fuera por F1 (IV) | 11 |
| Fuera por F2 (PSI) | 0 |
| Fuera por F3 (correlación) | 2 |
| Al forward: obligatorias | 1 |
| Al forward: candidatas | 10 |

| variable | iv | max_psi | max_psi_year | max_abs_corr | max_corr_with | vif | status |
|---|---|---|---|---|---|---|---|
| classic_fico | 0.71 | 0.20 | 2002 | 0.14 | ltv_indexed | 1.07 | candidate |
| ltv_indexed | 0.67 | 0.15 | 2006 | - | - | 1.83 | forced |
| orig_loan_term | 0.27 | 0.10 | 2004 | 0.44 | ltv_indexed | 1.53 | candidate |
| orig_cltv | 0.26 | 0.04 | 2004 | 0.72 | ltv_indexed | - | out_F3 |
| orig_dti | 0.25 | 0.14 | 2018 | 0.17 | classic_fico | 1.08 | candidate |
| orig_ltv | 0.24 | 0.03 | 2006 | 0.74 | ltv_indexed | - | out_F3 |
| upb_ratio | 0.14 | 0.54 | 2002 | 0.54 | ltv_indexed | 1.84 | candidate |
| mi_pct | 0.09 | 0.02 | 2018 | 0.41 | ltv_indexed | 1.29 | candidate |
| num_borrowers_group | 0.09 | 0.02 | 2002 | 0.11 | orig_dti | 1.03 | candidate |
| loan_purpose | 0.06 | 0.06 | 2008 | 0.10 | classic_fico | 1.04 | candidate |
| sato | 0.06 | 0.10 | 2018 | 0.12 | ltv_indexed | 1.05 | candidate |
| channel_group | 0.05 | 0.02 | 2007 | 0.15 | loan_purpose | 1.05 | candidate |
| loan_age_months | 0.05 | 2.52 | 2002 | 0.27 | upb_ratio | 1.10 | candidate |
| property_type | 0.02 | 0.06 | 2003 | - | - | - | out_F1 |
| is_modified | 0.01 | 0.00 | 2002 | - | - | - | out_F1 |
| is_relief_refinance | 0.01 | 0.76 | 2002 | - | - | - | out_F1 |
| judicial_state | 0.01 | 0.00 | 2018 | - | - | - | out_F1 |
| first_time_homebuyer | 0.00 | 0.03 | 2018 | - | - | - | out_F1 |
| occupancy_status | 0.00 | 0.01 | 2006 | - | - | - | out_F1 |
| num_units_group | 0.00 | 0.00 | 2007 | - | - | - | out_F1 |
| delinquency_months | 0.00 | 0.00 | 2002 | - | - | - | out_F1 |
| in_forbearance_model | 0.00 | 0.00 | 2002 | - | - | - | out_F1 |
| max_delinquency_12m | 0.00 | 0.00 | 2002 | - | - | - | out_F1 |
| months_delinquent_12m | 0.00 | 0.00 | 2002 | - | - | - | out_F1 |

### Hallazgos

- upb_ratio: exenta de F2 (decisión 59); no lo pasaría: PSI máximo 0.538 en 2002 >= 0.25. Motivo: composición: el saldo amortizado sigue a la antigüedad, así que hereda el cambio de madurez de la cartera; la variable se define igual todos los años
- loan_age_months: exenta de F2 (decisión 59); no lo pasaría: PSI máximo 2.520 en 2002 >= 0.25. Motivo: composición: cartera inmadura al inicio del desarrollo (antigüedad media de 17 meses en 2002-03 frente a ~48 desde 2013); la variable se define igual todos los años
- classic_fico, tramo [696.5, 725.5), incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- orig_ltv, tramo (-inf, 41.5), incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- orig_cltv, tramo [38.5, 48.5), incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- num_units_group, tramo 2, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- property_type, tramo CP, PU, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- loan_purpose, tramo C, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- num_borrowers_group, tramo 1, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- first_time_homebuyer, tramo Y, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- channel_group, tramo retail, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- in_forbearance_model: binaria con una categoría sin los mínimos de la decisión 55; tramo único, IV 0
- property_type: categorías fusionadas por los mínimos de la decisión 55 (o por max_n_bins); grupos: CP, PU, incluye Missing | SF | CO | MH

## Segmento `delinquent`

48.293 filas, 19.155 préstamos y 15.725 defaults.

| Paso | Variables |
|---|---|
| Candidatas | 24 |
| Fuera por F1 (IV) | 14 |
| Fuera por F2 (PSI) | 0 |
| Fuera por F3 (correlación) | 2 |
| Al forward: obligatorias | 1 |
| Al forward: candidatas | 7 |

| variable | iv | max_psi | max_psi_year | max_abs_corr | max_corr_with | vif | status |
|---|---|---|---|---|---|---|---|
| delinquency_months | 0.58 | 0.03 | 2005 | 0.09 | ltv_indexed | 1.08 | candidate |
| max_delinquency_12m | 0.46 | 0.04 | 2005 | 0.72 | delinquency_months | - | out_F3 |
| ltv_indexed | 0.16 | 0.65 | 2005 | - | - | 1.64 | forced |
| months_delinquent_12m | 0.06 | 0.04 | 2002 | 0.26 | delinquency_months | 1.11 | candidate |
| loan_age_months | 0.05 | 2.93 | 2002 | 0.21 | ltv_indexed | 1.47 | candidate |
| upb_ratio | 0.05 | 0.80 | 2002 | 0.44 | ltv_indexed | 2.10 | candidate |
| orig_loan_term | 0.03 | 0.06 | 2005 | 0.45 | upb_ratio | 1.53 | candidate |
| orig_cltv | 0.03 | 0.18 | 2002 | 0.56 | ltv_indexed | 1.37 | candidate |
| orig_dti | 0.03 | 0.14 | 2018 | 0.15 | ltv_indexed | 1.04 | candidate |
| orig_ltv | 0.02 | 0.12 | 2004 | 0.94 | orig_cltv | - | out_F3 |
| loan_purpose | 0.01 | 0.06 | 2017 | - | - | - | out_F1 |
| mi_pct | 0.01 | 0.06 | 2003 | - | - | - | out_F1 |
| num_borrowers_group | 0.00 | 0.02 | 2018 | - | - | - | out_F1 |
| sato | 0.00 | 0.15 | 2018 | - | - | - | out_F1 |
| property_type | 0.00 | 0.05 | 2017 | - | - | - | out_F1 |
| in_forbearance_model | 0.00 | 0.19 | 2017 | - | - | - | out_F1 |
| first_time_homebuyer | 0.00 | 0.06 | 2018 | - | - | - | out_F1 |
| channel_group | 0.00 | 0.08 | 2017 | - | - | - | out_F1 |
| is_relief_refinance | 0.00 | 0.48 | 2002 | - | - | - | out_F1 |
| occupancy_status | 0.00 | 0.02 | 2017 | - | - | - | out_F1 |
| judicial_state | 0.00 | 0.01 | 2017 | - | - | - | out_F1 |
| is_modified | 0.00 | 0.03 | 2002 | - | - | - | out_F1 |
| num_units_group | 0.00 | 0.01 | 2006 | - | - | - | out_F1 |
| classic_fico | 0.00 | 0.05 | 2018 | - | - | - | out_F1 |

### Hallazgos

- ltv_indexed: obligatoria; no pasaría PSI máximo 0.650 >= 0.25. Se mantiene (decisión 43)
- upb_ratio: exenta de F2 (decisión 59); no lo pasaría: PSI máximo 0.796 en 2002 >= 0.25. Motivo: composición: el saldo amortizado sigue a la antigüedad, así que hereda el cambio de madurez de la cartera; la variable se define igual todos los años
- loan_age_months: exenta de F2 (decisión 59); no lo pasaría: PSI máximo 2.931 en 2002 >= 0.25. Motivo: composición: cartera inmadura al inicio del desarrollo (antigüedad media de 17 meses en 2002-03 frente a ~48 desde 2013); la variable se define igual todos los años
- classic_fico, tramo (-inf, 737.5), incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- num_units_group, tramo 2, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- num_borrowers_group, tramo 1, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- first_time_homebuyer, tramo N, incluye Missing: incluye el Missing, con menos de 50 eventos o no eventos o de 10 préstamos: fusionado con el tramo de WoE más cercano (decisión 63)
- property_type: categorías fusionadas por los mínimos de la decisión 55 (o por max_n_bins); grupos: CP, SF | PU | MH | CO
