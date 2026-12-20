"""Esquema de los ficheros del SFLLD (layout de la Release 47 y posteriores).

Los ficheros no tienen cabecera: la posición es lo único que identifica a cada columna. Este módulo es la única
fuente de esa información en el código y reproduce las tablas de docs/SPEC.md (§2.4 y §2.5). Solo declara; no lee
ficheros ni convierte tipos.
"""

from collections.abc import Iterable
from dataclasses import dataclass

DELIMITER = "|"


@dataclass(frozen=True, slots=True)
class Column:
    """Una columna de un fichero del SFLLD.

    `dtype` es el tipo de DuckDB en la capa tipada; en la capa raw todo es VARCHAR. `DATE` indica siempre un
    `YYYYMM` que se convertirá al día 1 del mes.

    `null_codes` son los códigos "no disponible" de esta columna. Son textos porque se comparan antes de convertir
    (`000` no es lo mismo que `0`). No incluyen el texto vacío, que es nulo en todas las columnas.
    """

    position: int
    official_name: str
    name: str
    dtype: str
    null_codes: tuple[str, ...] = ()


ORIGINATION: tuple[Column, ...] = (
    Column(1, "Classic FICO", "classic_fico", "SMALLINT", ("9999",)),
    Column(2, "First Payment Date", "first_payment_date", "DATE"),
    Column(
        3, "First Time Homebuyer Indicator", "first_time_homebuyer", "VARCHAR", ("9",)
    ),
    Column(4, "Maturity Date", "maturity_date", "DATE"),
    Column(
        5,
        "Metropolitan Statistical Area (MSA) Or Metropolitan Division",
        "msa",
        "VARCHAR",
    ),
    Column(6, "Mortgage Insurance Percentage (MI %)", "mi_pct", "SMALLINT", ("999",)),
    Column(7, "Number of Units", "num_units", "SMALLINT", ("99",)),
    Column(8, "Occupancy Status", "occupancy_status", "VARCHAR", ("9",)),
    Column(
        9, "Original Combined Loan-to-Value (CLTV)", "orig_cltv", "SMALLINT", ("999",)
    ),
    Column(10, "Original Debt-to-Income (DTI) Ratio", "orig_dti", "SMALLINT", ("999",)),
    Column(11, "Original UPB", "orig_upb", "DECIMAL(14,2)"),
    Column(12, "Original Loan-to-Value (LTV)", "orig_ltv", "SMALLINT", ("999",)),
    Column(13, "Original Interest Rate", "orig_interest_rate", "DECIMAL(6,3)"),
    Column(14, "Channel", "channel", "VARCHAR", ("9",)),
    Column(15, "Prepayment Penalty Indicator", "prepayment_penalty", "VARCHAR"),
    Column(16, "Amortization Type", "amortization_type", "VARCHAR"),
    Column(17, "Property State", "property_state", "VARCHAR"),
    Column(18, "Property Type", "property_type", "VARCHAR", ("99",)),
    Column(19, "Postal Code", "zip3", "VARCHAR", ("000",)),
    Column(20, "Loan Identifier", "loan_id", "VARCHAR"),
    Column(21, "Loan Purpose", "loan_purpose", "VARCHAR", ("9",)),
    Column(22, "Original Loan Term", "orig_loan_term", "SMALLINT"),
    Column(23, "Number of Borrowers", "num_borrowers", "SMALLINT", ("99",)),
    Column(24, "Seller Name", "seller_name", "VARCHAR", ("99",)),
    Column(25, "Super Conforming Flag", "super_conforming", "VARCHAR"),
    Column(26, "Pre-HARP Loan Sequence Number", "pre_harp_loan_id", "VARCHAR"),
    Column(27, "Special Eligibility Program", "special_eligibility_program", "VARCHAR"),
    Column(28, "HARP Indicator", "relief_refinance_indicator", "VARCHAR"),
    Column(
        29, "Property Valuation Method", "property_valuation_method", "SMALLINT", ("7",)
    ),
    Column(30, "Interest Only (I/O) Indicator", "interest_only", "VARCHAR"),
    Column(31, "VantageScore 4.0", "vantage_score", "SMALLINT", ("9999",)),
)

