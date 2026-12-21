"""Tests de aceptación del target: los casos de docs/SPEC.md §7.1-§7.7 y §7.9 (S05 y S06 están en test_config.py).

Cómo leer un caso: `case("D02", {"2015-04": "1 2 3"})` es el préstamo base de §7 (primer pago 2010-01, al corriente
hasta 2026-06) con mora 1, 2 y 3 desde 2015-04, mirado en el snapshot t = 2015-03. La sintaxis de las fichas está en
`fixtures/sflld.py`: `n` meses de mora, `RA`, `XX`, `_` sin registro, sufijos F/R/T (plan), D (desastre), M/P
(modificación), `Z<código>` (baja) y `*k` (repetir).

**Estado: parte A.** `target.py` es un esqueleto, así que los tests están marcados con `PENDING`, un xfail estricto
que solo acepta `NotImplementedError`:
- `strict=True`: cuando un test empiece a pasar en la parte B, pytest falla hasta que se le quite la marca.
- `raises=NotImplementedError`: un caso mal escrito (una ficha que no se ingiere, un assert con un error) aparece
  como fallo real y no se esconde detrás del "fallo esperado".
"""

from collections import Counter
from datetime import date

import duckdb
import pytest
from fixtures.interim import CONFIG
from fixtures.target import (
    BOOK_VINTAGE,
    NO_CANDIDATE,
    Book,
    Excluded,
    Included,
    case,
    outcome,
    reset_loan_age,
)

from mortgage_stress_test.data.target import (
    EXCLUSION_REASONS,
    FEATURE_COLUMNS,
    PARQUET_NAME,
    POPULATION_REASONS,
    VARIANTS,
    build_modeling_table,
    main,
    snapshot_dates,
    table_partition,
)

PENDING = pytest.mark.xfail(
    strict=True, raises=NotImplementedError, reason="pendiente: parte B"
)

# Préstamos de ayuda (SPEC §2.4, columna 28): `Y` es Relief Refinance; es HARP solo con LTV > 80. El DTI falta siempre.
RELIEF = {"relief_refinance_indicator": "Y", "orig_dti": "999"}


def relief(ltv: str) -> dict[str, str]:
    return RELIEF | {"orig_ltv": ltv, "orig_cltv": ltv}


# --- 7.1 Disparo del default (t = 2015-03, ventana 2015-04 a 2016-03) -------------------------------------------

DEFAULT_TRIGGER = [
    (case("D01"), Included(0)),  # R4: siempre al corriente
    (case("D02", {"2015-04": "1 2 3"}), Included(1)),  # E1
    (case("D03", {"2015-04": "1 2"}), Included(0)),  # E1, umbral: 2 no basta
    (case("D04", {"2016-01": "1 2 3"}), Included(1)),  # 3 en 2016-03 = t+12: dentro
    (
        case("D05", {"2016-02": "1 2 3"}),
        Included(0),
    ),  # 2 en t+12, 3 en 2016-04 = t+13: fuera
    (
        case("D06", {"2015-02": "1 2 3"}),
        Included(1),
    ),  # 2 en t (sigue en población), 3 en t+1
    (case("D07", {"2015-08": "RA"}), Included(1)),  # E2: adquisición REO
    (
        case("D08-02", {"2015-08": "0Z02"}),
        Included(1),
    ),  # E3, con mora 0 para aislarla de E1
    (case("D08-03", {"2015-08": "0Z03"}), Included(1)),
    (case("D08-09", {"2015-08": "0Z09"}), Included(1)),
    (case("D08-15", {"2015-08": "0Z15"}), Included(1)),
    (case("D09", {"2015-08": "09"}), Included(1)),  # '09' son 9 meses, no un nulo
    (
        case("D10", {"2015-08": "99"}),
        Included(1),
    ),  # '99' es el tope de la escala, no un nulo
    # '3' de un solo dígito, escrito en raw: la ingesta lo normaliza a '03'.
    (case("D11", perf={"2015-08": {"delinquency_code": "3"}}), Included(1)),
    # Modificación en 2015-06 (M) y marcada como previa después (P): no es un evento.
    (case("D12", {"2015-04": "1 2 2M 0P*9"}), Included(0)),
]

# --- 7.2 Población ----------------------------------------------------------------------------------------------

