"""Entorno de ingesta para los tests: raw sintético, interim temporal y lectura del resultado."""

from datetime import date
from pathlib import Path

import duckdb
from fixtures.sflld import SyntheticLoan, write_sample

from mortgage_stress_test.data.config import Config
from mortgage_stress_test.data.ingest import IngestReport, ingest

CONFIG = Config(
    performance_cutoff=date(2026, 6, 1),
    vintage_set="dev",
    vintages_dev=(2010,),
    vintages_full=(2010, 2011),
    max_null_pct_key_fields=10.0,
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
