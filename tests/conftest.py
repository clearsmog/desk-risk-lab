import copy

import pandas as pd
import pytest

from desklab import alerts, build, config, db


def small_cfg():
    """One day, two symbols, with a news release on that day."""
    cfg = copy.deepcopy(config.load("config.toml"))
    cfg["sim"]["days"] = 1
    cfg["symbols"] = {s: cfg["symbols"][s] for s in ("EURUSD", "XAUUSD")}
    cfg["news"] = [{"day": 1, "time": "13:30", "name": "US CPI", "importance": "high"}]
    # a low limit, so that the house has to hedge within one day
    cfg["symbols"]["XAUUSD"]["limit_usd"] = 1_000_000
    return cfg


@pytest.fixture(scope="session")
def cfg():
    return small_cfg()


@pytest.fixture(scope="session")
def world(cfg, tmp_path_factory):
    """Build the small market and its client flow once; return the config, folders and the tables as frames."""
    root = tmp_path_factory.mktemp("world")
    counts = build.build_market(cfg, root / "data") | build.build_flow(cfg, root / "data")
    db.load(root / "data", root / "desk.duckdb")
    alerts.store(cfg, root / "desk.duckdb")
    tables = {
        name: pd.read_parquet(root / "data" / name)
        for name in ("lp_quotes", "ticks")
    } | {
        name: pd.read_parquet(root / "data" / f"{name}.parquet")
        for name in ("symbols", "news_events", "truth_feed", "accounts", "orders", "deals",
                     "lp_fills", "truth_accounts", "truth_deals",
                     "margin_events", "balance_ops", "margin_tiers")
    }
    return {"cfg": cfg, "data": root / "data", "db": root / "desk.duckdb", "counts": counts, **tables}