POPULATION = [
    (case("P01", {"2015-01": "1 2 3"}), Excluded("prior_default")),  # mora 3 en t
    # Mora 3 en 2012-06, al corriente desde 2012-09: el default es absorbente.
    (case("P02", {"2012-04": "1 2 3 2 1"}), Excluded("prior_default")),
    (
        case("P03", loan="P02", t="2012-03"),
        Included(1),
    ),  # el mismo préstamo, antes del default
    (case("P04", {"2015-03": "XX"}), Excluded("unknown_status_at_snapshot")),
    (
        case("P05", first_payment="2015-04", first_period="2015-03"),
        Excluded("before_first_payment"),
    ),
    (case("P06", first_payment="2015-03"), Included(0)),  # borde: t es el primer pago
    (case("P07", {"2015-03": "0Z01"}), Excluded("terminated_at_snapshot")),
    (case("P08", {"2014-12": "0Z01"}), NO_CANDIDATE),  # P1: sin registro en t
    (case("P09", {"2015-02": "1 2"}), Included(0)),  # mora 2 en t: leve, sigue dentro
    (case("P10", orig=relief("95")), Included(0)),  # HARP con exclude_harp falso
    # XX en el mes previo al primer pago, el patrón de los vintages 2024-2025 (decisión 17): P2 va antes que P5.
    (
        case("P12", {"2015-03": "XX"}, first_payment="2015-04", first_period="2015-03"),
        Excluded("before_first_payment"),
    ),
]

# P6 con exclude_harp verdadero. P11: Relief Refinance sin LTV, `is_harp` NULL; se queda (decisión 24).
EXCLUDE_HARP = [
    (case("P10-harp", loan="P10"), Excluded("harp_excluded")),
    (case("P11", orig=relief("999")), Included(0)),
]

# --- 7.3 Prepago ------------------------------------------------------------------------------------------------

PREPAYMENT = [
    (case("C01", {"2015-09": "0Z01"}), Included(0, prepaid_12m=1)),
    (
        case("C02", {"2015-05": "1 2 3 4 0Z01"}),
        Included(1, prepaid_12m=0),
    ),  # mora 3 en 2015-07
    (
        case("C03", {"2015-07": "1 2 3Z01"}),
        Included(1, prepaid_12m=0),
    ),  # mismo mes: gana el default
    # Sin registros de 2015-06 a 2016-03: tras una baja con código no son meses desconocidos.
    (case("C04", {"2015-05": "0Z01"}), Included(0, prepaid_12m=1)),
    (
        case("C05", {"2016-04": "0Z01"}),
        Included(0, prepaid_12m=0),
    ),  # t+13: fuera de la ventana
]

# --- 7.4 Forbearance, desastre y variantes (t = 2020-03, ventana 2020-04 a 2021-03) -----------------------------

VARIANT_CASES = [
    # Exención: toda la mora con plan F; después 0.
    (case("F01", {"2020-04": "1F 2F 3F 4F"}, t="2020-03"), Included(0), Included(1)),
    # La ayuda termina con mora 4 en 2020-07: evento en el primer mes sin ayuda.
    (case("F02", {"2020-04": "1F 2F 3F 4"}, t="2020-03"), Included(1), Included(1)),
    (
        case("F03", {"2020-04": "1 2 3R"}, t="2020-03"),
        Included(1),
        Included(1),
    ),  # R no exime
    (
        case("F04", {"2020-04": "1 2 3T"}, t="2020-03"),
        Included(1),
        Included(1),
    ),  # T no exime
    (
        case("F05", {"2020-04": "1D 2D 3D"}, t="2020-03"),
        Included(0),
        Included(1),
    ),  # desastre
    (
        case("F06", {"2020-04": "1F 2F RAF"}, t="2020-03"),
        Included(1),
        Included(1),
    ),  # E2 siempre
    (
        case("F07", {"2020-04": "1F 2F 3FZ03"}, t="2020-03"),
        Included(1),
        Included(1),
    ),  # E3 siempre
    # Mora 3 sin ayuda en 2020-06; el plan F llega después y no borra el evento.
    (case("F08", {"2020-04": "1 2 3 4F 5F 6F"}, t="2020-03"), Included(1), Included(1)),
    # F01 visto desde 2020-06 (mora 3 con F en t): en strict ya hay default previo.
    (case("F09", loan="F01", t="2020-06"), Included(0), Excluded("prior_default")),
    # Antes de 2014 no hay ayuda informada (el generador la prohíbe): ambas variantes coinciden.
    (
        case("F10", {"2009-04": "1 2 3"}, t="2009-03", first_payment="2005-01"),
        Included(1),
        Included(1),
    ),
]

