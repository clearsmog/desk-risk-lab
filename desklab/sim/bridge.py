"""The bridge: turns each order into a fill, MT5-style orders and deals, and LP orders.

B-book orders are filled in house at the client feed price. A-book orders are
sent to the LP showing the best price, which answers after its latency and may
reject (last look). After every B-book fill the house checks its net position
in the symbol against the limit and hedges the excess at an LP. When the clients'
position later shrinks, the hedge is cut back.

Once a second the server works out every account's margin level. Under the
stop-out level it closes the account's positions, largest loss first, until the
level is restored. A new order is refused when the account's equity would not cover
the margin after it. If the account ends below zero, the balance is reset to zero
(negative balance protection) and the house carries that loss.

MT5 conventions used here (checked against the MQL5 reference):
- every executed order produces one deal;
- a deal's entry is "in" (opens or adds), "out" (closes or reduces) or "inout" (reverses);
- position_id is the ticket of the order that opened the position, and it stays
  the same through a reversal on a netting account.
"""

import heapq
from collections import defaultdict

import numpy as np
import pandas as pd

from . import agents, market
from .margin import margin_lots

ORDER_COLS = ["order_id", "login", "symbol", "side", "lots", "price_req", "ts_req", "ts_done",
              "state", "reason", "comment"]
DEAL_COLS = ["deal_id", "order_id", "position_id", "login", "symbol", "ts", "side", "entry",
             "lots", "price", "commission", "swap", "profit", "route"]
FILL_COLS = ["ts", "lp", "symbol", "requested", "filled", "latency_ms", "status", "order_id",
             "side", "price_req", "price_fill", "purpose"]
MARGIN_COLS = ["ts", "login", "event", "equity", "margin", "margin_level", "positions_closed"]
BALANCE_COLS = ["ts", "login", "symbol", "kind", "amount_usd"]
CHECK_MS = 1000    # how often the server checks margin levels


def to_usd(amount, sym, price):
    """Convert an amount in the symbol's profit currency to USD (the account currency)."""
    return amount if sym["profit_ccy"] == "USD" else amount / price


def lot_usd(sym, price):
    """USD notional of one lot."""
    return sym["contract_size"] * (price if sym["profit_ccy"] == "USD" else 1.0)


