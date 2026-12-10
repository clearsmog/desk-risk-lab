import copy
import shutil

import numpy as np
import pandas as pd
import pytest

from desklab import alerts, db, detect, investigate, report
from desklab.sim.margin import margin_lots


@pytest.fixture(scope="module")
def con(world):
    with db.connect(world["db"]) as c:
        yield c


@pytest.fixture(scope="module")
def day(world):
    start = pd.Timestamp(world["cfg"]["sim"]["start"])
    return start, start + pd.Timedelta(days=1)


def test_alerts_have_a_severity_that_matches_their_value(con, world, day):
    found = alerts.run(con, world["cfg"], *day)
    assert len(found) > 0 and list(found.columns) == alerts.COLUMNS
    assert set(found["severity"]) <= {"warning", "breach"}
    for name, rule in world["cfg"]["alerts"].items():
        rows = found[found["rule"] == name]
        if "breach" in rule:
            assert ((rows["value"] >= rule["breach"]) == (rows["severity"] == "breach")).all()
            assert (rows["value"] >= rule["warn"]).all()


def test_feed_alerts_fire_only_where_a_fault_was_planted(con, world, day):
    cfg = copy.deepcopy(world["cfg"])
    cfg["alerts"] = {"feed_fault": {"warn": 1, "breach": 10}}
    found = alerts.run(con, cfg, *day)
    truth = con.execute("SELECT lp, symbol, ts_from, ts_to FROM truth_feed").df()
    assert len(found) > 5
    for _, a in found.iterrows():
        lp, symbol = a["entity"].split()
        hit = truth[(truth["lp"] == lp) & (truth["symbol"] == symbol)
                    & (truth["ts_to"] > a["ts"] - pd.Timedelta(hours=1)) & (truth["ts_from"] < a["ts"])]
        assert len(hit) > 0, a["entity"]


def test_exposure_alert_fires_when_a_level_is_passed(con, world, day):
    history = db.run(con, "01c", from_ts=day[0], to_ts=day[1])
    level = history["signed_utilisation"].abs().max() * 0.9
    cfg = copy.deepcopy(world["cfg"])
    cfg["alerts"] = {"exposure": {"warn": level, "breach": 10}}
    found = alerts.run(con, cfg, *day)
    assert len(found) >= 1 and (found["value"] >= round(level, 3) - 0.001).all()
    cfg["alerts"]["exposure"]["warn"] = level * 2
    assert alerts.run(con, cfg, *day).empty


def test_reconciliation_finds_planted_breaks(world, day, tmp_path):
    with db.connect(world["db"]) as con:
        assert db.run(con, "12", from_ts=day[0], to_ts=day[1]).empty
    copy_path = tmp_path / "broken.duckdb"
    shutil.copy(world["db"], copy_path)
    with db.connect(copy_path, read_only=False) as con:
        a, b, c = [r[0] for r in con.execute(
            "SELECT order_id FROM lp_fills WHERE purpose = 'client' AND status = 'filled' ORDER BY order_id LIMIT 3"
        ).fetchall()]
        con.execute("DELETE FROM lp_fills WHERE order_id = ?", [a])
        con.execute("UPDATE lp_fills SET filled = filled + 0.5 WHERE order_id = ? AND status = 'filled'", [b])
        con.execute("DELETE FROM deals WHERE order_id = ?", [c])
        breaks = db.run(con, "12", from_ts=day[0], to_ts=day[1]).set_index("order_id")["problem"]
    assert breaks.to_dict() == {a: "deal has no LP fill", b: "volume differs", c: "LP fill has no deal"}


def test_daily_report(con, world):
    text = report.build(con, world["cfg"], world["cfg"]["sim"]["start"])
    for heading in ("House P&L for the day", "Alerts", "LP execution", "Introducing brokers", "Margin (checks", "Swaps charged", "Reconciliation with LPs"):
        assert heading in text
    assert "all match" in text