# --- 7.5 Salidas ambiguas y meses desconocidos (t = 2015-03) ----------------------------------------------------

WINDOW_RESOLUTION = [
    (case("A01", {"2015-09": "0Z96"}), Excluded("ambiguous_exit")),  # R2
    (case("A02", {"2015-09": "0Z16"}), Excluded("ambiguous_exit")),  # R2
    (case("A03", last_period="2015-09"), Excluded("ambiguous_exit")),  # desaparición
    # Solo falta 2016-03, pero no reaparece: es salida ambigua, no un mes desconocido tolerado.
    (case("A04", last_period="2016-02"), Excluded("ambiguous_exit")),
    (case("A05", {"2015-05": "1 2 3 4 5Z96"}), Included(1)),  # R1 antes que R2
    (case("A06", {"2015-07": "1 2 3Z96"}), Included(1)),  # R1, mismo mes que la salida
    (
        case("A07", loan="A01", t="2014-06"),
        Included(0),
    ),  # solo esa fila: la ventana acaba en 2015-06
    (case("A08", {"2015-06": "XX*2"}), Included(0)),  # R3, borde: 2 se toleran
    # 3 XX separados: se cuentan meses, no rachas.
    (
        case("A09", {"2015-05": "XX", "2015-09": "XX", "2016-01": "XX"}),
        Excluded("too_many_unknown_months"),
    ),
    (case("A10", {"2015-05": "XX*3 1 2 3"}), Included(1)),  # R1 antes que R3
    (case("A11", {"2015-06": "_*2"}), Included(0)),  # hueco de 2 y reaparece
    (case("A12", {"2015-06": "_*3"}), Excluded("too_many_unknown_months")),
    (
        case("A13", {"2015-06": "XX*2 _"}),
        Excluded("too_many_unknown_months"),
    ),  # XX y huecos suman
    # Último registro justo en t+12: la ventana está completa, no es una desaparición.
    (case("A14", last_period="2016-03"), Included(0)),
    # 3 XX y después ZBC 96: R2 va antes que R3.
    (case("A15", {"2015-05": "XX*3", "2015-09": "0Z96"}), Excluded("ambiguous_exit")),
]

# --- 7.6 Fechas y censura ---------------------------------------------------------------------------------------

S01 = case("S01", loan="D01")
S02 = case("S02", loan="D01")
S03 = case(
    "S03", loan="D01", t="2025-06"
)  # última fecha válida con fin de datos 2026-06
S04 = case(
    "S04", {"2025-10": "1 2 3"}, t="2025-09"
)  # default observado, pero ventana incompleta

# --- 7.7 Variables (t = 2015-03 salvo que se indique) -----------------------------------------------------------

# Dos préstamos iguales hasta t; el segundo cambia todo después: mora con y sin ayuda, modificación, XX, un hueco,
# REO, una baja con pérdidas y valores distintos en los campos numéricos.
V01_BASE = case("V01-base")
V01_CHANGED = case(
    "V01-changed",
    {"2015-04": "1F 2D 3M XX _ 4P RA", "2015-11": "0Z09"},
    perf={
        "2015-04": {
            "current_upb": "150000.00",
            "current_interest_rate": "7.250",
            "loan_age_reported": "1",
            "remaining_months": "100",
        },
        "2015-05": {"eltv": "95", "interest_bearing_upb": "1000.00"},
        "2015-06": {
            "payment_deferral_flag": "Y",
            "non_interest_bearing_upb": "5000.00",
        },
    },
)

