"""Consulta `scripts/oe_by_age_and_epoch.py` (decisión 73): épocas, ajuste por trimestre, reglas de lectura y supresión. Datos
sintéticos."""

import importlib.util
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from mortgage_stress_test.pd.config import load_phase2_config

REPO = Path(__file__).parents[1]
CONFIG = load_phase2_config(REPO / "configs" / "phase2.yaml")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


oe = _load("oe_by_age_and_epoch")
QUARTERS = [date(y, m, 1) for y in range(2002, 2026) for m in (3, 6, 9, 12) if date(y, m, 1) <= date(2025, 6, 1)]  # fmt: skip


def cells(age_effect, period_effect, weight=lambda day, age: 1000.0, segment="current"):
    """Celdas exactas: defaults = esperados x efecto de la edad x efecto del trimestre."""
    rows = [
        (day, segment, age, None, False, 100_000, weight(day, age) * age_effect(age) * period_effect(day), weight(day, age))
        for day in QUARTERS
        for age in range(11)
    ]  # fmt: skip
    return pl.DataFrame(
        rows, schema=["snapshot_date", "segment", "age_year", "in_forbearance", "no_hpi", "rows", "defaults", "expected"], orient="row"
    )  # fmt: skip


def crisis(day):
    return 3.0 if 2008 <= day.year <= 2010 else 1.0


def older_in_the_crisis(day, age):
    """Las edades 2 a 6 pesan mucho más justo en la crisis, como las cosechas de 2005-2007."""
    return 9000.0 if 2 <= age <= 6 and 2008 <= day.year <= 2010 else 500.0


def test_epochs_cover_every_quarter_once():
    found = oe.epochs(CONFIG)
    for day in QUARTERS:
        assert sum(start <= day <= end for start, end in found.values()) == 1, day
    assert list(found)[:3] == list(oe.DEVELOPMENT)
    assert found["crisis"] == (date(2007, 3, 1), date(2011, 12, 1))


def test_a_crisis_that_matches_an_age_is_not_read_as_age():
    """Sin efecto de edad, la curva sin ajustar sube en los años 2 a 6; la ajustada es plana."""
    curves = oe.age_curves(cells(lambda age: 1.0, crisis, older_in_the_crisis))
    assert curves["2-6"].raw / curves["1"].raw > 1.3
    for group in oe.AGE_GROUPS:
        assert curves[group].adjusted / curves["1"].adjusted == pytest.approx(1)
    assert oe.read_middle_years(curves).title == "apoyada"


def test_a_real_age_effect_survives_the_adjustment():
    def effect(age):
        return 0.5 if age == 0 else 1.0 if age == 1 else 1.4

    curves = oe.age_curves(cells(effect, crisis, older_in_the_crisis))
    assert curves["0"].adjusted / curves["1"].adjusted == pytest.approx(0.5)
    assert curves["2-6"].adjusted / curves["1"].adjusted == pytest.approx(1.4)
    # Sin confusión entre edad y crisis, ajustar no cambia nada.
    curves = oe.age_curves(cells(effect, crisis))
    assert curves["2-6"].adjusted == pytest.approx(curves["2-6"].raw)
    assert oe.read_middle_years(curves).title == "no apoyada"


@pytest.mark.parametrize(
    ("adjusted", "expected"),
    [
        (1.0, "apoyada"),
        (1.2, "apoyada"),  # quita justo la mitad
        (1.21, "en parte"),
        (1.3, "en parte"),  # justo un cuarto
        (1.31, "no apoyada"),
        (1.5, "no apoyada"),
    ],
)
def test_reading_of_the_middle_years(adjusted, expected):
    curves = {"1": oe.Curve(1.0, 1.0), "2-6": oe.Curve(1.4, adjusted)}
    assert oe.read_middle_years(curves).title == expected


def test_a_tiny_worsening_is_written_as_zero():
    """El ajuste sube un poco la curva: quita un -0,25 %, que se escribe 0 y no "-0"."""
    curves = {"1": oe.Curve(1.0, 1.0), "2-6": oe.Curve(1.4, 1.401)}
    found = oe.read_middle_years(curves)
    assert found.title == "no apoyada"
    assert found.detail.endswith("el ajuste quita el 0 %")


def test_without_a_rise_there_is_nothing_to_read():
    curves = {"1": oe.Curve(1.0, 1.0), "2-6": oe.Curve(0.9, 1.1)}
    assert oe.read_middle_years(curves).title == "sin lectura"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, "apoyada"),
        ({"OOT normal": (0.80, 500)}, "en parte"),  # 0,80 justo ya no es menor
        ({"crisis": (0.9, 500)}, "no apoyada"),
        ({"crisis": (0.9, 500), "OOT normal": (0.9, 500)}, "no apoyada"),
        ({"separacion": (1.5, 29)}, "apoyada"),  # con menos de 30 defaults no decide
        ({"separacion": (1.5, 30)}, "en parte"),
    ],
)
def test_reading_of_the_first_year(changes, expected):
    ratios = dict.fromkeys(oe.epochs(CONFIG), (0.6, 500)) | changes
    assert oe.read_first_year(ratios).title == expected


def run(tmp_path, table, capsys, variant="main"):
    path = tmp_path / "oe_cells" / f"variant={variant}" / "data.parquet"
    path.parent.mkdir(parents=True)
    table.with_columns(pl.col("defaults").round().cast(pl.Int64)).write_parquet(path)
    code = oe.main(["--processed-dir", str(tmp_path), "--config", str(REPO / "configs" / "phase2.yaml"), "--variant", variant])  # fmt: skip
    return code, capsys.readouterr()


def test_output_has_the_ratio_and_the_readings(tmp_path, capsys):
    def effect(age):
        return 0.5 if age == 0 else 1.0

    late = cells(effect, crisis, segment="delinquent").with_columns(
        defaults=pl.lit(1e6)
    )
    code, out = run(tmp_path, pl.concat([cells(effect, crisis), late]), capsys)
    assert code == 0
    out.out.encode("cp1252")
    line = next(x for x in out.out.splitlines() if x.startswith("crisis"))
    assert line.split()[-1] == "0.50"  # cociente del año 0, sin mezclar `delinquent`
    assert "Año 0: apoyada" in out.out and "Años 2 a 6:" in out.out


def test_small_cells_are_hidden(tmp_path, capsys):
    """En la separación, el año 0 tiene 6 defaults: se ocultan él, otro grupo y el cociente."""

    def weight(day, age):
        return 2.0 if age == 0 and day.year == 2019 and day.month < 12 else 1000.0

    code, out = run(tmp_path, cells(lambda age: 1.0, lambda day: 1.0, weight), capsys)
    line = next(x for x in out.out.splitlines() if x.startswith("separacion"))
    assert code == 0 and "<10" in line and "*" in line and line.split()[-1] == "-"


def test_missing_cells_return_2(tmp_path, capsys):
    assert oe.main(["--processed-dir", str(tmp_path), "--config", str(REPO / "configs" / "phase2.yaml")]) == 2  # fmt: skip
    assert "pd.score" in capsys.readouterr().err
