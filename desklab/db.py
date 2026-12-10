"""DuckDB is the query store. Every check is a .sql file in sql/, run through run()."""

import re
from datetime import timedelta
from pathlib import Path

import duckdb

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def connect(db_path="desk.duckdb", read_only=True):
    return duckdb.connect(str(db_path), read_only=read_only)


def load(data_dir, db_path="desk.duckdb"):
    """(Re)create one table per parquet file or folder in data_dir, then the views."""
    counts = {}
    with duckdb.connect(str(db_path)) as con:
        for p in sorted(Path(data_dir).iterdir()):
            source = f"{p}/*.parquet" if p.is_dir() else str(p)
            con.execute(
                f"CREATE OR REPLACE TABLE {p.stem} AS SELECT * FROM read_parquet('{source}')"
            )
            counts[p.stem] = con.execute(f"SELECT count(*) FROM {p.stem}").fetchall()[0][0]
        con.execute(sql_text("00_views"))
        first, last = period(con)
        store(con, "feed_faults", run(con, "08", from_ts=first, to_ts=last + timedelta(seconds=1)))
    return counts


def store(con, table, df):
    """Save a DataFrame as a table (needs a connection opened with read_only=False)."""
    con.register("incoming", df)
    con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM incoming")
    con.unregister("incoming")


def sql_text(name):
    """The text of sql/<name>.sql. A number prefix is enough: '04' finds 04_markout.sql."""
    path = SQL_DIR / f"{name}.sql"
    if not path.exists():
        path = next(SQL_DIR.glob(f"{name}_*.sql"))
    return path.read_text()


def run(con, name, **params):
    """Run one check and return a DataFrame. Only the $parameters the file uses are passed."""
    text = sql_text(name)
    used = set(re.findall(r"\$(\w+)", text))
    return con.execute(text, {k: params[k] for k in used}).df()


def period(con):
    """(first, last) timestamp of the client feed."""
    return con.execute("SELECT min(ts), max(ts) FROM ticks").fetchall()[0]
