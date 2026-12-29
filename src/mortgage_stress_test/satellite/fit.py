"""Etapa 2 del satélite: el índice del ciclo sobre la macro (docs/SPEC_fase3.md §4 a §6 y §8).

    uv run python -m mortgage_stress_test.satellite.fit

Por segmento, `z = β0 + β1·nivel del paro + β2·cambio del paro + β3·crecimiento del precio + ε` sobre los 86 trimestres. El
principal no se elige: es ese. Las sensibilidades se publican todas y ninguna puede sustituirlo. Después se aplican los
criterios y, si fallan, el repliegue escrito de antemano. Al final, el contraste por estado y el informe.

Lee `index_by_quarter_{main,strict}.csv` y `age_cohort_effects_main.csv` (de `satellite.index`), las series de
`data/external/` y las celdas estatales de `pd.score`: ni préstamos ni recuentos en las salidas.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from pathlib import Path

import numpy as np
import polars as pl

from mortgage_stress_test.data.config import ConfigError
from mortgage_stress_test.data.quality_report import write_table
from mortgage_stress_test.data.target import VARIANTS
from mortgage_stress_test.pd.config import SEGMENTS
from mortgage_stress_test.pd.train import text_writer, write_files
from mortgage_stress_test.satellite.config import (
    MAIN_VARIABLES,
    Phase3Config,
    load_phase3_config,
)
from mortgage_stress_test.satellite.criteria import (
    PRICE,
    UNEMPLOYMENT,
    BlockResult,
    Check,
    coefficient_checks,
    ladder,
    use_tests,
)
from mortgage_stress_test.satellite.glm import FitError
from mortgage_stress_test.satellite.index import (
    INDEX_HEADER,
    SPECIFICATIONS,
    IndexDataError,
    _table,
    excluded_quarters,
    quarters_between,
)
from mortgage_stress_test.satellite.inference import Estimate, estimate
from mortgage_stress_test.satellite.macro import (
    SENSITIVITY_WINDOWS,
    MacroData,
    MacroDataError,
    MissingSeriesError,
    load_macro,
    macro_variables,
    quarter_of,
    scenario_series,
)
from mortgage_stress_test.satellite.report import ReportData, index_fit_figure, render
from mortgage_stress_test.satellite.state import (
    MissingStateInputError,
    StateDataError,
    load_state_inputs,
    state_contrast,
)

SCENARIOS = ("baseline", "severely_adverse")
# El orden de las filas de coefficients.csv: cada término, con sus especificaciones seguidas.
TERMS = ("const", "lagged_z", *MAIN_VARIABLES, "gdp_growth", "mortgage_rate_change", "bbb_spread")  # fmt: skip
COEFFICIENT_HEADER = (
    "segment", "term", "specification", "n", "coefficient", "low", "high", "decided_by", "lag", "nw_error", "nw_low",
    "nw_high", "boot_error", "boot_low", "boot_high",
)  # fmt: skip
CRITERIA_HEADER = ("step", "specification", "segment", "criterion", "check", "value", "limit", "passed")  # fmt: skip
BLOCK_HEADER = (
    "step", "specification", "segment", "block_start", "block_end", "crisis", "train_quarters", "test_quarters",
    "model_error", "reference_error",
)  # fmt: skip
RESIDUAL_HEADER = ("specification", "segment", "snapshot_date", "z", "fitted", "residual", "excluded", "in_sample")  # fmt: skip
ANCHOR_HEADER = ("specification", "segment", "r0", "quarters")
VERDICT_HEADER = ("segment", "specification", "step", "status")
STATE_HEADER = (
    "segment", "term", "version", "coefficient", "std_error", "low", "high", "national", "national_low",
    "national_high",
)  # fmt: skip


class MissingIndexError(FileNotFoundError):
    """No está el índice del ciclo (código 2)."""


@dataclass(frozen=True, slots=True)
class Specification:
    """Una regresión. Las sensibilidades son constantes del código: §10 no tiene claves para ellas (§12, P8)."""

    name: str
    variables: tuple[str, ...]
    window: tuple[int, int]
    index: str = "main"  # la especificación de la etapa 1
    dynamics: str | None = None  # "lagged" o "differences"
    start: date | None = None
    variant: str = "main"

    @property
    def anchored(self) -> bool:
        """La dinámica y las diferencias arrancan en el último dato: no se anclan (§12, P7)."""
        return self.dynamics is None


def specifications(config: Phase3Config) -> list[Specification]:
    """El principal y sus sensibilidades (§4.3). `strict` y `no_price` dependen del veredicto y se añaden después."""
    variables, window = config.satellite.variables, config.satellite.window
    main = Specification("main", variables, window)
    found = [main]
    found += [replace(main, name=n, index=n) for n in SPECIFICATIONS["main"][1:]]
    found += [replace(main, name=f"window_{n}", window=w) for n, w in SENSITIVITY_WINDOWS.items()]  # fmt: skip
    found.append(replace(main, name="lagged_index", dynamics="lagged"))
    found.append(replace(main, name="differences", dynamics="differences"))
    for name, dropped in (("only_change", UNEMPLOYMENT[0]), ("only_level", UNEMPLOYMENT[1])):  # fmt: skip
        found.append(replace(main, name=name, variables=tuple(v for v in variables if v != dropped)))  # fmt: skip
    for name in config.satellite.alternatives:
        if name == "gdp_growth":  # sustituye a las dos del paro
            chosen = (name, *(v for v in variables if v not in UNEMPLOYMENT))
        else:  # se añade al principal
            chosen = (*variables, name)
        found.append(replace(main, name=name, variables=chosen))
    if (start := config.sensitivity_from) is not None:  # solo la etapa 2 (§12, P4)
        found.append(replace(main, name=f"from_{start.year}", start=start))
    return found


# --- Datos ----------------------------------------------------------------------------------------------------------


def read_index(report_dir: Path, variant: str, config: Phase3Config) -> pl.DataFrame:
    """El índice de una variante, comprobando que es el de esta configuración: ni le faltan trimestres ni se excluyeron
    otros."""
    path = report_dir / f"index_by_quarter_{variant}.csv"
    if not path.is_file():
        raise MissingIndexError(
            f"No existe {path}: ejecuta antes uv run python -m mortgage_stress_test.satellite.index --variant {variant}"
        )
    try:
        index = pl.read_csv(
            path,
            schema_overrides={"snapshot_date": pl.Date, "z": pl.Float64, "excluded": pl.Boolean},
        )  # fmt: skip
    except pl.exceptions.PolarsError as error:
        raise IndexDataError(f"{path.name}: fichero no válido ({error})") from None
    if tuple(index.columns) != INDEX_HEADER:
        raise IndexDataError(
            f"{path.name}: las columnas deben ser {list(INDEX_HEADER)}"
        )
    wanted = quarters_between(config.representative_from, config.validation.blocks[-1].end)  # fmt: skip
    for specification in SPECIFICATIONS[variant]:
        left_out = set(excluded_quarters(config, specification))
        for segment in SEGMENTS:
            own = index.filter(
                pl.col("specification") == specification, pl.col("segment") == segment
            ).sort("snapshot_date")
            days = own["snapshot_date"].to_list()
            if wrong := sorted(set(days) ^ set(wanted)):
                raise IndexDataError(
                    f"{path.name}, {specification}, {segment}: no coinciden los trimestres (p. ej. {wrong[0]:%Y-%m})"
                )
            marked = set(own.filter(pl.col("excluded"))["snapshot_date"])
            if len(days) != len(wanted) or marked != left_out & set(wanted):
                raise IndexDataError(
                    f"{path.name}, {specification}, {segment}: los trimestres excluidos no son los de la configuración"
                )
    return index


def segment_data(
    index: pl.DataFrame,
    macro: MacroData,
    specification: Specification,
    segment: str,
) -> pl.DataFrame:
    """`qidx, snapshot_date, z, excluded` y las variables macro de la especificación, un trimestre por fila."""
    observed = macro_variables(macro.observed, specification.window)
    # El paro y los precios de la historia de la Fed no entran: el principal se estima con FRED (§2).
    history = macro.history.select("qidx", "gdp_growth", "mortgage_rate", "spread")
    variables = observed.join(
        macro_variables(history, specification.window), on="qidx", how="full", coalesce=True
    )  # fmt: skip
    own = index.filter(
        pl.col("specification") == specification.index, pl.col("segment") == segment
    ).sort("snapshot_date")
    days = own["snapshot_date"].to_list()
    return (
        own.select("snapshot_date", "z", "excluded")
        .with_columns(qidx=pl.Series([quarter_of(d) for d in days], dtype=pl.Int32))
        .join(variables.select("qidx", *specification.variables), on="qidx", how="left")
        .sort("qidx")
    )


@dataclass(frozen=True, slots=True)
class Design:
    """La regresión de una especificación: una fila por trimestre con todo lo necesario para ajustar."""

    terms: tuple[str, ...]
    quarters: np.ndarray
    days: list[date]
    z: np.ndarray
    y: np.ndarray
    X: np.ndarray
    base: np.ndarray  # lo que se suma a X·β para volver al nivel de z (el z anterior, en las diferencias)
    excluded: np.ndarray
    in_sample: np.ndarray


def build_design(data: pl.DataFrame, specification: Specification) -> Design:
    """Monta `y` y `X`. En la dinámica y en las diferencias solo estima con dos trimestres seguidos de la muestra, así que
    la primera observación tras un hueco se descarta (T06)."""
    names = specification.variables
    data = data.sort("qidx")
    before = (
        pl.col("qidx").diff() == 1
    )  # el anterior es el trimestre de calendario anterior
    lagged = data.with_columns(
        z_prev=pl.when(before).then(pl.col("z").shift(1)),
        excluded_prev=pl.col("excluded").shift(1).fill_null(True),
        **{f"{n}_prev": pl.when(before).then(pl.col(n).shift(1)) for n in names},
    )
    needed = ["z", *names]
    if specification.dynamics is not None:
        needed.append("z_prev")
    if specification.dynamics == "differences":
        needed += [f"{n}_prev" for n in names]
    usable = lagged.drop_nulls(needed)

    z = usable["z"].to_numpy()
    levels = usable.select(names).to_numpy()
    constant = np.ones((usable.height, 1))
    base = np.zeros(usable.height)
    if specification.dynamics == "differences":  # sin constante (§12, P16)
        base = usable["z_prev"].to_numpy()
        terms, X = names, levels - usable.select(f"{n}_prev" for n in names).to_numpy()
    elif specification.dynamics == "lagged":
        previous = usable["z_prev"].to_numpy()[:, None]
        terms, X = (
            ("const", "lagged_z", *names),
            np.hstack([constant, previous, levels]),
        )
    else:
        terms, X = ("const", *names), np.hstack([constant, levels])

    excluded = usable["excluded"].to_numpy()
    in_sample = ~excluded
    if specification.dynamics is not None:
        in_sample &= ~usable["excluded_prev"].to_numpy()
    days = usable["snapshot_date"].to_list()
    if specification.start is not None:
        in_sample &= np.array([d >= specification.start for d in days])
    return Design(
        terms=terms,
        quarters=usable["qidx"].to_numpy(),
        days=days,
        z=z,
        y=z - base,
        X=X,
        base=base,
        excluded=excluded,
        in_sample=in_sample,
    )


def scenario_designs(
    config: Phase3Config, macro: MacroData, variables: tuple[str, ...]
) -> dict[str, np.ndarray]:
    """Las matrices de base y adverso desde 2025T4, en los trimestres con la ventana completa (§12, P11)."""
    window = config.satellite.window
    jump = quarter_of(config.scenarios.jump_off)
    last = quarter_of(config.scenarios.last_quarter) - window[1]
    found = {}
    for name in SCENARIOS:
        frame = macro_variables(scenario_series(config, macro, name), window).filter(
            pl.col("qidx").is_between(jump, last)
        )
        levels = frame.sort("qidx").select(variables).to_numpy()
        if len(levels) != last - jump + 1 or np.isnan(levels).any():
            raise MacroDataError(f"escenario {name}: faltan trimestres de la senda")
        found[name] = np.hstack([np.ones((len(levels), 1)), levels])
    return found


# --- Estimación ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fit:
    specification: Specification
    segment: str
    design: Design
    estimate: Estimate

    @property
    def fitted(self) -> np.ndarray:
        return self.design.base + self.design.X @ self.estimate.coefficients


@dataclass(frozen=True, slots=True)
class Results:
    fits: list[Fit]
    verdicts: dict[str, tuple[str, int]]
    evaluations: list[tuple[int, str, str, Sequence[Check]]]
    blocks: list[tuple[int, str, str, BlockResult]]


def fit_all(
    config: Phase3Config, macro: MacroData, indexes: dict[str, pl.DataFrame]
) -> Results:
    """El principal y sus sensibilidades, los criterios, el repliegue y, con lo que salga, `strict`."""

    def fit(specification: Specification, segment: str) -> Fit:
        data = segment_data(indexes[specification.variant], macro, specification, segment)  # fmt: skip
        design = build_design(data, specification)
        sample = design.in_sample
        try:
            found = estimate(
                design.y[sample], design.X[sample], design.quarters[sample], design.terms, config.satellite
            )  # fmt: skip
        except FitError as error:
            raise FitError(f"{specification.name}, {segment}: {error}") from None
        return Fit(specification, segment, design, found)

    fits = [fit(s, segment) for s in specifications(config) for segment in SEGMENTS]
    principal = specifications(config)[0]
    without_price = replace(
        principal, name="no_price", variables=tuple(v for v in principal.variables if v != PRICE)
    )  # fmt: skip
    blocks: list[tuple[int, str, str, BlockResult]] = []

    def evaluate(segment: str, name: str) -> list[Check]:
        if name == principal.name:
            own = next(f for f in fits if f.specification == principal and f.segment == segment)  # fmt: skip
        else:
            own = fit(without_price, segment)
            fits.append(own)
        design, sample = own.design, own.design.in_sample
        checks = coefficient_checks(own.estimate.values(), own.estimate.lower_bounds())
        used, own_blocks = use_tests(
            design.quarters[sample],
            design.z[sample],
            design.X[sample],
            scenario_designs(config, macro, own.specification.variables),
            config.validation,
        )
        step = 1 if name == principal.name else 2
        blocks.extend((step, name, segment, b) for b in own_blocks)
        return checks + used

    verdicts, evaluations = ladder(evaluate)
    for segment, (used, _) in verdicts.items():
        if used == "fallback":
            continue  # `strict` sigue lo que decida `main`, también el repliegue (§12, P10)
        chosen = principal if used == principal.name else without_price
        fits.append(fit(replace(chosen, name="strict", variant="strict"), segment))
    return Results(fits, verdicts, evaluations, blocks)


# --- Salidas -------------------------------------------------------------------------------------------------------


def coefficient_frame(config: Phase3Config, fits: list[Fit]) -> pl.DataFrame:
    """Una fila por segmento, término y especificación; `low` y `high` son los del intervalo que decide."""
    report = config.satellite.newey_west_report
    header = [*COEFFICIENT_HEADER, *(f"nw{lag}_{k}" for lag in report for k in ("error", "low", "high"))]  # fmt: skip
    order = list(dict.fromkeys([f.specification.name for f in fits]))
    rows = []
    for found in fits:
        result = found.estimate
        for position, term in enumerate(result.terms):
            decided, method = result.decision(position)
            newey, boot = result.newey_west[result.decision_lag][position], result.bootstrap[position]  # fmt: skip
            row = [
                found.segment, term, found.specification.name, result.n, float(result.coefficients[position]),
                decided.low, decided.high, method, result.decision_lag, newey.error, newey.low, newey.high,
                boot.error, boot.low, boot.high,
            ]  # fmt: skip
            for lag in report:
                other = result.newey_west[lag][position]
                row += [other.error, other.low, other.high]
            key = (SEGMENTS.index(found.segment), TERMS.index(term), order.index(found.specification.name))  # fmt: skip
            rows.append((key, row))
    return pl.DataFrame([row for _, row in sorted(rows)], schema=header, orient="row", infer_schema_length=None)  # fmt: skip


def residual_rows(fits: list[Fit]) -> list[dict]:
    """Ajustado y residuo de todos los trimestres, también los que no estiman (2019-2021 y, según la especificación,
    los anteriores a su inicio): en los excluidos es la diferencia con lo predicho (§3)."""
    rows = []
    for found in fits:
        design, fitted = found.design, found.fitted
        for i, day in enumerate(design.days):
            rows.append(
                {
                    "specification": found.specification.name, "segment": found.segment, "snapshot_date": day,
                    "z": float(design.z[i]), "fitted": float(fitted[i]), "residual": float(design.z[i] - fitted[i]),
                    "excluded": bool(design.excluded[i]), "in_sample": bool(design.in_sample[i]),
                }
            )  # fmt: skip
    return rows


def anchor_rows(config: Phase3Config, fits: list[Fit]) -> list[dict]:
    """`r0`: el residuo medio de los últimos snapshots, que §7.3 desvanece en la proyección."""
    period = config.scenarios.anchor_observed
    rows = []
    for found in fits:
        if not found.specification.anchored:
            continue
        design = found.design
        recent = np.array([period.start <= d <= period.end for d in design.days])
        residuals = (design.z - found.fitted)[recent]
        rows.append(
            {"specification": found.specification.name, "segment": found.segment,
             "r0": float(residuals.mean()), "quarters": int(recent.sum())}
        )  # fmt: skip
    return rows


def price_correlation(config: Phase3Config, macro: MacroData, fits: list[Fit]) -> float:
    """Entre el crecimiento del precio de FHFA y el del Z.1 de la Fed, en los trimestres que estiman el principal (§9)."""
    window = config.satellite.window
    fhfa = macro_variables(macro.observed.select("qidx", "hpi"), window)
    fed = macro_variables(macro.history.select("qidx", "hpi"), window)
    sample = fits[0].design.quarters[fits[0].design.in_sample]
    both = fhfa.join(fed, on="qidx", suffix="_fed").filter(pl.col("qidx").is_in(sample.tolist())).drop_nulls().sort("qidx")  # fmt: skip
    return float(np.corrcoef(both["hpi_growth"].to_numpy(), both["hpi_growth_fed"].to_numpy())[0, 1])  # fmt: skip


def next_to_national(state: list[dict], fits: list[Fit]) -> list[dict]:
    """Cada coeficiente estatal, con el nacional del principal al lado (§5)."""
    national = {f.segment: f.estimate for f in fits if f.specification.name == "main"}
    rows = []
    for row in state:
        found = national[row["segment"]]
        position = found.terms.index(row["term"])
        interval = found.decision(position)[0]
        rows.append(
            row | {"national": float(found.coefficients[position]), "national_low": interval.low,
                   "national_high": interval.high}
        )  # fmt: skip
    return rows


def publish(
    config: Phase3Config,
    macro: MacroData,
    results: Results,
    state: list[dict],
    report_dir: Path,
) -> tuple[Path, ...]:
    """Escribe todas las salidas o ninguna."""
    criteria = [
        {
            "step": step, "specification": name, "segment": segment, "criterion": c.criterion, "check": c.check,
            "value": c.value, "limit": c.limit, "passed": bool(c.passed),
        }
        for step, name, segment, checks in results.evaluations
        for c in checks
    ]  # fmt: skip
    block_rows = [
        {
            "step": step, "specification": name, "segment": segment, "block_start": b.block.start,
            "block_end": b.block.end, "crisis": b.crisis, "train_quarters": b.train_quarters,
            "test_quarters": b.test_quarters, "model_error": b.model_error, "reference_error": b.reference_error,
        }
        for step, name, segment, b in results.blocks
    ]  # fmt: skip
    verdict = [
        {"segment": segment, "specification": used, "step": step,
         "status": "rechazado" if used == "fallback" else "aceptado"}
        for segment, (used, step) in results.verdicts.items()
    ]  # fmt: skip
    data = ReportData(
        coefficients=coefficient_frame(config, results.fits),
        criteria=criteria,
        blocks=block_rows,
        residuals=residual_rows(results.fits),
        anchors=anchor_rows(config, results.fits),
        verdict=verdict,
        state=next_to_national(state, results.fits),
        price_correlation=price_correlation(config, macro, results.fits),
    )
    tables = {
        "coefficients.csv": (data.coefficients, tuple(data.coefficients.columns)),
        "criteria.csv": (criteria, CRITERIA_HEADER),
        "block_validation.csv": (block_rows, BLOCK_HEADER),
        "residuals.csv": (data.residuals, RESIDUAL_HEADER),
        "anchor.csv": (data.anchors, ANCHOR_HEADER),
        "verdict.csv": (verdict, VERDICT_HEADER),
        "state_contrast.csv": (data.state, STATE_HEADER),
    }
    files = {}
    for name, (content, header) in tables.items():
        frame = content if isinstance(content, pl.DataFrame) else pl.DataFrame(content, infer_schema_length=None)  # fmt: skip
        files[report_dir / name] = partial(write_table, _table(frame, header))
    files[report_dir / "satellite_report.md"] = text_writer(render(data))
    files[report_dir / "index_fit.png"] = partial(
        index_fit_figure, config, data.residuals, verdict
    )
    write_files(files)
    return tuple(files)


# --- Terminal ------------------------------------------------------------------------------------------------------


def _summary(results: Results, files: tuple[Path, ...]) -> None:
    print("Etapa 2 del satélite:")
    for segment, (used, step) in results.verdicts.items():
        status = "rechazado" if used == "fallback" else "aceptado"
        failed = sorted(
            {c.criterion for s, _, own, checks in results.evaluations if own == segment and s == step
             for c in checks if not c.passed}
        )  # fmt: skip
        detail = f"; fallan {', '.join(failed)}" if failed else ""
        print(f"  {segment:<11}{status}, usa {used} (paso {step}{detail})")
    for path in files:
        print(f"  {path}")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m mortgage_stress_test.satellite.fit",
        description="Etapa 2 del satélite: regresión, criterios, contraste por estado e informe (SPEC_fase3 §4-§6).",
    )
    parser.add_argument("--config", type=Path, default=Path("configs/phase3.yaml"))
    parser.add_argument("--external-dir", type=Path, default=Path("data/external"))
    parser.add_argument("--processed-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/satellite"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """0 publica (también un rechazo, §6.3); 1 los datos no cumplen la spec; 2 falta una entrada."""
    args = _parse_args(argv)
    try:
        config = load_phase3_config(args.config)
        indexes = {v: read_index(args.report_dir, v, config) for v in VARIANTS}
        macro = load_macro(config, args.external_dir)
        states = load_state_inputs(
            config, args.processed_dir, args.external_dir, args.report_dir
        )
        results = fit_all(config, macro, indexes)
        files = publish(
            config, macro, results, state_contrast(config, states), args.report_dir
        )
    except (
        ConfigError,
        MissingIndexError,
        MissingSeriesError,
        MissingStateInputError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except (IndexDataError, MacroDataError, StateDataError, FitError) as error:
        print(f"Error en los datos: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(
            f"Error: no se pudo leer o escribir ({error.strerror}). ¿Hay algún fichero abierto?",
            file=sys.stderr,
        )
        return 2
    _summary(results, files)
    return 0


if __name__ == "__main__":
    sys.exit(main())
