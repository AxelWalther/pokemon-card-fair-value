"""Parquet storage, one folder per date. Files are written whole or not at all."""

import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def partition(data_dir: Path, dataset: str, date: str) -> Path:
    return data_dir / "raw" / dataset / f"date={date}" / "part.parquet"


def dates(data_dir: Path, dataset: str) -> list[str]:
    found = (data_dir / "raw" / dataset).glob("date=*/part.parquet")
    return sorted(p.parent.name.removeprefix("date=") for p in found)


def write(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, path)


def read(path: Path) -> pa.Table:
    # partitioning=None: "date" is already a column, do not add it again from the folder name
    return pq.read_table(path, partitioning=None)
