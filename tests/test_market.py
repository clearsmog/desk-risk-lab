import numpy as np
import pandas as pd

from desklab import build, db

from conftest import small_cfg


def ref_mid_at(lp_quotes, ticks):
    """Median of the LPs' latest mids at each client tick (the reference price)."""
    ticks = ticks.sort_values("ts")
    mids = []
    for _, q in lp_quotes.groupby("lp"):
        q = q.assign(mid=(q["bid"] + q["ask"]) / 2)[["ts", "symbol", "mid"]].sort_values("ts")
        mids.append(pd.merge_asof(ticks[["ts", "symbol"]], q, on="ts", by="symbol")["mid"])
    return ticks.assign(ref=np.nanmedian(np.array(mids), axis=0))


def in_windows(ts, windows, pad_ms=200):
    """True where ts falls inside any (ts_from, ts_to) window, padded on both sides."""
    pad = np.timedelta64(pad_ms, "ms")
    starts = np.sort(windows["ts_from"].to_numpy()) - pad
    ends = np.sort(windows["ts_to"].to_numpy()) + pad
    return np.searchsorted(starts, ts, side="right") > np.searchsorted(ends, ts, side="left")


def test_quotes_are_two_sided_and_ordered(world):
    for table in ("lp_quotes", "ticks"):
        df = world[table]
        assert (df["bid"] < df["ask"]).all(), table
        keys = ["symbol", "lp"] if table == "lp_quotes" else ["symbol"]
        assert (df.groupby(keys)["ts"].diff().dropna() > pd.Timedelta(0)).all(), table


def test_daily_volatility_matches_config(world):
    # one day is a single draw, so only check the order of magnitude
    for symbol, sym in world["cfg"]["symbols"].items():
        q = world["lp_quotes"].query("symbol == @symbol and lp == 'LP1'")
        mid = ((q["bid"] + q["ask"]) / 2).to_numpy()
        realised = np.sqrt((np.diff(np.log(mid)) ** 2).sum())
        assert 0.5 * sym["daily_vol"] < realised < 2.5 * sym["daily_vol"], symbol


def test_slow_lp_sends_nothing_during_a_freeze(world):
    stale = world["truth_feed"].query("kind == 'stale'")
    assert len(stale) > 20
    for symbol, w in stale.groupby("symbol"):
        q = world["lp_quotes"].query("symbol == @symbol and lp == 'LP3'")
        ts = q["ts"].to_numpy()
        inside = np.searchsorted(ts, w["ts_to"].to_numpy(), side="left") - np.searchsorted(
            ts, w["ts_from"].to_numpy(), side="left"
        )
        assert (inside == 0).all(), symbol


def test_client_feed_tracks_reference_except_in_labelled_episodes(world):
    for symbol, sym in world["cfg"]["symbols"].items():
        t = ref_mid_at(
            world["lp_quotes"].query("symbol == @symbol"), world["ticks"].query("symbol == @symbol")
        ).dropna()
        dev_pips = ((t["bid"] + t["ask"]) / 2 - t["ref"]).abs() / sym["pip"]
        labelled = in_windows(t["ts"].to_numpy(), world["truth_feed"].query("symbol == @symbol"))
        tolerance = 1.5 * sym["spread_pips"]
        # outside the episodes the only gaps are the LPs' own delays (under 100 ms) after a move
        off_outside = (dev_pips[~labelled] > tolerance).mean()
        off_inside = (dev_pips[labelled] > tolerance).mean()
        assert off_outside < 0.01, symbol
        assert off_inside > 10 * off_outside, symbol


def test_spread_widens_after_news(world):
    release = world["news_events"]["ts"].iloc[0]
    q = world["lp_quotes"].query("symbol == 'EURUSD' and lp == 'LP1'")
    spread = q["ask"] - q["bid"]
    before = spread[q["ts"].between(release - pd.Timedelta("1h"), release - pd.Timedelta("1min"))]
    after = spread[q["ts"].between(release, release + pd.Timedelta("20s"))]
    assert after.median() > 2 * before.median()


def test_same_seed_same_data(tmp_path, world):
    cfg = small_cfg()
    build.build_market(cfg, tmp_path / "again")
    for table in ("lp_quotes", "ticks"):
        again = pd.read_parquet(tmp_path / "again" / table)
        pd.testing.assert_frame_equal(again, world[table])

    cfg["sim"]["seed"] += 1
    build.build_market(cfg, tmp_path / "other")
    other = pd.read_parquet(tmp_path / "other" / "ticks")
    assert len(other) != len(world["ticks"]) or not other["bid"].equals(world["ticks"]["bid"])


def test_duckdb_has_every_table(world):
    with db.connect(world["db"]) as con:
        for table, rows in world["counts"].items():
            assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == rows
