"""Supresión de celdas pequeñas en los informes agregados (docs/SPEC.md §5.3).

Un recuento muy bajo puede describir a un préstamo concreto, así que de 1 a 9 préstamos se publica `<10`. Ocultar
solo esa celda no basta: si el total y las demás están a la vista, su valor sale restando. Por eso se ocultan más
celdas de la fila, marcadas con `*`, hasta que la resta ya no identifique nada (supresión complementaria).
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

# Constante y no parámetro de configs/: la protección no debe poder relajarse desde un YAML.
MIN_LOANS = 10
SMALL = f"<{MIN_LOANS}"
COMPLEMENTARY = "*"


@dataclass(frozen=True, slots=True)
class Cell:
    """Un recuento y los préstamos distintos que hay detrás.

    Son números diferentes cuando se cuentan meses: 40 meses de mora de 2 préstamos se deben ocultar.
    """

    value: int = 0
    loans: int = 0

    def __add__(self, other: "Cell") -> "Cell":
        """Suma dos recuentos. Solo es válido si no comparten préstamos, como ocurre entre vintages."""
        return Cell(self.value + other.value, self.loans + other.loans)

    @property
    def is_small(self) -> bool:
        return 0 < self.loans < MIN_LOANS


def mask(cell: Cell) -> int | str:
    """Valor publicable de una celda aislada."""
    return SMALL if cell.is_small else cell.value


def percentage(cell: Cell, total: Cell) -> float | None:
    """Porcentaje sin enmascarar: sirve para decidir y ordenar, no para publicar."""
    return 100.0 * cell.value / total.value if total.value else None


def mask_percentage(cell: Cell, total: Cell) -> float | str | None:
    """Porcentaje publicable. Con una celda o un total pequeños permitiría reconstruir el recuento."""
    if cell.is_small or total.is_small:
        return SMALL
    pct = percentage(cell, total)
    return None if pct is None else round(pct, 2)


def mask_row(
    cells: Mapping[str, Cell], total: Cell, avoid: Collection[str] = ()
) -> dict[str, int | str]:
    """Enmascara una fila cuyas celdas suman `total`, que se publica junto a ellas.

    Se ocultan celdas hasta que haya al menos dos y sumen `MIN_LOANS` préstamos. Con dos celdas de 1 préstamo no
    bastaría: su suma, 2, las delata. Los ceros siempre se muestran.

    `avoid` son las celdas que solo se ocultan como complemento si no queda otra, porque se publican en otra tabla.
    """
    result: dict[str, int | str] = {name: mask(cell) for name, cell in cells.items()}
    hidden = [name for name, cell in cells.items() if cell.is_small]
    if not hidden or total.is_small:
        return result  # con un total pequeño, todas sus celdas lo son y el total tampoco se publica

    candidates = sorted(
        (name for name, cell in cells.items() if cell.loans and not cell.is_small),
        key=lambda name: (name in avoid, cells[name].value),
    )
    for name in candidates:
        if len(hidden) >= 2 and sum(cells[n].loans for n in hidden) >= MIN_LOANS:
            break
        result[name] = COMPLEMENTARY
        hidden.append(name)
    return result
