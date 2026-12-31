"""Libro de casos de la cartera, los curados y el stock en default (docs/SPEC_fase4.md §3 y §7; casos LP01-LP14).

Como el libro del target (`fixtures/target.py`): cada caso es un préstamo sintético escrito como una secuencia mensual
corta, y todos se ingieren una sola vez. El préstamo base tiene su primer pago en 2010-01, saldo 200.000 y está al
corriente hasta 2026-06.

La cartera se mira en 2025-12 (`PORTFOLIO`) y la recaída de los curados, sobre todo en 2012-12 (`CURE_SNAPSHOT`).
Todos los valores son inventados. Ningún dato procede de Freddie Mac.
"""

from datetime import date
from pathlib import Path

from fixtures.interim import Workspace
from fixtures.sflld import make_loan

VINTAGE = 2010
BALANCE = 200_000.0

PORTFOLIO = date(2025, 12, 1)
CURE_SNAPSHOT = date(2012, 12, 1)
AID_SNAPSHOT = date(2014, 12, 1)  # la ayuda solo se informa desde 2014
LAST_SNAPSHOT = date(
    2024, 12, 1
)  # corte de información: el desenlace llega como mucho a 2025-12

# Un default en 2012-06 (mora 1, 2 y 3 desde abril) que después vuelve al corriente.
CURED_2012 = {"2012-04": "1 2 3"}

# nombre del caso -> argumentos de `make_loan`
LOANS: dict[str, dict] = {
    # LP01: uno de cada grupo, y los que no están vivos en 2025-12.
    "performing": {},
    "early": {
        "path": {"2025-12": "XX"},
        "first_payment": "2026-01",
        "first_period": "2025-12",
    },
    "unknown": {"path": {"2025-12": "XX"}},
    "future-default": {
        "path": {"2026-01": "1 2 3"}
    },  # impaga después: en 2025-12 no se sabe
    "gone-prepaid": {"path": {"2020-05": "0Z01"}},
    "gone-this-month": {"path": {"2025-12": "0Z01"}},
    "gone-vanished": {"last_period": "2025-11"},
    # LP02: en default hoy.
    "LP02": {"path": {"2025-10": "1 2 3"}},
    "LP02-reo": {"path": {"2025-12": "RA"}},
    # LP03: 4 meses de mora bajo forbearance, sin y con un default anterior.
    "LP03": {"path": {"2025-09": "1F 2F 3F 4F"}},
    "LP03-prior": {"path": CURED_2012 | {"2025-09": "1F 2F 3F 4F"}},
    # LP04-LP06: curados.
    "LP04": {"path": {"2012-04": "1 2 3 2 1"}},
    "LP05": {"path": CURED_2012 | {"2025-11": "1 2"}},
    "LP06-12": {
        "path": {"2024-10": "1 2 3"}
    },  # último mes en default 2024-12: 12 meses antes
    "LP06-13": {"path": {"2024-09": "1 2 3"}},  # 2024-11: 13 meses antes
    # LP07-LP10: lo que le pasa a un curado en los 12 meses siguientes a CURE_SNAPSHOT.
    "LP07": {"path": CURED_2012 | {"2013-03": "1 2 3"}},  # mora 3 en t+5
    "LP07-next": {
        "path": CURED_2012 | {"2013-11": "1 2"}
    },  # sobrevive, con mora 2 en t+12
    "LP08": {"path": CURED_2012 | {"2013-05": "0Z01"}},
    "LP09": {"path": CURED_2012 | {"2013-05": "0Z96"}},
    "LP09-gap": {"path": CURED_2012 | {"2013-02": "_*3"}},
    "LP10": {"path": CURED_2012 | {"2014-12": "0F"}},
    # LP14: 90+ días con forbearance en los 12 meses siguientes a AID_SNAPSHOT, con y sin default anterior.
    # LP13: curado que hoy debe 2 meses con forbearance. Su gemelo sin ayuda es LP05.
    "LP13": {"path": CURED_2012 | {"2025-11": "1F 2F"}},
    "LP14": {"path": CURED_2012 | {"2015-03": "1F 2F 3F"}},
    "LP14-twin": {"path": {"2015-03": "1F 2F 3F"}},
}

NOT_LIVE = ("gone-prepaid", "gone-this-month", "gone-vanished", "LP08", "LP09")


def loan_id(case: str) -> str:
    return f"F10Q1-{case}"


def build_book(root: Path) -> Workspace:
    """Escribe e ingiere los préstamos del libro en `root` y devuelve el entorno."""
    loans = []
    for case, arguments in LOANS.items():
        options = dict(arguments)
        loans.append(
            make_loan(options.pop("path", None), loan_id=loan_id(case), **options)
        )
    workspace = Workspace(root)
    workspace.write(*loans, vintage=VINTAGE)
    report = workspace.ingest(VINTAGE)
    if report.errors:
        raise RuntimeError(f"El libro de casos no se ingiere: {report.errors}")
    return workspace
