"""The bridge: turns each order into a fill, MT5-style orders and deals, and LP orders.

B-book orders are filled in house at the client feed price. A-book orders are
sent to the LP showing the best price, which answers after its latency and may
reject (last look). After every B-book fill the house checks its net position
in the symbol against the limit and hedges the excess at an LP. When the clients'
position later shrinks, the hedge is cut back.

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

from . import agents

ORDER_COLS = ["order_id", "login", "symbol", "side", "lots", "price_req", "ts_req", "ts_done",
              "state", "reason"]
DEAL_COLS = ["deal_id", "order_id", "position_id", "login", "symbol", "ts", "side", "entry",
             "lots", "price", "commission", "swap", "profit", "route"]
FILL_COLS = ["ts", "lp", "symbol", "requested", "filled", "latency_ms", "status", "order_id",
             "side", "price_req", "price_fill", "purpose"]


def to_usd(amount, sym, price):
    """Convert an amount in the symbol's profit currency to USD (the account currency)."""
    return amount if sym["profit_ccy"] == "USD" else amount / price


def lot_usd(sym, price):
    """USD notional of one lot."""
    return sym["contract_size"] * (price if sym["profit_ccy"] == "USD" else 1.0)


def run(cfg, accounts, intents, ticks, lps, rng):
    """Execute all intents in time order. Returns orders, deals, lp_fills, truth_deals."""
    acct = accounts.set_index("login").to_dict("index")
    it = {c: intents[c].to_numpy() for c in intents.columns}
    orders, deals, fills, truth = [], [], [], []
    next_order, next_deal = 1, 1

    open_pos = {}                  # hedging accounts: intent index -> (position_id, open price)
    net_pos = {}                   # netting accounts: (login, symbol) -> [centilots, avg price, position_id]
    client_net = defaultdict(int)  # symbol -> net B-book client position, in 0.01 lots
    hedged = defaultdict(int)      # symbol -> house position held at LPs, in 0.01 lots
    live = set()                   # intents whose opening order was filled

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

    events = [(ts, 2 * i, i, True) for i, ts in enumerate(it["ts"])]
    events += [(ts, 2 * i + 1, i, False) for i, ts in enumerate(it["close_ts"]) if ts != agents.NO_CLOSE]
    heapq.heapify(events)

    while events:
        ts, seq, i, is_open = heapq.heappop(events)
        if not is_open and i not in live:
            continue
        login, symbol = int(it["login"][i]), it["symbol"][i]
        a, sym = acct[login], cfg["symbols"][symbol]
        grp = cfg["groups"][a["grp"]]
        side = int(it["side"][i]) * (1 if is_open else -1)
        lots = float(it["lots"][i])
        centi = int(round(lots * 100))
        reason = "client" if is_open else it["close_reason"][i]
        seen = ticks[symbol].at(ts)[side > 0]                # the price on the client's screen
        price_req = seen if reason == "client" else it["close_level"][i]

        order_id, next_order = next_order, next_order + 1
        if grp["book"] == "B":
            ok, ts_done, price, route = True, ts + int(rng.integers(1, 4)), seen, "B-book"
        else:
            ok, ts_done, lp_price, route = lp_order(symbol, side, lots, ts, "client", order_id)
            price = round(lp_price + side * sym["markup_pips"] * sym["pip"] / 2, sym["digits"]) if ok else np.nan
        orders.append((order_id, login, symbol, side, lots, price_req, ts, ts_done,
                       "filled" if ok else "rejected", reason))
        if not ok:
            if not is_open:
                heapq.heappush(events, (ts + cfg["bridge"]["retry_ms"], seq, i, False))
            continue

        profit = 0.0
        if a["margin_mode"] == "hedging":
            if is_open:
                entry, position_id = "in", order_id
                open_pos[i] = (position_id, price)
            else:
                entry = "out"
                position_id, open_price = open_pos.pop(i)
                profit = -side * (price - open_price) * lots * sym["contract_size"]
        else:
            pos = net_pos.setdefault((login, symbol), [0, 0.0, order_id])
            held, avg, _ = pos
            if held == 0:
                entry, pos[:] = "in", [side * centi, price, order_id]
            elif held * side > 0:
                entry = "in"
                pos[1] = (avg * abs(held) + price * centi) / (abs(held) + centi)
                pos[0] += side * centi
            else:
                closed = min(centi, abs(held))
                profit = np.sign(held) * (price - avg) * closed / 100 * sym["contract_size"]
                pos[0] += side * centi
                entry = "inout" if centi > abs(held) else "out"
                if entry == "inout":
                    pos[1] = price
            position_id = pos[2]
            if pos[0] == 0:
                del net_pos[(login, symbol)]

        commission = -grp["commission_per_lot"] * lots
        deals.append((next_deal, order_id, position_id, login, symbol, ts_done, side, entry, lots,
                      price, commission, 0.0, round(to_usd(profit, sym, price), 2), route))
        if is_open:
            truth.append((next_deal, it["pattern"][i]))
            live.add(i)
        next_deal += 1

        if grp["book"] == "B":
            client_net[symbol] += side * centi
            manage_hedge(symbol, ts_done)

    orders = pd.DataFrame(orders, columns=ORDER_COLS)
    deals = pd.DataFrame(deals, columns=DEAL_COLS)
    fills = pd.DataFrame(fills, columns=FILL_COLS)
    for df, cols in ((orders, ["ts_req", "ts_done"]), (deals, ["ts"]), (fills, ["ts"])):
        for c in cols:
            df[c] = df[c].to_numpy().astype("datetime64[ms]")
    fills["order_id"] = fills["order_id"].astype("Int64")
    truth = pd.DataFrame(truth, columns=["deal_id", "pattern"])
    return orders, deals, fills.sort_values("ts", ignore_index=True), truth