def test_investigator_tells_a_stale_fill_from_a_normal_one(con):
    pick = lambda where: con.execute(
        f"""
        SELECT d.deal_id FROM deals d
        JOIN truth_deals t USING (deal_id)
        JOIN symbols s ON s.symbol = d.symbol
        ASOF JOIN ref_mid r ON r.symbol = d.symbol AND d.ts >= r.ts
        WHERE {where} ORDER BY d.deal_id LIMIT 1
        """
    ).fetchall()[0][0]
    edge = "d.side * (r.mid - d.price) / (s.pip * s.spread_pips)"
    stale = investigate.facts(con, pick(f"t.pattern = 'latency_arb' AND {edge} > 1.5"))
    normal = investigate.facts(con, pick(f"t.pattern = 'retail' AND {edge} BETWEEN -1 AND -0.4"))
    assert investigate.verdict(stale)[0] == "off-market, in the client's favour"
    assert "LP3" in stale["lps_away"]
    assert investigate.verdict(normal)[0] == "on-market"
    assert "the trade stands" in investigate.render(normal)
    with pytest.raises(ValueError):
        investigate.facts(con, -1)


def test_investigator_reports_the_lp_on_an_a_book_deal(con):
    deal = con.execute("SELECT min(deal_id) FROM deals WHERE route <> 'B-book'").fetchall()[0][0]
    f = investigate.facts(con, deal)
    assert f["lp_latency_ms"] > 0 and f"A-book, {f['route']} filled" in investigate.render(f)


def test_swap_for_a_week_and_the_swap_check(world, tmp_path):
    # Drill D5: long 2 lots EURUSD at -6.5 points is -13 USD a night; Monday to Friday
    # with the triple Wednesday is 7 nights, -91 USD
    copy_path = tmp_path / "swaps.duckdb"
    shutil.copy(world["db"], copy_path)
    views = db.sql_text("00_views")
    rollover = views[views.index("CREATE OR REPLACE TABLE swaps"):views.index("-- account_state(")]
    with db.connect(copy_path, read_only=False) as con:
        assert db.run(con, "11", from_ts="2026-11-30", to_ts="2026-12-12").empty
        login, free = [con.execute(
            f"SELECT min(login) FROM accounts WHERE margin_mode = 'hedging' AND {'' if f else 'NOT '}swap_free"
        ).fetchall()[0][0] for f in (False, True)]
        deal = "({id}, {id}, 900001, {login}, 'EURUSD', TIMESTAMP '{ts}', {side}, '{entry}', 2.0, 1.16, 0, 0, 0, 'B-book')"
        con.execute("INSERT INTO deals VALUES " + deal.format(id=900001, login=login, ts="2026-11-30 10:00:00", side=1, entry="in"))
        con.execute("INSERT INTO deals VALUES " + deal.format(id=900002, login=login, ts="2026-12-07 10:00:00", side=-1, entry="out"))
        con.execute(rollover)
        mine = con.execute("SELECT ts, nights, swap_usd FROM swaps WHERE position_id = 900001 ORDER BY ts").df()
        assert mine["nights"].tolist() == [1, 1, 3, 1, 1]
        assert mine["swap_usd"].tolist() == [-13, -13, -39, -13, -13] and mine["swap_usd"].sum() == -91
        assert con.execute("SELECT count(*) FROM swaps s JOIN accounts a ON a.login = s.account WHERE a.swap_free").fetchall()[0][0] == 0

        # plant two errors: the triple night charged once, and a charge on a swap-free account
        con.execute("UPDATE swaps SET nights = 1, swap_usd = swap_usd / 3 WHERE position_id = 900001 AND nights = 3")
        con.execute(f"INSERT INTO swaps SELECT ts, {free}, 900002, symbol, side, lots, route, nights, points, swap_usd FROM swaps WHERE position_id = 900001 AND ts = '2026-11-30 22:00:00'")
        problems = db.run(con, "11", from_ts="2026-11-30", to_ts="2026-12-12").set_index("position_id")["problem"]
    assert problems.to_dict() == {900001: "wrong number of nights", 900002: "swap-free account charged"}


