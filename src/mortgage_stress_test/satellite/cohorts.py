"""Grupos de cosecha de la etapa 1 (decisión 77) y sus parejas para la sensibilidad (SPEC_fase3 §12, P5).

**Por qué se agrupa.** `cosecha = periodo − edad`: con un efecto libre por cada una de las tres, se puede sumar una tendencia
a una y restarla de las otras sin que cambie ninguna predicción. Los datos no eligen, así que hay que imponer un supuesto: aquí,
que dentro de cada grupo todas las cosechas son iguales. La sensibilidad "de dos en dos" relaja el supuesto a la mitad.

**Por qué las parejas van dentro de cada grupo.** Si cruzaran un corte (2019 con 2020), la sensibilidad cambiaría a la vez el
detalle y los cortes, y no se sabría a cuál atribuir la diferencia.

Las etiquetas solo usan caracteres de cp1252, para poder escribirlas en la terminal de Windows.
"""

from bisect import bisect_left
from collections.abc import Sequence


def _span(first: int, last: int) -> str:
    """`2003-04`, `1999-2000` (cambia de siglo) o `2019` si el grupo es de un solo año."""
    if first == last:
        return str(first)
    end = f"{last % 100:02d}" if first // 100 == last // 100 else str(last)
    return f"{first}-{end}"


def group_label(vintage: int, upper_years: Sequence[int]) -> str:
    """Grupo principal de una cosecha. `upper_years` es el último año de cada grupo salvo el último, que no tiene fin."""
    index = bisect_left(upper_years, vintage)
    if index == 0:
        return f"<={upper_years[0]}"
    if index == len(upper_years):
        return f"{upper_years[-1] + 1}+"
    return _span(upper_years[index - 1] + 1, upper_years[index])


def pair_label(vintage: int, upper_years: Sequence[int], first_vintage: int) -> str:
    """Pareja de una cosecha dentro de su grupo principal, contando desde el primer año del grupo. Si al grupo le sobra un
    año, va solo. `first_vintage` es la primera cosecha de los datos: el primer año del grupo abierto por abajo."""
    index = bisect_left(upper_years, vintage)
    first = first_vintage if index == 0 else upper_years[index - 1] + 1
    start = first + 2 * ((vintage - first) // 2)
    end = start + 1 if index == len(upper_years) else min(start + 1, upper_years[index])
    return _span(start, end)
