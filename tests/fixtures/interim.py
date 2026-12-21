"""Entorno de ingesta para los tests: raw sintético, interim temporal y lectura del resultado."""

from datetime import date
from pathlib import Path

import duckdb
from fixtures.sflld import SyntheticLoan, write_sample

from mortgage_stress_test.data.config import Config, TargetConfig
from mortgage_stress_test.data.ingest import IngestReport, ingest

# Valores por defecto de SPEC §6. Están escritos aquí y no leídos de configs/, para que un cambio en el YAML del
# repositorio no altere en silencio lo que comprueban los tests.
TARGET = TargetConfig(
    snapshot_frequency="quarterly",
    horizon_months=12,
    representative_from=None,
    sensitivity_from=None,
    dpd_threshold=3,
    default_zbc=("02", "03", "09", "15"),
    ambiguous_exit_zbc=("16", "96"),
    max_unknown_months=2,
    prior_default_policy="absorbing",
    exempt_assistance_plans=("F",),
    exempt_disaster=True,
    exclude_harp=False,
    exempt_forbearance={"main": True, "strict": False},
)

CONFIG = Config(
    performance_cutoff=date(2026, 6, 1),
    vintage_set="dev",
    vintages_dev=(2010,),
    vintages_full=(2010, 2011),
    max_null_pct_key_fields=10.0,
    max_orig_without_perf_pct=0.5,
    max_loans_with_gaps_pct=1.0,
    max_unknown_status_pct=1.0,
    max_disappeared_pct=0.5,
    max_wrong_loss_sign_pct=5.0,
    max_loan_id_mismatch_pct=0.05,
    target=TARGET,
)


class Workspace:
    def __init__(self, root: Path) -> None:
        self.raw = root / "raw"
        self.interim = root / "interim"

    def write(self, *loans: SyntheticLoan, vintage: int = 2010) -> tuple[Path, Path]:
        """Escribe los ficheros raw de un vintage con la misma estructura de carpetas que `data/raw`."""
        directory = self.raw / f"sample_{vintage}"
        directory.mkdir(parents=True, exist_ok=True)
        return write_sample(directory, vintage, loans)

    def ingest(self, *vintages: int) -> IngestReport:
        return ingest(CONFIG, vintages or (2010,), self.raw, self.interim)

    def rows(self, dataset: str, where: str = "true") -> list[dict]:
        """Lee un dataset de interim como lo harán los pasos siguientes, con `vintage` como columna."""
        with duckdb.connect() as connection:
            cursor = connection.execute(
                f"SELECT * FROM read_parquet($path, hive_partitioning = true) WHERE {where} ORDER BY ALL",
                {"path": str(self.interim / dataset / "*" / "*.parquet")},
            )
            names = [column[0] for column in cursor.description]
            return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def files(self) -> list[str]:
        return sorted(
            p.relative_to(self.interim).as_posix() for p in self.interim.rglob("*")
        )


def controls(issues) -> list[str]:
    return [issue.control for issue in issues]