FEATURES = [
    (case("V02", {"2014-03": "1 2"}), {"max_delinquency_12m": 2}),  # 2 en t-11: dentro
    (case("V03", {"2014-02": "1 2"}), {"max_delinquency_12m": 0}),  # 2 en t-12: fuera
    (
        case("V04", {"2014-06": "1", "2014-09": "1", "2015-01": "1"}),
        {"months_delinquent_12m": 3, "max_delinquency_12m": 1},
    ),
    (
        case("V05", first_period="2014-11"),
        {"months_observed_12m": 5},
    ),  # primer registro en t-4
    # Modificación en 2013-06 que reinicia loan_age_reported; la antigüedad sale del primer pago (2010-01).
    (
        case("V06", {"2013-06": "0M 0P*21"}, perf=reset_loan_age(since="2013-06")),
        {"loan_age_months": 63},
    ),
    (
        case("V07-80", orig=relief("80")),
        {"is_relief_refinance": True, "is_harp": False},
    ),
    (case("V07-81", orig=relief("81")), {"is_relief_refinance": True, "is_harp": True}),
    (
        case("V07-null", orig=relief("999")),
        {"is_relief_refinance": True, "is_harp": None},
    ),
    (
        case(
            "V08",
            orig={
                "relief_refinance_indicator": "N",
                "orig_ltv": "95",
                "orig_cltv": "95",
            },
        ),
        {"is_relief_refinance": False, "is_harp": False},
    ),
    # Antes de 2014 la ayuda no se informa: NULL, no falso. Desde 2014-01, sin ayuda es falso.
    (
        case("V09-2013-12", loan="D01", t="2013-12"),
        {"in_forbearance": None, "is_disaster_delinquency": None},
    ),
    (
        case("V09-2014-03", loan="D01", t="2014-03"),
        {"in_forbearance": False, "is_disaster_delinquency": False},
    ),
    (case("V10-blank", loan="D01"), {"is_modified": False}),
    (case("V10-Y", {"2015-03": "0M"}), {"is_modified": True}),
    (case("V10-P", {"2015-02": "0M 0P"}), {"is_modified": True}),
    # Registros desde 2015-03, primer pago 2015-04: solo cuentan 2015-04 a 06 (decisión 23).
    (
        case("V11", first_payment="2015-04", first_period="2015-03", t="2015-06"),
        {"months_observed_12m": 3, "max_delinquency_12m": 0},
    ),
    # Casos de población y variantes que también fijan una variable.
    (case("P06-age", loan="P06"), {"loan_age_months": 1}),
    (case("F09-flag", loan="F01", t="2020-06"), {"in_forbearance": True}),
    (case("P11-flag", loan="P11"), {"is_harp": None}),
]


def all_cases():
    yield from (c for c, _ in DEFAULT_TRIGGER)
    yield from (c for c, _ in POPULATION)
    yield from (c for c, _ in EXCLUDE_HARP)
    yield from (c for c, _ in PREPAYMENT)
    yield from (c for c, *_ in VARIANT_CASES)
    yield from (c for c, _ in WINDOW_RESOLUTION)
    yield from (S01, S02, S03, S04, V01_BASE, V01_CHANGED)
    yield from (c for c, _ in FEATURES)


def params(rows):
    """El ID del caso queda en el nombre del test: test_default_trigger[D02]."""
    return [pytest.param(*row, id=row[0].id) for row in rows]


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    book = Book(tmp_path_factory.mktemp("book"), all_cases())
    yield book
    book.close()


# --- Sin xfail: el libro de casos es correcto -------------------------------------------------------------------


def test_case_book_ingests_cleanly(book):
    """Garantiza que los xfail fallan por el esqueleto y no porque un caso esté mal escrito."""
    assert book.ingest_report.errors == []
    owners = {book.loan_id(c.id) for c in book.cases.values() if c.loan is None}
    for dataset in ("origination", "performance"):
        path = str(book.workspace.interim / dataset / "*" / "*.parquet")
        found = book.connection.execute(
            "SELECT DISTINCT loan_id FROM read_parquet($path)", {"path": path}
        ).fetchall()
        assert {loan_id for (loan_id,) in found} == owners, dataset


# --- 7.1 a 7.5 --------------------------------------------------------------------------------------------------


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(DEFAULT_TRIGGER))
def test_default_trigger(book, item, expected):
    assert book.outcome(item) == expected


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(POPULATION))
def test_population(book, item, expected):
    assert book.outcome(item) == expected


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(EXCLUDE_HARP))
def test_exclude_harp(book, item, expected):
    assert book.outcome(item, exclude_harp=True) == expected


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(PREPAYMENT))
def test_prepayment(book, item, expected):
    assert book.outcome(item) == expected


@PENDING
@pytest.mark.parametrize(
    ("item", "main_expected", "strict_expected"), params(VARIANT_CASES)
)
def test_variants(book, item, main_expected, strict_expected):
    assert book.outcome(item, variant="main") == main_expected
    assert book.outcome(item, variant="strict") == strict_expected


