"""Libro de casos del target: cada caso de docs/SPEC.md §7 es un préstamo sintético con un snapshot que mirar.

Todos los préstamos van en un mismo fichero, que se ingiere una sola vez. Después, `Book` ejecuta
`classify_candidates` una vez por configuración y guarda el resultado. Así:
- Los tests son rápidos: una ingesta y unas pocas clasificaciones para más de 70 casos.
- Compartir la ejecución también prueba algo: si un cálculo mezcla dos préstamos (una ventana sin
  `PARTITION BY loan_id`), fallan casos que no tienen nada que ver.

Un caso puede mirar el préstamo de otro desde otra fecha (`loan="P02"`): P03 es "P02 visto desde 2012-03".
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
from fixtures.interim import CONFIG, Workspace
from fixtures.sflld import make_loan

from mortgage_stress_test.data.target import classify_candidates

BOOK_VINTAGE = 2010

Row = dict[str, Any]


@dataclass(frozen=True)
class Case:
    """Un caso: el préstamo (`path` y argumentos de `make_loan`) y el snapshot `t` en el que se mira."""

    id: str
    path: Mapping[str, str] | None = None
    t: str = "2015-03"
    loan: str | None = None  # ID del caso cuyo préstamo se reutiliza
    options: Mapping[str, Any] = field(default_factory=dict)

    @property
    def owner(self) -> str:
        """Caso que define el préstamo."""
        return self.loan or self.id

    @property
    def snapshot(self) -> date:
        return month(self.t)


def case(
    id: str,
    path: Mapping[str, str] | None = None,
    *,
    t: str = "2015-03",
    loan: str | None = None,
    **options: Any,
) -> Case:
    """`case("D02", {"2015-04": "1 2 3"})`; `options` son los argumentos de `make_loan` (`first_payment`, `orig`...)."""
    if loan and (path or options):
        raise ValueError(
            f"{id}: un caso que reutiliza el préstamo de {loan} no puede cambiarlo"
        )
    return Case(id, path, t, loan, options)


@dataclass(frozen=True)
class Included:
    """La fila llega a la tabla con este resultado."""

    default_12m: int
    prepaid_12m: int = 0


@dataclass(frozen=True)
class Excluded:
    """La fila es candidata, pero sale por este motivo."""

    reason: str


NO_CANDIDATE = (
    None  # sin registro en t, o fecha censurada: ni siquiera hay fila excluida
)

Outcome = Included | Excluded | None


def outcome(row: Row | None) -> Outcome:
    if row is None:
        return NO_CANDIDATE
    if row["exclusion_reason"] is not None:
        return Excluded(row["exclusion_reason"])
    return Included(row["default_12m"], row["prepaid_12m"])


def month(label: str) -> date:
    """ "2015-03" -> date(2015, 3, 1)."""
    return date(int(label[:4]), int(label[5:]), 1)


def months(start: str, end: str) -> list[str]:
    """Meses de `start` a `end`, ambos incluidos, como "YYYY-MM"."""
    first, last = month(start), month(end)
    labels = []
    year, number = first.year, first.month
    while (year, number) <= (last.year, last.month):
        labels.append(f"{year:04d}-{number:02d}")
        year, number = (year + 1, 1) if number == 12 else (year, number + 1)
    return labels


def reset_loan_age(since: str, until: str = "2026-06") -> dict[str, dict[str, str]]:
    """`perf` que reinicia `loan_age_reported` en `since`, como hace Freddie Mac al modificar un préstamo.

    El generador numera la antigüedad desde el primer pago; esto la vuelve a empezar en 1.
    """
    return {
        label: {"loan_age_reported": str(age)}
        for age, label in enumerate(months(since, until), start=1)
    }


class Book:
    """Préstamos de todos los casos, ingeridos una vez, y sus clasificaciones por configuración."""

    def __init__(self, root: Path, cases: Iterable[Case]) -> None:
        self.cases: dict[str, Case] = {}
        for item in cases:
            if item.id in self.cases:
                raise ValueError(f"Caso repetido: {item.id}")
            self.cases[item.id] = item
        if (
            missing := {c.loan for c in self.cases.values() if c.loan}
            - self.cases.keys()
        ):
            raise ValueError(
                f"Casos que reutilizan préstamos inexistentes: {sorted(missing)}"
            )

        self.workspace = Workspace(root)
        owners = [c for c in self.cases.values() if c.loan is None]
        loans = [
            make_loan(c.path, loan_id=self.loan_id(c.id), **c.options) for c in owners
        ]
        self.workspace.write(*loans, vintage=BOOK_VINTAGE)
        self.ingest_report = self.workspace.ingest(BOOK_VINTAGE)
        if self.ingest_report.errors:
            # Un error aquí es un caso mal escrito, no el target pendiente: no debe parecer un xfail.
            raise RuntimeError(
                f"El libro de casos no se ingiere: {self.ingest_report.errors}"
            )
        self._runs: dict[tuple, dict[tuple[str, date], Row]] = {}
        # Una sola conexión para todo el libro: abrir una en Windows cuesta unos 80 ms, y con cerca de cien tests se
        # notaría en el hook. Cada clasificación trabaja en ella con sus propias vistas.
        self.connection = duckdb.connect()

    def close(self) -> None:
        self.connection.close()

    def loan_id(self, case_id: str) -> str:
        """`loan_id` sintético del préstamo de un caso: F10Q1-D02. Ningún dato procede de Freddie Mac."""
        owner = self.cases[case_id].owner if case_id in self.cases else case_id
        return f"F10Q1-{owner}"

    def run(self, variant: str = "main", **target: Any) -> dict[tuple[str, date], Row]:
        """Clasificación completa con la configuración por defecto cambiada en `target` (campos de TargetConfig)."""
        key = (variant, tuple(sorted(target.items())))
        if key not in self._runs:
            config = replace(CONFIG, target=replace(CONFIG.target, **target))
            relation = classify_candidates(
                self.connection,
                config,
                variant,
                self.workspace.interim,
                (BOOK_VINTAGE,),
            )
            names = relation.columns
            rows = [
                dict(zip(names, values, strict=True)) for values in relation.fetchall()
            ]
            self._runs[key] = {
                (row["loan_id"], row["snapshot_date"]): row for row in rows
            }
        return self._runs[key]

    def row(
        self, item: Case, *, variant: str = "main", t: str | None = None, **target: Any
    ) -> Row | None:
        """Fila candidata del caso en su snapshot (o en `t`), o None si no hay candidata."""
        snapshot = month(t) if t else item.snapshot
        return self.run(variant, **target).get((self.loan_id(item.id), snapshot))

    def outcome(self, item: Case, *, variant: str = "main", **target: Any) -> Outcome:
        return outcome(self.row(item, variant=variant, **target))

    def rows_of(self, item: Case, *, variant: str = "main", **target: Any) -> list[Row]:
        """Todas las candidatas del préstamo del caso, por fecha."""
        loan_id = self.loan_id(item.id)
        found = [
            r for (lid, _), r in self.run(variant, **target).items() if lid == loan_id
        ]
        return sorted(found, key=lambda r: r["snapshot_date"])
