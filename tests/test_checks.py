import copy

import numpy as np
import pandas as pd
import pytest

from desklab import db, detect


@pytest.fixture(scope="module")
def con(world):
    with db.connect(world["db"]) as c:
        yield c


@pytest.fixture(scope="module")
def window(con):
    first, last = db.period(con)
    account = con.execute("SELECT min(account) FROM trades").fetchall()[0][0]
    return {"from_ts": first, "to_ts": last, "as_of": last, "account": account}


def test_every_check_runs(con, world, window):
    extra = {"call": 1.0, "stop_out": 0.5, "symbol": "XAUUSD", "gap_pct": 3, **world["cfg"]["flags"]}
    for name in ("01", "01b", "01c", "01d", "02", "03", "03b", "03d", "04", "04b", "05", "06", "07", "07b", "07c",
                 "08", "08b", "10", "10b", "10c", "11b", "14", "16"):
        assert len(db.run(con, name, **window, **extra)) > 0, name


def test_trades_view_matches_deal_profit_on_hedging_accounts(con):
    df = con.execute(
        """
        SELECT t.pnl_usd, d.profit
        FROM trades t
        JOIN accounts a ON a.login = t.account AND a.margin_mode = 'hedging'
        JOIN deals d ON d.position_id = t.position_id AND d.entry = 'out'
        """
    ).df()
    assert len(df) > 1000
    assert np.allclose(df["pnl_usd"], df["profit"], atol=0.011)


def test_trades_view_on_netting_accounts(con):
    # realised profit: the round trips add up to the profit booked on the deals,
    # for every account and symbol that ended flat
    df = con.execute(
        """
        WITH d AS (
            SELECT login, symbol, sum(profit) AS profit, round(sum(side * lots), 2) AS net_lots, count(*) AS n
            FROM deals JOIN accounts USING (login)
            WHERE margin_mode = 'netting' GROUP BY login, symbol
        ),
        t AS (
            SELECT account, symbol, sum(pnl_usd) AS pnl,
                   round(coalesce(sum(side * lots) FILTER (close_ts IS NULL), 0), 2) AS open_lots
            FROM trades GROUP BY account, symbol
        )
        SELECT d.*, t.pnl, t.open_lots FROM d JOIN t ON t.account = d.login AND t.symbol = d.symbol
        """
    ).df()
    assert len(df) > 10
    # what is still open in the trades view is what the deals net to
    assert (df["open_lots"] == df["net_lots"]).all()
    flat = df[df["net_lots"] == 0]
    assert len(flat) > 5
    assert np.allclose(flat["pnl"], flat["profit"], atol=0.006 * flat["n"].max())


def test_exposure_matches_deals_and_open_trades(con, world):
    as_of = pd.Timestamp(world["cfg"]["sim"]["start"]) + pd.Timedelta(hours=15)
    got = db.run(con, "01", as_of=as_of).set_index("symbol")
    deals = world["deals"]
    b = deals[(deals["route"] == "B-book") & (deals["ts"] <= as_of)]
    expected = (b["side"] * b["lots"]).groupby(b["symbol"]).sum().round(2)
    assert np.allclose(got.loc[expected.index, "client_net_lots"], expected)
    # the same number the Drill D1 way: trades open at that time (hedging accounts only)
    d1 = con.execute(
        """
        SELECT t.symbol, round(sum(t.side * t.lots), 2) AS lots
        FROM trades t JOIN accounts a ON a.login = t.account AND a.margin_mode = 'hedging'
        WHERE t.route = 'B-book' AND t.ts <= ? AND (t.close_ts IS NULL OR t.close_ts > ?)
        GROUP BY t.symbol
        """,
        [as_of, as_of],
    ).df().set_index("symbol")["lots"]
    hedging = world["accounts"].query("margin_mode == 'hedging'")["login"]
    bh = b[b["login"].isin(hedging)]
    assert np.allclose(d1, (bh["side"] * bh["lots"]).groupby(bh["symbol"]).sum().round(2).loc[d1.index])
    assert (got["utilisation"] >= 0).all()


def test_exposure_history_ends_at_the_snapshot(con, world):
    start = pd.Timestamp(world["cfg"]["sim"]["start"])
    as_of = start + pd.Timedelta(hours=15)
    history = db.run(con, "01c", from_ts=start, to_ts=as_of)
    last = history.groupby("symbol").tail(1).set_index("symbol")["house_net_lots"]
    snapshot = db.run(con, "01", as_of=as_of - pd.Timedelta(milliseconds=1)).set_index("symbol")["house_net_lots"]
    assert np.allclose(last, snapshot.loc[last.index])


