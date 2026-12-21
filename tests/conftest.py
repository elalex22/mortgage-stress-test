"""Configuración común de pytest.

Un módulo de tests puede declarar `SLOW_FIXTURES = {...}`: todo test que use, directa o indirectamente, alguna de
esas fixtures se marca como `slow` y el hook Stop lo salta (`-m "not slow"`).

Hace falta este hook porque pytest no admite marcas en las fixtures: `@pytest.mark.slow` sobre una fixture no
tiene efecto (y pytest 9 lo rechaza). Lo lento es preparar la fixture, así que la marca debe llegar a cada test
que la usa; `item.fixturenames` ya incluye las fixtures de las que depende cada fixture.
"""

import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        slow = (
            getattr(item.module, "SLOW_FIXTURES", ()) if hasattr(item, "module") else ()
        )
        if slow and set(getattr(item, "fixturenames", ())) & set(slow):
            item.add_marker(pytest.mark.slow)
