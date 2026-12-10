import numpy as np
import pandas as pd

from desklab import build
from desklab.sim import prices


def test_one_deal_per_filled_order(world):
    orders, deals = world["orders"], world["deals"]
    filled = orders.query("state == 'filled'")
    assert sorted(deals["order_id"]) == sorted(filled["order_id"])
    assert deals["deal_id"].is_unique and orders["order_id"].is_unique
    assert set(deals["entry"]) == {"in", "out", "inout"}


def test_hedging_positions_open_once_and_close_in_full(world):
    hedging = world["accounts"].query("margin_mode == 'hedging'")["login"]
    deals = world["deals"][world["deals"]["login"].isin(hedging)]
    assert set(deals["entry"]) == {"in", "out"}
    opens, closes = deals.query("entry == 'in'"), deals.query("entry == 'out'")
    assert opens["position_id"].is_unique and closes["position_id"].is_unique
    assert (opens["order_id"] == opens["position_id"]).all()
    # every close belongs to an earlier open of the same size and the opposite side
    pair = closes.merge(opens, on="position_id", suffixes=("_close", "_open"))
    assert len(pair) == len(closes)
    assert (pair["ts_close"] > pair["ts_open"]).all()
    assert (pair["lots_close"] == pair["lots_open"]).all()
    assert (pair["side_close"] == -pair["side_open"]).all()


def test_profit_of_a_round_trip(world):
    cfg = world["cfg"]
    hedging = world["accounts"].query("margin_mode == 'hedging'")["login"]
    deals = world["deals"][world["deals"]["login"].isin(hedging)]
    pair = deals.query("entry == 'out'").merge(
        deals.query("entry == 'in'"), on="position_id", suffixes=("_close", "_open")
    )
    contract = pair["symbol_open"].map(lambda s: cfg["symbols"][s]["contract_size"])
    expected = pair["side_open"] * (pair["price_close"] - pair["price_open"]) * pair["lots_open"] * contract
    assert np.allclose(pair["profit_close"], expected.round(2), atol=0.011)


def test_netting_accounts_hold_one_position_per_symbol(world):
    netting = world["accounts"].query("margin_mode == 'netting'")["login"]
    deals = world["deals"][world["deals"]["login"].isin(netting)].sort_values("deal_id")
    assert (deals["entry"] == "inout").sum() > 0
    for _, d in deals.groupby(["login", "symbol"]):
        held, position_id = 0, None
        for row in d.itertuples():
            signed = row.side * round(row.lots * 100)
            if held == 0:
                expected, position_id = "in", row.order_id
            elif held * signed > 0:
                expected = "in"
            else:
                expected = "inout" if abs(signed) > abs(held) else "out"
            assert row.entry == expected
            # the position keeps its identifier through a reversal
            assert row.position_id == position_id
            held += signed


def test_b_book_fills_at_the_client_feed(world):
    ticks, _ = prices.load(world["data"], world["cfg"]["symbols"])
    orders = world["orders"].merge(world["deals"][["order_id", "price", "route"]], on="order_id")
    b = orders.query("route == 'B-book'")
    for symbol, o in b.groupby("symbol"):
        bid, ask = ticks[symbol].at(prices.to_ms(o["ts_req"]))
        assert np.array_equal(o["price"].to_numpy(), np.where(o["side"] > 0, ask, bid))


def test_a_book_deals_match_an_lp_fill(world):
    cfg, deals = world["cfg"], world["deals"]
    fills = world["lp_fills"].query("purpose == 'client' and status == 'filled'")
    a = deals[deals["route"] != "B-book"]
    assert len(a) > 100 and fills["order_id"].is_unique
    m = a.merge(fills, on="order_id", suffixes=("", "_lp"))
    assert len(m) == len(a) == len(fills)
    assert (m["route"] == m["lp"]).all() and (m["lots"] == m["filled"]).all()
    half_markup = m["symbol"].map(
        lambda s: cfg["symbols"][s]["markup_pips"] * cfg["symbols"][s]["pip"] / 2
    )
    assert np.allclose(m["price"], m["price_fill"] + m["side"] * half_markup, atol=1e-9)
    # B-book deals never reach an LP, and rejected orders produce no deal
    b_orders = deals.query("route == 'B-book'")["order_id"]
    assert not world["lp_fills"]["order_id"].isin(b_orders).any()
    rejected = world["orders"].query("state == 'rejected'")["order_id"]
    assert not deals["order_id"].isin(rejected).any()