def test_margin_level_and_gap_scenario(con, world, day):
    m = world["cfg"]["margin"]
    state = db.run(con, "10", as_of=day[1], **m)
    assert (state["margin"] > 0).all() and state["margin_level"].is_monotonic_increasing
    assert ((state["margin_level"] < m["stop_out"]) == (state["status"] == "stop-out")).all()
    # margin is never less than the notional over the account's leverage; larger positions need more
    one = state.iloc[0]
    notional = con.execute(
        """
        SELECT sum(t.lots * s.contract_size * t.price) FROM trades t JOIN symbols s USING (symbol)
        WHERE t.account = ? AND t.ts <= ? AND (t.close_ts IS NULL OR t.close_ts > ?)
        """, [int(one["account"]), day[1], day[1]],
    ).fetchall()[0][0]
    assert one["margin"] >= notional * max(0.002, 1 / one["leverage"]) * 0.95

    gap = db.run(con, "16", as_of=day[1], symbol="XAUUSD", gap_pct=3, **m).set_index("gap_pct")
    house = db.run(con, "01", as_of=day[1]).set_index("symbol").loc["XAUUSD", "house_net_usd"]
    assert gap.loc[3, "house_pnl_usd"] == pytest.approx(house * 0.03, rel=1e-3)
    assert gap.loc[-3, "house_pnl_usd"] == pytest.approx(-house * 0.03, rel=1e-3)
    assert gap.loc[0, "house_pnl_usd"] == 0
    assert gap.loc[3, "negative_accounts"] >= gap.loc[0, "negative_accounts"] or gap.loc[-3, "negative_accounts"] >= gap.loc[0, "negative_accounts"]


def test_margin_tiers():
    gold = [[5, 500], [15, 200], [30, 100], [100000, 50]]
    assert margin_lots(gold, 3, 0.002) == pytest.approx(3 / 500)
    # 12 lots: the first 5 at 1:500, the next 7 at 1:200
    assert margin_lots(gold, 12, 0.002) == pytest.approx(5 / 500 + 7 / 200)
    # an account on 1:100 never gets better than 1:100
    assert margin_lots(gold, 12, 0.01) == pytest.approx(12 / 100)
    assert margin_lots(gold, 40, 0.002) == pytest.approx(5 / 500 + 10 / 200 + 15 / 100 + 10 / 50)


def test_stop_outs_are_enforced(con, world):
    m, events = world["cfg"]["margin"], world["margin_events"]
    stops = events.query("event == 'stop-out'")
    so_orders = world["orders"].query("reason == 'so'")
    assert len(stops) > 0 and set(so_orders["login"]) == set(stops["login"])
    assert (stops["margin_level"] < m["stop_out"]).all() and (stops["positions_closed"] >= 1).all()
    for e in stops.itertuples():
        # the SQL check agrees with the server that the account was under the level ...
        before = db.run(con, "10", as_of=e.ts, **m).set_index("account")
        assert before.loc[e.login, "margin_level"] < m["stop_out"] + 0.05
        # ... and a few seconds later it has no positions left or is back above it
        after = db.run(con, "10", as_of=e.ts + pd.Timedelta(seconds=5), **m).set_index("account")
        assert e.login not in after.index or after.loc[e.login, "margin_level"] >= m["stop_out"] - 0.05
        # a stopped-out account sends no more orders
        later = world["orders"].query("login == @e.login and ts_req > @e.ts")
        assert later.empty


def test_negative_balances_are_reset_and_charged_to_the_house(con, world, day):
    resets = world["balance_ops"]
    assert len(resets) > 0 and (resets["amount_usd"] > 0).all()
    end = day[1]
    money = con.execute("SELECT * FROM account_state(?, '', 0)", [end]).df().set_index("account")
    for r in resets.itertuples():
        # after the reset the account holds nothing and is worth nothing (swaps aside)
        assert money.loc[r.login, "open_positions"] == 0
        assert abs(money.loc[r.login, "equity"]) < 1
    pnl = db.run(con, "02", as_of=end)
    assert pnl[pnl["book"] == "reset"]["house_pnl_usd"].sum() == pytest.approx(-resets["amount_usd"].sum(), abs=2)


def test_margin_alert_matches_the_margin_events(con, world, day):
    found = alerts.run(con, world["cfg"], *day).query("rule == 'margin'")
    assert len(found) == len(world["margin_events"])
    stops = world["margin_events"].query("event == 'stop-out'")
    assert (found["severity"] == "breach").sum() >= len(stops)


def test_stops_trigger_on_the_first_tick_through_the_level(world):
    from desklab.sim import prices

    ticks, _ = prices.load(world["data"], world["cfg"]["symbols"])
    sl = world["orders"].query("reason == 'sl'")
    assert len(sl) > 50
    for symbol, o in sl.groupby("symbol"):
        feed, ts = ticks[symbol], prices.to_ms(o["ts_req"])
        i = np.searchsorted(feed.ts, ts, side="right") - 1
        assert (feed.ts[i] == ts).all()                      # triggered at a tick, not on a timer
        # a sell stop (closing a long) triggers on the bid, a buy stop on the ask
        now = np.where(o["side"] < 0, feed.bid[i], feed.ask[i])
        before = np.where(o["side"] < 0, feed.bid[i - 1], feed.ask[i - 1])
        through = (o["side"].to_numpy() * (now - o["price_req"].to_numpy())) >= 0
        through_before = (o["side"].to_numpy() * (before - o["price_req"].to_numpy())) >= 0
        assert through.all() and not through_before.any()


