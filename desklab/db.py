"""DuckDB is the query store: every parquet table becomes a DuckDB table of the same name."""

from pathlib import Path

import duckdb


def connect(db_path="desk.duckdb", read_only=True):
    return duckdb.connect(str(db_path), read_only=read_only)


def load(data_dir, db_path="desk.duckdb"):
    """(Re)create one table per parquet file or folder in data_dir. Returns row counts."""
    counts = {}
    with duckdb.connect(str(db_path)) as con:
        for p in sorted(Path(data_dir).iterdir()):
            source = f"{p}/*.parquet" if p.is_dir() else str(p)
            con.execute(
                f"CREATE OR REPLACE TABLE {p.stem} AS SELECT * FROM read_parquet('{source}')"
            )
            counts[p.stem] = con.execute(f"SELECT count(*) FROM {p.stem}").fetchone()[0]
    return counts
