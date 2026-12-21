"""Tests de la supresión de celdas pequeñas (docs/SPEC.md §5.3)."""

from itertools import product

import pytest

from mortgage_stress_test.data.disclosure import (
    COMPLEMENTARY,
    MIN_LOANS,
    SMALL,
    Cell,
    mask,
    mask_percentage,
    mask_row,
)


def cells(**loans: int) -> dict[str, Cell]:
    return {name: Cell(n, n) for name, n in loans.items()}


def total(row: dict[str, Cell]) -> Cell:
    return sum(row.values(), Cell())


@pytest.mark.parametrize(
    ("loans", "shown"), [(0, 0), (1, SMALL), (9, SMALL), (10, 10), (11, 11)]
)
def test_mask_borders(loans, shown):
    assert mask(Cell(loans, loans)) == shown


def test_many_months_of_few_loans_are_hidden():
    assert mask(Cell(value=400, loans=9)) == SMALL
    assert mask_percentage(Cell(400, 9), Cell(1000, 50)) == SMALL


def test_percentage():
    assert mask_percentage(Cell(10, 10), Cell(40, 40)) == 25.0
    assert mask_percentage(Cell(), Cell(40, 40)) == 0.0
    assert mask_percentage(Cell(), Cell()) is None


def test_row_without_small_cells_is_untouched():
    row = cells(a=20, b=0, c=10)
    assert mask_row(row, total(row)) == {"a": 20, "b": 0, "c": 10}


def test_a_single_small_cell_hides_the_next_smallest():
    row = cells(a=500, b=3, c=40, d=0)
    assert mask_row(row, total(row)) == {
        "a": 500,
        "b": SMALL,
        "c": COMPLEMENTARY,
        "d": 0,
    }


def test_two_tiny_cells_need_a_third():
    """Dos celdas de 1 préstamo suman 2: ese resto las identifica aunque estén ocultas."""
    row = cells(a=500, b=1, c=1, d=40)
    assert mask_row(row, total(row))["d"] == COMPLEMENTARY
    row = cells(a=500, b=6, c=6)
    assert mask_row(row, total(row)) == {"a": 500, "b": SMALL, "c": SMALL}


def test_avoided_cell_is_the_last_resort():
    row = cells(a=500, b=3, c=40)
    assert mask_row(row, total(row), avoid=("c",))["a"] == COMPLEMENTARY
    row = cells(b=3, c=40)
    assert mask_row(row, total(row), avoid=("c",))["c"] == COMPLEMENTARY


def test_hidden_cells_never_add_up_to_a_small_group():
    """Propiedad: si se publica el total, lo oculto son al menos 2 celdas y al menos MIN_LOANS préstamos."""
    for values in product((0, 1, 5, 9, 10, 30), repeat=4):
        row = cells(**dict(zip("abcd", values, strict=True)))
        shown = mask_row(row, total(row))
        hidden = [row[name].loans for name, v in shown.items() if isinstance(v, str)]
        assert all(shown[name] == SMALL for name, c in row.items() if c.is_small)
        if hidden and not total(row).is_small:
            assert len(hidden) >= 2 and sum(hidden) >= MIN_LOANS
