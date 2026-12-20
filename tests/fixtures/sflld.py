"""Generador de préstamos sintéticos con el formato del SFLLD.

Permite escribir un caso de docs/SPEC.md §7 como una secuencia mensual corta:

    make_loan({"2015-04": "1 2 3"})          # mora creciente desde abril; el resto, al corriente
    make_loan({"2020-04": "1F 2F 3F 4F"})    # la misma idea, con forbearance
    make_loan({"2015-09": "3Z01"})           # mora 3 y prepago en el mismo mes

Cada ficha describe un mes: `<estado>[F|R|T][D][M|P][Z<código>][*<repeticiones>]`.

    estado      0-99 (meses de mora), RA (REO), XX (no disponible) o _ (mes sin registro)
    F, R, T     plan de ayuda: forbearance, repago o periodo de prueba
    D           mora por desastre
    M, P        modificado en este mes, o en uno anterior
    Z01         baja con ese código; el préstamo no tiene más registros
    *3          repite la ficha 3 meses

Todos los valores son inventados. Ningún dato procede de Freddie Mac.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from mortgage_stress_test.data.schema import DELIMITER, ORIGINATION, PERFORMANCE, Column

Row = dict[str, str]

TERM_MONTHS = 360
UPB = "200000.00"
LOSS_ZBC = {"02", "03", "09", "15"}

_TOKEN = re.compile(
    r"(?P<status>\d{1,2}|RA|XX|_)(?P<plan>[FRT])?(?P<disaster>D)?(?P<modified>[MP])?"
    r"(?:Z(?P<zbc>\d{2}))?(?:\*(?P<times>[1-9]\d*))?"
)


@dataclass
class SyntheticLoan:
    """Valores raw (texto) de un préstamo. Un test puede modificarlos para simular ficheros defectuosos."""

    origination: Row
    performance: list[Row]


def make_loan(
    path: Mapping[str, str] | None = None,
    *,
    loan_id: str = "F10Q10000001",
    first_payment: str = "2010-01",
    first_period: str | None = None,
    last_period: str = "2026-06",
    orig: Mapping[str, str] | None = None,
    perf: Mapping[str, Mapping[str, str]] | None = None,
) -> SyntheticLoan:
    """Crea el préstamo base de SPEC §7 con los cambios indicados.

    `path` asigna a un mes inicial ("2015-04") una o más fichas, una por mes consecutivo. `first_period` es el primer
    mes con registro (por defecto, el del primer pago). Recortar `last_period` simula una desaparición sin código.
    `orig` y `perf` sustituyen valores raw exactos; `perf` va por mes.
    """
    first_payment_month = _month(first_payment)
    start = first_payment_month if first_period is None else _month(first_period)
    end = _month(last_period)
    if start > end:
        raise ValueError(f"El primer registro es posterior a {last_period}")

    tokens = _expand(path or {})
    if outside := [_label(m) for m in tokens if not start <= m <= end]:
        raise ValueError(f"Fichas fuera del periodo con registros: {outside}")
    exits = [m for m, token in tokens.items() if token["zbc"]]
    if exits:
        end = min(exits)
        if later := [_label(m) for m in tokens if m > end]:
            raise ValueError(f"Fichas posteriores a la baja de {_label(end)}: {later}")

    maturity = first_payment_month + TERM_MONTHS - 1
    rows: dict[int, Row] = {}
    for month in range(start, end + 1):
        token = tokens.get(month, {"status": "0"})
        if token["status"] != "_":
            rows[month] = _performance_row(
                loan_id, month, first_payment_month, maturity, token
            )

    for label, values in (perf or {}).items():
        if _month(label) not in rows:
            raise ValueError(f"No hay registro en {label} que modificar")
        _override(rows[_month(label)], values)

    origination = _origination_row(loan_id, first_payment_month, maturity)
    _override(origination, orig or {})
    return SyntheticLoan(origination, list(rows.values()))


def write_sample(
    directory: Path, vintage: int, loans: Iterable[SyntheticLoan]
) -> tuple[Path, Path]:
    """Escribe `sample_orig_YYYY.txt` y `sample_perf_YYYY.txt`, sin cabecera, y devuelve sus rutas."""
    loans = list(loans)
    orig_path = directory / f"sample_orig_{vintage}.txt"
    perf_path = directory / f"sample_perf_{vintage}.txt"
    _write(orig_path, ORIGINATION, [loan.origination for loan in loans])
    _write(perf_path, PERFORMANCE, [row for loan in loans for row in loan.performance])
    return orig_path, perf_path


def _month(label: str) -> int:
    """Convierte "2015-04" en un número de mes consecutivo, para poder sumar y restar meses."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", label):
        raise ValueError(f"Mes no válido: {label!r}; se espera YYYY-MM")
    return int(label[:4]) * 12 + int(label[5:]) - 1


def _label(month: int) -> str:
    return f"{month // 12:04d}-{month % 12 + 1:02d}"


def _yyyymm(month: int) -> str:
    return _label(month).replace("-", "")