@PENDING
def test_f10_same_row_in_both_variants(book):
    """F10: con la ventana antes de 2014 no hay ayuda informada, así que la fila es idéntica en ambas."""
    item = next(c for c, *_ in VARIANT_CASES if c.id == "F10")
    main_row, strict_row = (book.row(item, variant=v) for v in VARIANTS)
    assert main_row is not None
    assert main_row == strict_row


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(WINDOW_RESOLUTION))
def test_window_resolution(book, item, expected):
    assert book.outcome(item) == expected


# --- 7.6 Fechas y censura ---------------------------------------------------------------------------------------


def dates_in(rows, year: int) -> list[date]:
    return [r["snapshot_date"] for r in rows if r["snapshot_date"].year == year]


@PENDING
def test_s01_quarterly_dates(book):
    rows = book.rows_of(S01)
    assert dates_in(rows, 2015) == [date(2015, m, 1) for m in (3, 6, 9, 12)]
    assert {outcome(r) for r in rows if r["snapshot_date"].year == 2015} == {
        Included(0)
    }


@PENDING
def test_s02_monthly_dates(book):
    rows = book.rows_of(S02, snapshot_frequency="monthly")
    assert dates_in(rows, 2015) == [date(2015, m, 1) for m in range(1, 13)]


@PENDING
def test_s03_last_valid_snapshot(book):
    assert book.outcome(S03) == Included(0)
    assert snapshot_dates(CONFIG, date(2010, 1, 1)).valid[-1] == date(2025, 6, 1)


@PENDING
def test_s04_censored_date_is_dropped_whole(book):
    """t+12 = 2026-09 es posterior al fin de datos: la fecha no existe, aunque el default ya se haya visto."""
    assert book.outcome(S04) == NO_CANDIDATE
    assert (
        book.row(S04, t="2025-06") is not None
    )  # el préstamo sí tiene la fecha anterior
    calendar = snapshot_dates(CONFIG, date(2010, 1, 1))
    assert calendar.censored == tuple(
        date(y, m, 1) for y, m in ((2025, 9), (2025, 12), (2026, 3), (2026, 6))
    )


# --- 7.7 Variables ----------------------------------------------------------------------------------------------


@PENDING
@pytest.mark.parametrize("variant", VARIANTS)
def test_v01_no_information_leakage(book, variant):
    """Cambiar todo lo posterior a t no cambia ninguna variable, en ninguna fecha <= t.

    Solo pueden cambiar los resultados y, entre los motivos de exclusión, los de la ventana (R2 y R3): los de
    población dependen solo de datos hasta t.
    """
    t = date(2015, 3, 1)
    base, changed = (
        {
            r["snapshot_date"]: r
            for r in book.rows_of(c, variant=variant)
            if r["snapshot_date"] <= t
        }
        for c in (V01_BASE, V01_CHANGED)
    )
    assert base and base.keys() == changed.keys()
    for snapshot, row in base.items():
        other = changed[snapshot]
        assert {c: row[c] for c in FEATURE_COLUMNS} == {
            c: other[c] for c in FEATURE_COLUMNS
        }, snapshot
        reasons = {row["exclusion_reason"], other["exclusion_reason"]}
        if reasons & set(POPULATION_REASONS):
            assert len(reasons) == 1, snapshot
    # Sin esto el test podría pasar en vacío: el cambio debe notarse en el resultado de t.
    assert outcome(base[t]) != outcome(changed[t])


@PENDING
@pytest.mark.parametrize(("item", "expected"), params(FEATURES))
def test_features(book, item, expected):
    row = book.row(item)
    assert row is not None
    found = {column: row[column] for column in expected}
    assert found == expected
    # Los tipos también: False no es 0, y NULL no es False.
    assert {c: type(v) for c, v in found.items()} == {
        c: type(v) for c, v in expected.items()
    }


# --- 7.9 Propiedades de la tabla completa -----------------------------------------------------------------------


def read_table(processed_dir, variant) -> list[dict]:
    path = table_partition(processed_dir, variant) / PARQUET_NAME
    with duckdb.connect() as connection:
        relation = connection.read_parquet(str(path))
        return [
            dict(zip(relation.columns, values, strict=True))
            for values in relation.fetchall()
        ]


@pytest.fixture(scope="module")
def outputs(book, tmp_path_factory):
    """Tablas publicadas de las dos variantes, con su informe."""
    root = tmp_path_factory.mktemp("outputs")
    built = {}
    for variant in VARIANTS:
        report = build_modeling_table(
            CONFIG,
            variant,
            book.workspace.interim,
            root / "processed",
            root / "reports",
            (BOOK_VINTAGE,),
        )
        built[variant] = (report, read_table(root / "processed", variant))
    return root, built