def test_lp_behaviour(world):
    f = world["lp_fills"]
    rejects = f.groupby("lp")["status"].apply(lambda s: (s == "rejected").mean())
    assert rejects["LP1"] < rejects["LP2"] and rejects["LP1"] < rejects["LP3"]
    done = f.query("status == 'filled'")
    slip = done["side"] * (done["price_fill"] - done["price_req"])
    assert (slip[done["lp"] == "LP2"] == 0).all()            # fills at the quoted price
    assert (slip[done["lp"] == "LP3"] >= -1e-9).all()        # never better for the client
    assert (slip[done["lp"] == "LP1"] < 0).any()             # sometimes better


def test_house_hedges_back_inside_the_limit(world):
    cfg = world["cfg"]
    hedges = world["lp_fills"].query("purpose == 'hedge' and status == 'filled'")
    assert len(hedges.query("symbol == 'XAUUSD'")) > 0
    ticks, _ = prices.load(world["data"], cfg["symbols"])
    for symbol, sym in cfg["symbols"].items():
        b = world["deals"].query("symbol == @symbol and route == 'B-book'")
        h = hedges.query("symbol == @symbol")
        house_lots = (h["side"] * h["filled"]).sum() - (b["side"] * b["lots"]).sum()
        last_mid = ticks[symbol].mid(ticks[symbol].ts[-1])
        # within the limit at the end, allowing for the price drifting since the last check
        assert abs(house_lots) * sym["contract_size"] * last_mid <= 1.05 * sym["limit_usd"], symbol


def test_hedge_is_cut_when_the_clients_position_shrinks(world):
    # at least one hedge order goes against the first hedge in its symbol, i.e. reduces it
    hedges = world["lp_fills"].query("purpose == 'hedge' and status == 'filled'")
    assert (hedges["side"] * hedges.groupby("symbol")["side"].transform("first") < 0).any(), "no hedge was ever reduced"


def test_latency_arbitrage_trades_on_stale_prices(world):
    """Sanity check of the simulation, using the labels: only the arbitrageur buys below LP1's bid."""
    _, lps = prices.load(world["data"], world["cfg"]["symbols"])
    opens = world["deals"].merge(world["truth_deals"], on="deal_id")
    edge = pd.Series(np.nan, index=opens.index)
    for symbol, o in opens.groupby("symbol"):
        bid, ask = lps[symbol]["LP1"].at(prices.to_ms(o["ts"]))
        pip = world["cfg"]["symbols"][symbol]["pip"]
        # what the client could get by closing at once on the fast feed, in pips
        edge[o.index] = np.where(o["side"] > 0, bid - o["price"], o["price"] - ask) / pip
    by_pattern = edge.groupby(opens["pattern"]).mean()
    assert by_pattern["latency_arb"] > 0
    assert by_pattern["retail"] < 0 and by_pattern["scalp"] < 0
    assert (opens["pattern"] == "latency_arb").sum() > 20


def test_truth_tables_cover_every_account_and_opening(world):
    assert set(world["truth_accounts"]["login"]) == set(world["accounts"]["login"])
    hedging = world["accounts"].query("margin_mode == 'hedging'")["login"]
    opens = world["deals"][world["deals"]["login"].isin(hedging)].query("entry == 'in'")
    assert opens["deal_id"].isin(world["truth_deals"]["deal_id"]).all()


def test_same_seed_same_deals(world):
    build.build_flow(world["cfg"], world["data"])
    again = pd.read_parquet(world["data"] / "deals.parquet")
    pd.testing.assert_frame_equal(again, world["deals"])
