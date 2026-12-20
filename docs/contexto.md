# Contexto del proyecto: stress test de cartera hipotecaria

## Objetivo
Responder: "si la economía empeora, ¿cuánto pierde una cartera hipotecaria?".
Cadena de modelos: modelo de PD (Fase 2) + modelo satélite macro (Fase 3) -> PD estresada
-> Monte Carlo de pérdidas con Vasicek (Fase 4) -> EL, VaR 99,9 %, expected shortfall
en escenario base y adverso (escenarios de la Fed 2026) -> informe (Fase 5).
Público objetivo: consultoras de riesgos (IFRS 9, stress testing, validación de modelos).

## Datos
- Freddie Mac Single-Family Loan-Level Dataset (SFLLD), Release 48 (oct. 2026), ficheros "sample"
  (50.000 préstamos aleatorios por año de originación). Layout Release 47+:
  31 columnas de originación y 35 de rendimiento, separador '|', sin cabecera.
- Vintages previstos: 2005-2008, 2012, 2019-2020 (cubren boom, crisis, recuperación y COVID).
- Términos de uso: prohibido redistribuir. El repositorio solo contiene código, fixtures
  sintéticos y resultados agregados.

## Alcance de la Fase 1
1. Ingesta: texto -> Parquet tipado (DuckDB), particionado por año.
2. Calidad de datos: recuentos, nulos, duplicados, huérfanos, distribuciones (solo agregados).
3. Tabla de modelización: una fila por préstamo y fecha de snapshot, con variables
   observables hasta esa fecha y el target default_12m.
4. EDA agregado y README.

## Definición de default propuesta (a confirmar en la entrevista)
default_12m = 1 si en los meses t+1...t+12 tras el snapshot ocurre cualquiera de:
- mora >= 3 meses (90+ días), o
- estado de mora 'RA' (adquisición REO), o
- Zero Balance Code en {02, 03, 09, 15}.
Población de cada snapshot: préstamos vivos ese mes, sin baja previa, sin default previo
y con estado de mora informado (distinto de 'XX').

## Decisiones abiertas (preguntar en la entrevista)
- Frecuencia de los snapshots: anual o trimestral (el satélite prefiere trimestral).
- Prepago (ZBC 01) dentro de la ventana sin default previo: ¿target 0? (convención habitual).
- Mora en forbearance (Borrower Assistance Plan = F) o por desastre: ¿excluir del default?
  En 2020 la COVID genera "defaults" espurios. Idea: definición principal + alternativa configurable.
- Préstamos HARP: ¿incluir o excluir? (configurable).
- ZBC 96 (defectos) y ventanas incompletas (censura por la derecha): excluir.
- Qué variables de comportamiento calcular en el snapshot (peor mora en 12 meses, antigüedad,
  ELTV, UPB actual, flag de modificación...).

## Requisitos que imponen las fases siguientes
- La tabla debe incluir loan_id y snapshot_date: la Fase 2 se validará con validación cruzada
  temporal de ventana expansiva (por snapshot_date), nunca con k-fold aleatorio.
- Incluir property_state: el satélite usará tasas de default por trimestre (y por estado).
- Conservar en la capa tipada los campos de pérdidas y de UPB: la LGD y la EAD de la Fase 4
  salen de ahí (recordar el cambio de signo de la Release 47).
- Poder calcular la tasa de default por periodo: en la Fase 4 se estimará la correlación
  implícita en los datos y se comparará con el 15 % de Basilea.
- Parámetros (horizonte, umbral de mora, códigos de default, exclusiones, frecuencia de los
  snapshots) en configs/, no escritos en el código.