def _expand(path: Mapping[str, str]) -> dict[int, dict[str, str | None]]:
    """Asigna a cada mes su ficha ya interpretada."""
    tokens: dict[int, dict[str, str | None]] = {}
    for label, text in path.items():
        month = _month(label)
        for raw in text.split():
            match = _TOKEN.fullmatch(raw)
            if match is None:
                raise ValueError(f"Ficha no válida: {raw!r}")
            token = match.groupdict()
            has_suffix = any(
                token[key] for key in ("plan", "disaster", "modified", "zbc")
            )
            if token["status"] == "_" and has_suffix:
                raise ValueError(f"Un mes sin registro no admite sufijos: {raw!r}")
            for _ in range(int(token["times"] or 1)):
                if month in tokens:
                    raise ValueError(f"Dos fichas para el mismo mes: {_label(month)}")
                if (token["plan"] or token["disaster"]) and month < _month("2014-01"):
                    raise ValueError(
                        f"{_label(month)}: la ayuda y el desastre solo se informan desde 2014-01"
                    )
                tokens[month] = token
                month += 1
    return tokens


def _origination_row(loan_id: str, first_payment: int, maturity: int) -> Row:
    row = _empty(ORIGINATION)
    row |= {
        "classic_fico": "750",
        "first_payment_date": _yyyymm(first_payment),
        "first_time_homebuyer": "N",
        "maturity_date": _yyyymm(maturity),
        "msa": "99991",
        "mi_pct": "0",
        "num_units": "1",
        "occupancy_status": "P",
        "orig_cltv": "75",
        "orig_dti": "35",
        "orig_upb": "200000",
        "orig_ltv": "75",
        "orig_interest_rate": "5.000",
        "channel": "R",
        "prepayment_penalty": "N",
        "amortization_type": "FRM",
        "property_state": "TX",
        "property_type": "SF",
        "zip3": "750",
        "loan_id": loan_id,
        "loan_purpose": "P",
        "orig_loan_term": str(TERM_MONTHS),
        "num_borrowers": "1",
        "seller_name": "SYNTHETIC SELLER",
        "super_conforming": "N",
        "relief_refinance_indicator": "N",
        "property_valuation_method": "7",
        "interest_only": "N",
        "vantage_score": "745",
    }
    return row


def _performance_row(
    loan_id: str,
    month: int,
    first_payment: int,
    maturity: int,
    token: Mapping[str, str | None],
) -> Row:
    status = token["status"]
    delinquent = int(status) if status.isdigit() else None
    modified = token.get("modified")
    zbc = token.get("zbc")

    row = _empty(PERFORMANCE)
    row |= {
        "loan_id": loan_id,
        "period": _yyyymm(month),
        "current_upb": UPB,
        "delinquency_code": status if delinquent is None else f"{delinquent:02d}",
        "loan_age_reported": str(month - first_payment + 1),
        "remaining_months": str(maturity - month),
        "modification_flag": {"M": "Y", "P": "P"}.get(modified, ""),
        "current_interest_rate": "5.000",
        "non_interest_bearing_upb": "0.00",
        "ddlpi": "" if delinquent is None else _yyyymm(month - delinquent),
        "interest_rate_step": "N" if modified else "",
        "eltv": "60" if month >= _month("2017-04") else "",
        "disaster_flag": "Y" if token.get("disaster") else "",
        "assistance_plan": token.get("plan") or "",
        "interest_bearing_upb": UPB,
        "mi_cancellation": "7" if month >= _month("2015-01") else "",
        "servicer_name": "SYNTHETIC SERVICER",
    }
    if zbc:
        row |= {
            "current_upb": "0.00",
            "interest_bearing_upb": "0.00",
            "zero_balance_code": zbc,
            "zero_balance_date": _yyyymm(month),
            "zero_balance_removal_upb": UPB,
        }
    if zbc == "96":
        row["defect_settlement_date"] = _yyyymm(month)
    if zbc in LOSS_ZBC:
        # Signos de la Release 47: recuperaciones negativas, gastos y pérdidas positivos.
        # Pérdida = saldo 200.000 - venta 150.000 + gastos 5.000.
        row |= {
            "mi_recoveries": "0.00",
            "net_sales_proceeds": "-150000.00",
            "non_mi_recoveries": "0.00",
            "total_expenses": "5000.00",
            "legal_costs": "5000.00",
            "maintenance_costs": "0.00",
            "taxes_and_insurance": "0.00",
            "misc_expenses": "0.00",
            "delinquent_accrued_interest": "0.00",
            "actual_loss": "55000.00",
        }
    return row


def _empty(columns: Iterable[Column]) -> Row:
    return {column.name: "" for column in columns}


def _override(row: Row, values: Mapping[str, str]) -> None:
    if unknown := values.keys() - row.keys():
        raise ValueError(f"Columnas inexistentes: {sorted(unknown)}")
    row.update(values)


def _write(path: Path, columns: tuple[Column, ...], rows: Iterable[Row]) -> None:
    names = [column.name for column in columns]
    lines = []
    for row in rows:
        if row.keys() != set(names):
            raise ValueError(
                f"Las columnas de la fila no son las del esquema: {sorted(row.keys() ^ set(names))}"
            )
        lines.append(DELIMITER.join(row[name] for name in names) + "\n")
    path.write_text("".join(lines), encoding="utf-8", newline="\n")