@PENDING
@pytest.mark.parametrize("variant", VARIANTS)
def test_g01_unique_key(outputs, variant):
    report, rows = outputs[1][variant]
    assert report.errors == []
    keys = [(r["loan_id"], r["snapshot_date"]) for r in rows]
    assert rows and len(keys) == len(set(keys))
    assert all(r["default_12m"] in (0, 1) for r in rows)


@PENDING
@pytest.mark.parametrize("variant", VARIANTS)
def test_g02_at_most_four_quarterly_defaults_per_loan(outputs, variant):
    _, rows = outputs[1][variant]
    defaults = Counter(r["loan_id"] for r in rows if r["default_12m"] == 1)
    assert defaults and max(defaults.values()) <= 4


@PENDING
@pytest.mark.parametrize("variant", VARIANTS)
def test_g03_funnel_balances(outputs, variant):
    root, built = outputs
    report, rows = built[variant]
    assert report.funnel and all(row.balanced for row in report.funnel)
    assert all(set(row.excluded) == set(EXCLUSION_REASONS) for row in report.funnel)
    assert sum(row.final_rows for row in report.funnel) == len(rows) == report.rows
    assert [c.reason for c in report.censored] == ["incomplete_window"] * len(
        report.censored
    )
    assert date(2025, 9, 1) in {c.snapshot_date for c in report.censored}
    for name in ("funnel", "censored"):
        assert (root / "reports" / f"{name}_{variant}.csv").is_file()


@PENDING
def test_g04_main_and_strict_properties(book):
    """SPEC §4.5: población de strict incluida en la de main; default de main <= strict; iguales antes de 2014."""
    main_rows, strict_rows = (book.run(v) for v in VARIANTS)

    def population(rows):
        return {
            k
            for k, r in rows.items()
            if r["exclusion_reason"] not in POPULATION_REASONS
        }

    assert population(strict_rows) <= population(main_rows)
    for key in main_rows.keys() & strict_rows.keys():
        main_row, strict_row = main_rows[key], strict_rows[key]
        if (
            main_row["exclusion_reason"] is None
            and strict_row["exclusion_reason"] is None
        ):
            assert main_row["default_12m"] <= strict_row["default_12m"], key
    # Ventana que termina antes de 2014-01: t <= 2012-12.
    early = date(2012, 12, 1)
    early_main = {k: r for k, r in main_rows.items() if k[1] <= early}
    early_strict = {k: r for k, r in strict_rows.items() if k[1] <= early}
    assert early_main and early_main == early_strict


@pytest.mark.slow
@PENDING
def test_g05_same_config_same_table(book, tmp_path):
    for run in ("a", "b"):
        build_modeling_table(
            CONFIG,
            "main",
            book.workspace.interim,
            tmp_path / run / "processed",
            tmp_path / run / "reports",
            (BOOK_VINTAGE,),
        )
    first, second = (
        read_table(tmp_path / run / "processed", "main") for run in ("a", "b")
    )
    key = lambda r: (r["loan_id"], r["snapshot_date"])
    assert sorted(first, key=key) == sorted(second, key=key)
    for name in ("funnel_main.csv", "censored_main.csv"):
        assert (tmp_path / "a" / "reports" / name).read_bytes() == (
            tmp_path / "b" / "reports" / name
        ).read_bytes()


@pytest.mark.slow
@PENDING
def test_g06_no_loan_id_in_reports_or_terminal(book, tmp_path, capsys):
    """Nuevo (no está en §7): a reports/ solo llegan agregados, como en el informe de calidad (I15)."""
    from pathlib import Path

    config = Path(__file__).parents[1] / "configs" / "phase1.yaml"
    args = [
        "--variant", "main",
        "--config", str(config),
        "--interim-dir", str(book.workspace.interim),
        "--processed-dir", str(tmp_path / "processed"),
        "--report-dir", str(tmp_path / "reports"),
    ]  # fmt: skip
    assert main(args) == 0
    captured = capsys.readouterr()
    texts = [captured.out, captured.err]
    texts += [p.read_text(encoding="utf-8") for p in (tmp_path / "reports").iterdir()]
    assert len(texts) > 2
    for text in texts:
        assert "F10Q1-" not in text