def run(cfg, accounts, intents, ticks, lps, rng):
    """Execute all intents in time order.

    Returns a dict of tables: orders, deals, lp_fills, margin_events, balance_ops, truth_deals.
    """
    acct = accounts.set_index("login").to_dict("index")
    it = {c: intents[c].to_numpy() for c in intents.columns}
    orders, deals, fills, truth, margin_events, balance_ops = [], [], [], [], [], []
    next_id = {"order": 1, "deal": 1}

    open_pos = {}                  # hedging accounts: intent index -> (position_id, open price)
    net_pos = {}                   # netting accounts: (login, symbol) -> [centilots, avg price, position_id]
    client_net = defaultdict(int)  # symbol -> net B-book client position, in 0.01 lots
    hedged = defaultdict(int)      # symbol -> house position held at LPs, in 0.01 lots
    live = set()                   # intents whose opening order was filled and not yet closed
    held = defaultdict(set)        # login -> its live intents

    # what the margin check needs, kept up to date by every deal
    cash = {login: a["balance"] for login, a in acct.items()}   # balance + closed P&L + commission
    book = {}                      # (login, symbol) -> [net lots, sum of side x lots x open price, margin lots]
    changed = [True]               # the book changed since the arrays below were built
    on_call, stopped = set(), set()

    def lp_order(symbol, side, lots, ts, purpose, order_id):
        """Send to the best-priced LP; on a reject try the next one once.

        Returns (filled, time of the answer, fill price, LP name).
        """
        sym = cfg["symbols"][symbol]
        spread = sym["spread_pips"] * sym["pip"]
        best = sorted(cfg["lps"], key=lambda name: side * lps[symbol][name].at(ts)[side > 0])
        for name in best[:2]:
            lp = cfg["lps"][name]
            quoted = lps[symbol][name].at(ts)[side > 0]      # ask for a buy, bid for a sell
            latency = max(1, int(lp["latency_ms"] * rng.lognormal(0, 0.5)))
            # the LP judges the market by the fastest feed
            market_then = lps[symbol]["LP1"].at(ts)[side > 0]
            market_now = lps[symbol]["LP1"].at(ts + latency)[side > 0]
            against_lp = side * (market_now - quoted)
            if against_lp > lp["tolerance_spreads"] * spread:
                fills.append((ts, name, symbol, lots, 0.0, latency, "rejected", order_id, side,
                              quoted, np.nan, purpose))
                ts += latency
                continue
            drift = market_now - market_then
            if lp["slippage"] == "none":
                drift = 0.0
            elif lp["slippage"] == "asymmetric":
                drift = side * max(side * drift, 0.0)
            price = round(quoted + drift, sym["digits"])
            fills.append((ts, name, symbol, lots, lots, latency, "filled", order_id, side,
                          quoted, price, purpose))
            return True, ts + latency, price, name
        return False, ts, np.nan, None

    def manage_hedge(symbol, ts):
        """Hedge the excess when the house is over its limit; cut the hedge back when it is no longer needed."""
        sym = cfg["symbols"][symbol]
        limit = sym["limit_usd"] / lot_usd(sym, ticks[symbol].mid(ts)) * 100     # centilots
        band = cfg["bridge"]["hedge_to"] * limit
        clients = client_net[symbol]
        house = hedged[symbol] - clients                     # clients long = house short
        if abs(house) > limit:
            trade = np.sign(house) * band - house            # back to hedge_to x limit
        elif hedged[symbol] * house > cfg["bridge"]["unwind_at"] * limit * abs(hedged[symbol]):
            # the clients' position shrank and the hedge has pushed the house the other
            # way by more than unwind_at x limit: cut the hedge so the house is flat
            keep = clients if clients * hedged[symbol] > 0 else 0
            trade = keep - hedged[symbol]
        else:
            return
        trade = int(round(trade))
        if trade == 0:
            return
        ok, *_ = lp_order(symbol, int(np.sign(trade)), abs(trade) / 100, ts, "hedge", None)
        if ok:
            hedged[symbol] += trade

    def set_book(login, symbol, net_lots, cost, open_lots):
        """Record what the account holds in the symbol: net lots, cost and total open lots."""
        if open_lots < 0.005:
            book.pop((login, symbol), None)
        else:
            sym, a = cfg["symbols"][symbol], acct[login]
            floor = max(sym["margin_rate"], 1.0 / a["leverage"])
            book[(login, symbol)] = [
                net_lots, cost, margin_lots(cfg["margin_tiers"][sym["asset_class"]], open_lots, floor), open_lots,
            ]
        changed[0] = True

    def execute(login, symbol, side, lots, ts, reason, level=None, i=None, is_open=False):
        """One order: route it, record the order and its deal, update the positions. True if filled."""
        a, sym = acct[login], cfg["symbols"][symbol]
        grp = cfg["groups"][a["grp"]]
        centi = int(round(lots * 100))
        seen = ticks[symbol].at(ts)[side > 0]                # the price on the client's screen
        price_req = seen if level is None else level

        order_id = next_id["order"]
        next_id["order"] += 1
        if grp["book"] == "B":
            ok, ts_done, price, route = True, ts + int(rng.integers(1, 4)), seen, "B-book"
        else:
            ok, ts_done, lp_price, route = lp_order(symbol, side, lots, ts, "client", order_id)
            price = round(lp_price + side * sym["markup_pips"] * sym["pip"] / 2, sym["digits"]) if ok else np.nan
        orders.append((order_id, login, symbol, side, lots, price_req, ts, ts_done,
                       "filled" if ok else "rejected", reason, "" if ok else "rejected by the LPs"))
        if not ok:
            return False

        profit = 0.0
        net_lots, cost, _, open_lots = book.get((login, symbol), (0.0, 0.0, 0.0, 0.0))
        if a["margin_mode"] == "hedging":
            if is_open:
                entry, position_id = "in", order_id
                open_pos[i] = (position_id, price)
                set_book(login, symbol, net_lots + side * lots, cost + side * lots * price, open_lots + lots)
            else:
                entry = "out"
                position_id, open_price = open_pos.pop(i)
                profit = -side * (price - open_price) * lots * sym["contract_size"]
                # the position being closed was on the other side: take it out of the book
                set_book(login, symbol, net_lots + side * lots, cost + side * lots * open_price, open_lots - lots)
        else:
            pos = net_pos.setdefault((login, symbol), [0, 0.0, order_id])
            was, avg, _ = pos
            if was == 0:
                entry, pos[:] = "in", [side * centi, price, order_id]
            elif was * side > 0:
                entry = "in"
                pos[1] = (avg * abs(was) + price * centi) / (abs(was) + centi)
                pos[0] += side * centi
            else:
                closed = min(centi, abs(was))
                profit = np.sign(was) * (price - avg) * closed / 100 * sym["contract_size"]
                pos[0] += side * centi
                entry = "inout" if centi > abs(was) else "out"
                if entry == "inout":
                    pos[1] = price
            position_id = pos[2]
            set_book(login, symbol, pos[0] / 100, pos[0] / 100 * pos[1], abs(pos[0]) / 100)
            if pos[0] == 0:
                del net_pos[(login, symbol)]

        commission = -grp["commission_per_lot"] * lots
        profit_usd = round(to_usd(profit, sym, price), 2)
        deals.append((next_id["deal"], order_id, position_id, login, symbol, ts_done, side, entry, lots,
                      price, commission, 0.0, profit_usd, route))
        cash[login] += profit_usd + commission
        if i is not None and is_open:
            truth.append((next_id["deal"], it["pattern"][i]))
            live.add(i)
            held[login].add(i)
        elif i is not None:
            live.discard(i)
            held[login].discard(i)
        next_id["deal"] += 1

        if grp["book"] == "B":
            client_net[symbol] += side * centi
            manage_hedge(symbol, ts_done)
        return True

    def positions(login, ts):
        """The account's open positions as (floating P&L in USD, symbol, side, lots, intent or None)."""
        a, out = acct[login], []
        if a["margin_mode"] == "hedging":
            for i in held[login]:
                symbol, side, lots = it["symbol"][i], int(it["side"][i]), float(it["lots"][i])
                sym, mid = cfg["symbols"][symbol], ticks[symbol].mid(ts)
                floating = to_usd(side * (mid - open_pos[i][1]) * lots * sym["contract_size"], sym, mid)
                out.append((floating, symbol, side, lots, i))
        else:
            for (owner, symbol), (centi, avg, _) in net_pos.items():
                if owner == login:
                    sym, mid = cfg["symbols"][symbol], ticks[symbol].mid(ts)
                    floating = to_usd((mid - avg) * centi / 100 * sym["contract_size"], sym, mid)
                    out.append((floating, symbol, int(np.sign(centi)), abs(centi) / 100, None))
        return out

    def margin_level(login, ts):
        """(equity, margin, margin level) of one account, the same way sql/00_views.sql works it out."""
        equity = cash[login] + sum(p[0] for p in positions(login, ts))
        margin = sum(
            b[2] * lot_usd(cfg["symbols"][symbol], ticks[symbol].mid(ts))
            for (owner, symbol), b in book.items() if owner == login
        )
        return equity, margin, equity / margin if margin else np.inf

    def refuse_for_margin(login, symbol, side, lots, ts):
        """True (and the refused order is recorded) if equity would not cover the margin after this order."""
        a, sym = acct[login], cfg["symbols"][symbol]
        net_lots, _, now, open_lots = book.get((login, symbol), (0.0, 0.0, 0.0, 0.0))
        after_lots = open_lots + lots if a["margin_mode"] == "hedging" else abs(net_lots + side * lots)
        floor = max(sym["margin_rate"], 1.0 / a["leverage"])
        extra = margin_lots(cfg["margin_tiers"][sym["asset_class"]], after_lots, floor) - now
        equity, margin, _ = margin_level(login, ts)
        if equity >= margin + extra * lot_usd(sym, ticks[symbol].mid(ts)):
            return False
        seen = ticks[symbol].at(ts)[side > 0]
        orders.append((next_id["order"], login, symbol, side, lots, seen, ts, ts, "rejected", "client",
                       "not enough margin"))
        next_id["order"] += 1
        return True

    def stop_out(login, ts):
        """Close the account's positions, largest loss first, until it is back above the stop-out level."""
        equity, margin, level = margin_level(login, ts)
        closed, symbol = 0, None
        while level < cfg["margin"]["stop_out"]:
            _, symbol, side, lots, i = min(positions(login, ts))
            if not execute(login, symbol, -side, lots, ts, "so", i=i):
                break                                        # an LP rejected it: try again in a second
            if i is None:
                # a netting position was closed as a whole: its orders are done with
                for j in [j for j in held[login] if it["symbol"][j] == symbol]:
                    live.discard(j)
                    held[login].discard(j)
            closed += 1
            level = margin_level(login, ts)[2]
        if closed:
            stopped.add(login)
            margin_events.append((ts, login, "stop-out", round(equity, 2), round(margin, 2), round(level_at[login], 3), closed))
        if closed and not positions(login, ts) and cash[login] < 0:
            balance_ops.append((ts, login, symbol, "negative balance reset", round(-cash[login], 2)))
            cash[login] = 0.0

    # the margin check: mid prices once a second, and the book as arrays
    grid = np.arange(market.start_ms(cfg), agents.end_ms(cfg), CHECK_MS)
    names = list(cfg["symbols"])
    mids = np.array([ticks[s].mid(grid) for s in names])
    contract = np.array([cfg["symbols"][s]["contract_size"] for s in names], dtype=float)
    in_usd = np.array([cfg["symbols"][s]["profit_ccy"] == "USD" for s in names])
    arrays, level_at = {}, {}

    def check_margin(k):
        """Margin level of every account with open positions at grid[k]; margin calls and stop-outs."""
        if changed[0]:
            keys = list(book)
            logins, owner = np.unique([key[0] for key in keys], return_inverse=True)
            values = np.array(list(book.values()))
            arrays.update(
                logins=logins, owner=owner, symbol=np.array([names.index(key[1]) for key in keys]),
                net=values[:, 0], cost=values[:, 1], margin_lots=values[:, 2],
            )
            changed[0] = False
        a = arrays
        mid = mids[a["symbol"], k]
        to_usd_rate = np.where(in_usd[a["symbol"]], 1.0, 1.0 / mid)
        floating = contract[a["symbol"]] * (mid * a["net"] - a["cost"]) * to_usd_rate
        lot = contract[a["symbol"]] * np.where(in_usd[a["symbol"]], mid, 1.0)
        n = len(a["logins"])
        equity = np.array([cash[login] for login in a["logins"]]) + np.bincount(a["owner"], floating, n)
        margin = np.bincount(a["owner"], a["margin_lots"] * lot, n)
        level = equity / margin
        low = level < cfg["margin"]["call"]
        if not low.any() and not on_call:
            return
        ts = int(grid[k])
        # a margin call is logged once; it can be logged again after the account has been 10% clear of the level
        on_call.intersection_update(a["logins"][level < 1.1 * cfg["margin"]["call"]].tolist())
        for login, e, m, lvl in zip(a["logins"][low].tolist(), equity[low], margin[low], level[low]):
            if login not in on_call:
                on_call.add(login)
                margin_events.append((ts, login, "margin call", round(e, 2), round(m, 2), round(lvl, 3), 0))
            if lvl < cfg["margin"]["stop_out"]:
                level_at[login] = lvl
                stop_out(login, ts)

    events = [(ts, 2 * i, i, True) for i, ts in enumerate(it["ts"])]
    events += [(ts, 2 * i + 1, i, False) for i, ts in enumerate(it["close_ts"]) if ts != agents.NO_CLOSE]
    heapq.heapify(events)

    k = 0
    while events or k < len(grid):
        if k < len(grid) and (not events or grid[k] <= events[0][0]):
            if book:
                check_margin(k)
            k += 1
            continue
        ts, seq, i, is_open = heapq.heappop(events)
        login = int(it["login"][i])
        if is_open and (login in stopped or int(it["partner"][i]) in stopped):
            continue                                         # a stopped-out account sends no more orders
        if not is_open and i not in live:
            continue
        side = int(it["side"][i]) * (1 if is_open else -1)
        if is_open and refuse_for_margin(login, it["symbol"][i], side, float(it["lots"][i]), ts):
            continue
        reason = "client" if is_open else it["close_reason"][i]
        level = None if reason == "client" else it["close_level"][i]
        ok = execute(login, it["symbol"][i], side, float(it["lots"][i]), ts, reason, level, i, is_open)
        if not ok and not is_open:
            heapq.heappush(events, (ts + cfg["bridge"]["retry_ms"], seq, i, False))

    orders = pd.DataFrame(orders, columns=ORDER_COLS)
    deals = pd.DataFrame(deals, columns=DEAL_COLS)
    fills = pd.DataFrame(fills, columns=FILL_COLS)
    margin_events = pd.DataFrame(margin_events, columns=MARGIN_COLS)
    balance_ops = pd.DataFrame(balance_ops, columns=BALANCE_COLS)
    for df, cols in ((orders, ["ts_req", "ts_done"]), (deals, ["ts"]), (fills, ["ts"]),
                     (margin_events, ["ts"]), (balance_ops, ["ts"])):
        for c in cols:
            df[c] = df[c].to_numpy().astype("int64").astype("datetime64[ms]")
    fills["order_id"] = fills["order_id"].astype("Int64")
    truth = pd.DataFrame(truth, columns=["deal_id", "pattern"])
    return {
        "orders": orders, "deals": deals, "lp_fills": fills.sort_values("ts", ignore_index=True),
        "margin_events": margin_events, "balance_ops": balance_ops, "truth_deals": truth,
    }