# En la mora (columna 4) solo XX es nulo: 09 y 99 son meses de impago reales.
PERFORMANCE: tuple[Column, ...] = (
    Column(1, "Loan Identifier", "loan_id", "VARCHAR"),
    Column(2, "Period", "period", "DATE"),
    Column(3, "Current Actual UPB", "current_upb", "DECIMAL(14,2)"),
    Column(
        4, "Current Loan Delinquency Status", "delinquency_code", "VARCHAR", ("XX",)
    ),
    Column(5, "Loan Age", "loan_age_reported", "SMALLINT"),
    Column(6, "Remaining Months to Legal Maturity", "remaining_months", "SMALLINT"),
    Column(
        7,
        "Underwriting Defect and Major Servicing Defect Settlement Date",
        "defect_settlement_date",
        "DATE",
    ),
    Column(8, "Modification Flag", "modification_flag", "VARCHAR"),
    Column(9, "Zero Balance Code", "zero_balance_code", "VARCHAR"),
    Column(10, "Zero Balance Effective Date", "zero_balance_date", "DATE"),
    Column(11, "Current Interest Rate", "current_interest_rate", "DECIMAL(8,3)"),
    Column(
        12,
        "Current Non-Interest Bearing UPB",
        "non_interest_bearing_upb",
        "DECIMAL(14,2)",
    ),
    Column(13, "Due Date of Last Paid Installment (DDLPI)", "ddlpi", "DATE"),
    Column(14, "MI Recoveries", "mi_recoveries", "DECIMAL(14,2)"),
    Column(15, "Net Sales Proceeds", "net_sales_proceeds", "DECIMAL(14,2)"),
    Column(16, "Non MI Recoveries", "non_mi_recoveries", "DECIMAL(14,2)"),
    Column(17, "Total Expenses", "total_expenses", "DECIMAL(14,2)"),
    Column(18, "Legal Costs", "legal_costs", "DECIMAL(14,2)"),
    Column(
        19, "Maintenance and Preservation Costs", "maintenance_costs", "DECIMAL(14,2)"
    ),
    Column(20, "Taxes and Insurance", "taxes_and_insurance", "DECIMAL(14,2)"),
    Column(21, "Miscellaneous Expenses", "misc_expenses", "DECIMAL(14,2)"),
    Column(22, "Actual Loss", "actual_loss", "DECIMAL(14,2)"),
    Column(
        23,
        "Cumulative Modification Costs",
        "cumulative_modification_costs",
        "DECIMAL(14,2)",
    ),
    Column(24, "Interest Rate Step Indicator", "interest_rate_step", "VARCHAR"),
    Column(25, "Payment Deferral Flag", "payment_deferral_flag", "VARCHAR"),
    Column(26, "Estimated Loan-to-Value (ELTV)", "eltv", "SMALLINT", ("999",)),
    Column(27, "Zero Balance Removal UPB", "zero_balance_removal_upb", "DECIMAL(14,2)"),
    Column(
        28,
        "Delinquent Accrued Interest",
        "delinquent_accrued_interest",
        "DECIMAL(14,2)",
    ),
    Column(29, "Delinquency Due to Disaster", "disaster_flag", "VARCHAR"),
    Column(30, "Borrower Assistance Plan", "assistance_plan", "VARCHAR"),
    Column(
        31,
        "Current Period Modification Costs",
        "current_modification_costs",
        "DECIMAL(14,2)",
    ),
    Column(32, "Current Interest Bearing UPB", "interest_bearing_upb", "DECIMAL(14,2)"),
    Column(
        33,
        "Mortgage Insurance Cancellation Indicator",
        "mi_cancellation",
        "VARCHAR",
        ("7",),
    ),
    Column(34, "Servicer Name", "servicer_name", "VARCHAR"),
    Column(35, "Bankruptcy Cramdown Costs", "cramdown_costs", "DECIMAL(14,2)"),
)

# Columnas de la capa tipada que no están en el fichero. `delinquency_months` es la parte numérica de
# `delinquency_code`, nula si el código es RA o XX.
PERFORMANCE_DERIVED: dict[str, str] = {"delinquency_months": "SMALLINT"}


def raw_columns(columns: Iterable[Column]) -> dict[str, str]:
    """Devuelve `{nombre: "VARCHAR"}` en el orden del fichero, el formato que espera `read_csv` de DuckDB."""
    return {column.name: "VARCHAR" for column in columns}