def test_house_pnl(con, world, window):
    pnl = db.run(con, "02", **window)
    b = pnl[pnl["book"] == "B-book"].set_index("symbol")
    deals = world["deals"].query("route == 'B-book'")
    assert np.allclose(b["realised_usd"], -deals.groupby("symbol")["profit"].sum().loc[b.index], atol=1)
    # floating P&L from the cash-flow identity equals minus the clients' open trades marked at the mid
    floating = con.execute(
        """
        SELECT t.symbol, -sum(t.side * (r.mid - t.price) * t.lots * s.contract_size) AS floating
        FROM trades t
        JOIN symbols s ON s.symbol = t.symbol
        CROSS JOIN (SELECT ?::TIMESTAMP AS as_of) clock
        ASOF JOIN ref_mid r ON r.symbol = t.symbol AND clock.as_of >= r.ts
        WHERE t.close_ts IS NULL AND t.route = 'B-book'
        GROUP BY t.symbol
        """,
        [window["as_of"]],
    ).df().set_index("symbol")["floating"]
    assert np.allclose(b.loc[floating.index, "floating_usd"], floating, atol=2)
    a = pnl[pnl["book"] == "A-book"]
    assert (a["house_pnl_usd"] > 0).all() and (a["floating_usd"] == 0).all()


def test_markout_sql_equals_pandas(con, window):
    sql = con.execute(
        "SELECT * FROM markouts WHERE ts >= ? AND ts < ?", [window["from_ts"], window["to_ts"]]
    ).df()
    pdf = detect.markout_pandas(con, window["from_ts"], window["to_ts"])
    keys = ["position_id", "account", "symbol", "ts", "horizon_s"]
    both = sql.merge(pdf, on=keys, suffixes=("_sql", "_pandas"))
    assert len(both) == len(sql) == len(pdf) > 5000
    assert np.allclose(both["markout_pips_sql"], both["markout_pips_pandas"], atol=1e-9, rtol=0)


def test_markout_sign_convention(con):
    # a client who buys at the ask of a quiet market is behind by about half the spread
    mean = con.execute(
        """
        SELECT avg(m.markout_pips / s.spread_pips)
        FROM markouts m JOIN symbols s USING (symbol)
        JOIN truth_accounts t ON t.login = m.account
        WHERE m.horizon_s = 1 AND t.archetype = 'retail_directional'
        """
    ).fetchall()[0][0]
    assert -2.0 < mean < -0.3


def test_lp_quality_matches_pandas(con, world, window):
    got = db.run(con, "07", **window).query("symbol == 'ALL'").set_index("lp")
    f = world["lp_fills"]
    assert np.allclose(got["reject_rate"], (f["status"] == "rejected").groupby(f["lp"]).mean(), atol=1e-4)
    assert np.allclose(got["latency_p50_ms"], f.groupby("lp")["latency_ms"].median().round(), atol=1)
    assert got.loc["LP2", "share_worse"] == 0 and got.loc["LP3", "share_better"] == 0


def test_feed_check_finds_only_real_faults(con, window):
    s = detect.score_feed(con, window["from_ts"], window["to_ts"])
    assert set(s["found_by_lp"]) == {"LP3"}
    assert s["precision"] > 0.95 and s["recall"] > 0.2 and s["found"] > 20


def test_flags_find_the_latency_arbitrageurs(con, world, window):
    cfg = copy.deepcopy(world["cfg"])
    # one simulated day is a short history, and its one large release makes the mean
    # markout noisy, so the evidence bars are lowered; the behaviour rules are unchanged
    cfg["flags"]["min_trades"] = 10
    cfg["flags"]["t_min"] = 1.0
    flagged = detect.flags(con, cfg, window["from_ts"], window["to_ts"])
    matrix, summary = detect.score(con, flagged)
    la = summary.set_index("flag").loc["latency_arb"]
    assert la["precision"] == 1.0 and la["recall"] >= 0.6
    for archetype in ("retail_directional", "retail_active", "scalper", "institutional"):
        assert matrix.loc[archetype].get("latency_arb", 0) == 0


def test_routing_policies_add_up(con, world, window):
    cfg = copy.deepcopy(world["cfg"])
    cfg["flags"]["min_trades"], cfg["flags"]["t_min"] = 10, 1.0
    start = pd.Timestamp(cfg["sim"]["start"])
    noon = start + pd.Timedelta(hours=12)
    accounts, by_flag, policies = detect.routing(con, cfg, (start, noon), (noon, start + pd.Timedelta(days=1)))
    p = policies.set_index("policy")
    assert np.isclose(p.loc["all B-book", "house_pnl_usd"], -accounts["client_pnl_usd"].sum())
    assert np.isclose(p.loc["all A-book", "house_pnl_usd"], accounts["markup_usd"].sum())
    moved = accounts[accounts["to_a_book"]]
    by_rule = p.loc["A-book the flagged accounts", "house_pnl_usd"]
    assert np.isclose(by_rule - p.loc["all B-book", "house_pnl_usd"], (moved["client_pnl_usd"] + moved["markup_usd"]).sum())
    assert (accounts["markup_usd"] >= 0).all() and by_flag["accounts"].sum() == len(accounts)
    wider = p[p.index.str.contains("wider")]["house_pnl_usd"].iloc[0]
    assert np.isclose(wider - p.loc["all B-book", "house_pnl_usd"], moved["widen_usd"].sum())
    assert (accounts["widen_usd"] >= 0).all() and accounts["widen_usd"].sum() > 0
    # only B-book accounts are in the comparison
    inst = set(world["accounts"].query("grp == 'inst'")["login"])
    assert not inst & set(accounts["account"])
