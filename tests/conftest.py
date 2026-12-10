import copy

import pandas as pd
import pytest

from desklab import build, config, db


def small_cfg():
    """One day, two symbols, with a news release on that day."""
    cfg = copy.deepcopy(config.load("config.toml"))
    cfg["sim"]["days"] = 1
    cfg["symbols"] = {s: cfg["symbols"][s] for s in ("EURUSD", "XAUUSD")}
    cfg["news"] = [{"day": 1, "time": "13:30", "name": "US CPI", "importance": "high"}]
    return cfg


@pytest.fixture(scope="session")
def cfg():
    return small_cfg()


@pytest.fixture(scope="session")
def world(cfg, tmp_path_factory):
    """Build the small market once; return the config, folders and the tables as frames."""
    root = tmp_path_factory.mktemp("world")
    counts = build.build_market(cfg, root / "data")
    db.load(root / "data", root / "desk.duckdb")
    tables = {
        name: pd.read_parquet(root / "data" / name)
        for name in ("lp_quotes", "ticks")
    } | {
        name: pd.read_parquet(root / "data" / f"{name}.parquet")
        for name in ("symbols", "news_events", "truth_feed")
    }
    return {"cfg": cfg, "data": root / "data", "db": root / "desk.duckdb", "counts": counts, **tables}