def test_linked_accounts_are_the_planted_pairs(con, world, day):
    cfg = copy.deepcopy(world["cfg"])
    cfg["flags"]["linked_min_matches"] = 1     # one day has one release, so one matched order per pair
    pairs = db.run(con, "17", from_ts=day[0], to_ts=day[1], **cfg["flags"])
    planted = world["truth_accounts"].query("archetype == 'hedge_pair'")["login"].tolist()
    # with a bar of one order a few accidental crossings get in; every planted pair is there in full
    ours = pairs[pairs["account_a"].isin(planted)]
    assert set(ours["account_a"]) | set(ours["account_b"]) == set(planted) and len(ours) == len(planted) // 2
    assert (ours["account_b"] == ours["account_a"] + 1).all() and (ours["ib_a"] == ours["ib_b"]).all()
    assert (ours["share"] == 1).all()
    flagged = detect.flags(con, cfg, *day)
    assert set(planted) <= set(flagged.query("flag == 'linked_hedge'")["account"])
    # at the bar the config sets, nothing accidental is left
    strict = db.run(con, "17", from_ts=day[0], to_ts=day[1], **world["cfg"]["flags"])
    assert set(strict["account_a"]) <= set(planted)


def test_ib_rollup_adds_up_to_the_accounts(con, world, day):
    accounts = world["accounts"]
    arb = world["truth_accounts"].query("archetype == 'latency_arb'")["login"]
    assert set(accounts[accounts["login"].isin(arb)]["ib"]) == {"IB-103"}
    cfg = copy.deepcopy(world["cfg"])
    cfg["flags"]["min_trades"], cfg["flags"]["t_min"] = 10, 1.0
    flagged = detect.flags(con, cfg, *day)
    ibs = detect.with_flags(con, flagged, "03c", from_ts=day[0], to_ts=day[1])
    card = db.run(con, "03", from_ts=day[0], to_ts=day[1])
    assert ibs["accounts"].sum() == len(card) and ibs["trades"].sum() == card["n_trades"].sum()
    assert ibs["client_pnl_usd"].sum() == pytest.approx(card["pnl_usd"].sum(), abs=len(ibs) + len(card))
    assert ibs.set_index("ib").loc["IB-103", "flagged"] >= 3
    assert ibs["reset_usd"].sum() == pytest.approx(world["balance_ops"]["amount_usd"].sum(), abs=len(ibs))


def test_last_look_rejects_only_when_the_price_moved_against_the_lp(con, day):
    look = db.run(con, "07b", from_ts=day[0], to_ts=day[1])
    rate = look.pivot(index="lp", columns="move", values="reject_rate").fillna(0)
    # the check measures the move on the mid and the LP decides on its own side of the quote,
    # so a few rejects land in the other rows; the bulk is where the price moved against the LP
    assert (rate["against the LP"] > 3 * rate["for the LP"]).all()
    assert (rate["against the LP"] > 3 * rate["flat"]).all()


def test_profit_concentration_is_a_running_share(con, day):
    c = db.run(con, "03d", from_ts=day[0], to_ts=day[1]).set_index("top_accounts")
    assert c["share_of_profit"].is_monotonic_increasing and c["share_of_profit"].iloc[-1] <= 1
    assert c.loc[1, "profit_usd"] > 0


def test_orders_without_margin_are_refused(con, world):
    refused = world["orders"].query("comment == 'not enough margin'")
    assert (refused["state"] == "rejected").all()
    assert not world["deals"]["order_id"].isin(refused["order_id"]).any()
    # nobody is stopped out in the second after opening a position
    opens = world["deals"].query("entry == 'in'")[["login", "ts"]]
    stops = world["margin_events"].query("event == 'stop-out'")[["login", "ts"]]
    both = stops.merge(opens, on="login", suffixes=("_stop", "_open"))
    gap = (both["ts_stop"] - both["ts_open"]).dt.total_seconds()
    assert not ((gap >= 0) & (gap < 2)).any()
