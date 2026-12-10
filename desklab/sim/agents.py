"""Clients. Each archetype turns what it can see into trade intents.

An intent is "open this side and size at this time, close at that time". Nobody
is handed a profit: every agent reads the same client feed (the latency
arbitrageur also reads LP1, as a faster feed), and the bridge fills the orders at
whatever the price is when they arrive.

Two archetypes look at prices after the decision time. That is how the simulation
gives them information: the news trader knows the direction of the release
70% of the time, the informed trader knows the next 5 minutes 75% of the time.
"""

import numpy as np
import pandas as pd

from . import market

NO_CLOSE = -1


def make_accounts(cfg, rng):
    """Return (accounts, truth_accounts). The archetype is kept only in the truth table."""
    accounts, truth = [], []
    login = 10001
    ib_names = list(cfg["ibs"])
    ib_share = np.array(list(cfg["ibs"].values()))
    for archetype, a in cfg["agents"].items():
        names = list(a["groups"])
        share = np.array(list(a["groups"].values()))
        for grp in rng.choice(names, size=a["count"], p=share / share.sum()):
            g = cfg["groups"][grp]
            accounts.append(
                {
                    "login": login, "grp": grp, "leverage": g["leverage"],
                    "balance": round(a["balance"] * rng.lognormal(0, 0.6), 2),
                    "swap_free": g["swap_free"], "margin_mode": g["margin_mode"],
                    "ib": a.get("ib") or str(rng.choice(ib_names, p=ib_share / ib_share.sum())),
                }
            )
            truth.append({"login": login, "archetype": archetype})
            login += 1
    return pd.DataFrame(accounts), pd.DataFrame(truth)


def end_ms(cfg):
    return market.start_ms(cfg) + market.n_steps(cfg) * market.STEP_MS


def entry_times(cfg, rng, n, power=1.0):
    """n random times, more of them in busy hours (power > 1 concentrates them further)."""
    hourly = np.tile(np.array(cfg["market"]["activity"]) ** power, cfg["sim"]["days"])
    hour = rng.choice(len(hourly), size=n, p=hourly / hourly.sum())
    return np.sort(market.start_ms(cfg) + hour * 3_600_000 + rng.integers(0, 3_600_000, n))


def pick_symbols(cfg, rng, k):
    names = list(cfg["symbols"])
    p = np.array([cfg["symbols"][s]["popularity"] for s in names])
    return list(rng.choice(names, size=min(k, len(names)), replace=False, p=p / p.sum()))


def draw_lots(rng, median, n):
    return np.maximum(0.01, np.round(median * rng.lognormal(0, 0.7, n), 2))


def intents(ts, symbol, side, lots, close_ts, pattern):
    df = pd.DataFrame({"ts": ts, "symbol": symbol, "side": side, "lots": lots, "close_ts": close_ts})
    df["close_reason"] = "client"
    df["close_level"] = np.nan
    df["pattern"] = pattern
    df["partner"] = 0          # login of the other account of a hedge pair, else 0
    return df


def apply_stops(cfg, df, a, ticks):
    """Close a trade early if its stop-loss or take-profit is reached before the planned close.

    Levels are checked on every tick of the client feed. The order is then filled at
    that tick's price, which after a jump can be well past the level.
    """
    for symbol, trades in df.groupby("symbol"):
        sym, feed = cfg["symbols"][symbol], ticks[symbol]
        bid, ask = feed.at(trades["ts"].to_numpy())
        for row, b, k in zip(trades.itertuples(), bid, ask):
            entry = k if row.side > 0 else b
            sl = round(entry - row.side * a["sl_vol"] * sym["daily_vol"] * entry, sym["digits"])
            tp = round(entry + row.side * a["tp_vol"] * sym["daily_vol"] * entry, sym["digits"])
            i0 = np.searchsorted(feed.ts, row.ts, side="right")
            i1 = np.searchsorted(feed.ts, row.close_ts) if row.close_ts != NO_CLOSE else len(feed.ts)
            # a long is closed by selling at the bid, a short by buying at the ask
            exit_px = (feed.bid if row.side > 0 else feed.ask)[i0:i1]
            hit_sl = (exit_px - sl) * row.side <= 0
            hit_tp = (exit_px - tp) * row.side >= 0
            hit = hit_sl | hit_tp
            if hit.any():
                j = int(np.argmax(hit))
                df.at[row.Index, "close_ts"] = feed.ts[i0 + j]
                df.at[row.Index, "close_reason"] = "sl" if hit_sl[j] else "tp"
                df.at[row.Index, "close_level"] = sl if hit_sl[j] else tp
    return df


def random_trader(cfg, a, ticks, rng, pattern):
    """Random entries and sides, a planned holding time, optional stop-loss / take-profit."""
    symbols = pick_symbols(cfg, rng, a.get("n_symbols", 2))
    n = rng.poisson(a["trades_per_day"] * cfg["sim"]["days"] * rng.lognormal(0, 0.5))
    ts = entry_times(cfg, rng, n)
    close = ts + (a["hold_s"] * 1000 * rng.lognormal(0, a["hold_sigma"], n)).astype("int64")
    df = intents(ts, rng.choice(symbols, n), rng.choice([-1, 1], n),
                 draw_lots(rng, a["lot_median"], n), close, pattern)
    return apply_stops(cfg, df, a, ticks) if "sl_vol" in a else df


def scalper(cfg, a, ticks, rng):
    """Trades in the direction of the last few seconds and holds for seconds to minutes."""
    symbols = pick_symbols(cfg, rng, a["n_symbols"])
    n = rng.poisson(a["trades_per_day"] * cfg["sim"]["days"] * rng.lognormal(0, 0.5))
    ts = entry_times(cfg, rng, n, power=2.0)
    symbol = rng.choice(symbols, n)
    side = rng.choice([-1, 1], n)
    for s in symbols:
        m = symbol == s
        move = ticks[s].mid(ts[m]) - ticks[s].mid(ts[m] - a["lookback_s"] * 1000)
        side[m] = np.where(move != 0, np.sign(move), side[m])
    hold_s = rng.choice(a["hold_s_choices"]) * rng.lognormal(0, 0.5, n)
    return intents(ts, symbol, side, draw_lots(rng, a["lot_median"], n),
                   ts + (hold_s * 1000).astype("int64"), "scalp")


def latency_arb(cfg, a, ticks, lps, rng):
    """Buys when the client ask is below LP1's bid (sells in the mirror case).

    The opportunity must still be there after the account's reaction time. The
    position is closed shortly after the client feed has caught up.
    """
    out = []
    for symbol in pick_symbols(cfg, rng, a["n_symbols"]):
        sym, feed, fast = cfg["symbols"][symbol], ticks[symbol], lps[symbol]["LP1"]
        t = np.union1d(feed.ts, fast.ts)
        client_bid, client_ask = feed.at(t)
        fast_bid, fast_ask = fast.at(t)
        need = (sym["markup_pips"] / 2 + a["min_edge_spreads"] * sym["spread_pips"]) * sym["pip"]
        for side, open_now in ((1, fast_bid - client_ask > need), (-1, client_bid - fast_ask > need)):
            starts = np.flatnonzero(open_now[1:] & ~open_now[:-1]) + 1
            ends = np.flatnonzero(~open_now[1:] & open_now[:-1]) + 1
            take = rng.random(len(starts)) < a["participation"]
            decide = t[starts] + rng.integers(*a["reaction_ms"], len(starts))
            still_open = open_now[np.searchsorted(t, decide, side="right") - 1]
            keep = take & still_open
            # when the opportunity that was open at the decision time ends
            caught_up = t[ends[np.minimum(np.searchsorted(ends, starts[keep], side="right"), len(ends) - 1)]]
            ts = decide[keep] + rng.integers(*cfg["bridge"]["network_ms"], keep.sum())
            delay = (rng.uniform(*a["exit_delay_s"], keep.sum()) * 1000).astype("int64")
            close = np.maximum(caught_up, ts) + delay
            out.append(intents(ts, symbol, side, draw_lots(rng, a["lot_median"], keep.sum()),
                               close, "latency_arb"))
    out.append(random_trader(cfg, a["camouflage"], ticks, rng, "camouflage"))
    return pd.concat(out)


def news_trader(cfg, a, ticks, rng):
    """Opens seconds before each release, usually in the right direction; closes within minutes."""
    out = []
    for symbol in pick_symbols(cfg, rng, a["n_symbols"]):
        for step, _ in market.news_steps(cfg):
            if rng.random() > a["participation"]:
                continue
            release = market.start_ms(cfg) + step * market.STEP_MS
            direction = np.sign(ticks[symbol].mid(release + 2000) - ticks[symbol].mid(release - 1000))
            side = int(direction if rng.random() < a["accuracy"] else -direction) or 1
            ts = release - int(rng.uniform(*a["lead_s"]) * 1000)
            close = release + int(rng.uniform(*a["hold_s"]) * 1000)
            out.append(intents([ts], symbol, side, draw_lots(rng, a["lot_median"], 1), close, "news"))
    out.append(random_trader(cfg, a["camouflage"], ticks, rng, "camouflage"))
    return pd.concat(out)


def informed(cfg, a, ticks, rng):
    """Right about the direction over the next horizon more often than not."""
    symbols = pick_symbols(cfg, rng, a["n_symbols"])
    n = rng.poisson(a["trades_per_day"] * cfg["sim"]["days"])
    ts = entry_times(cfg, rng, n)
    symbol = rng.choice(symbols, n)
    horizon = a["horizon_s"] * 1000
    side = rng.choice([-1, 1], n)
    for s in symbols:
        m = symbol == s
        future = np.sign(ticks[s].mid(ts[m] + horizon) - ticks[s].mid(ts[m]))
        right = rng.random(m.sum()) < a["accuracy"]
        side[m] = np.where(future == 0, side[m], np.where(right, future, -future))
    close = ts + (horizon * rng.uniform(0.7, 1.3, n)).astype("int64")
    return intents(ts, symbol, side, draw_lots(rng, a["lot_median"], n), close, "informed")


def swap_carry(cfg, a, rng):
    """Opens on the first morning on the side that would pay swap, and holds to the end."""
    n = a["positions"]
    symbol = rng.choice(a["symbols"], n)
    side = [1 if cfg["symbols"][s]["swap_long"] < 0 else -1 for s in symbol]
    ts = market.start_ms(cfg) + rng.integers(3_600_000, 8 * 3_600_000, n)
    return intents(np.sort(ts), symbol, side, draw_lots(rng, a["lot_median"], n), NO_CLOSE, "carry")


def hedge_pair(cfg, a, ticks, rng, balance, leverage):
    """One account of a pair: a position before each release, sized to use most of the margin.

    balance is the smaller of the two accounts' balances. mirror() gives the other account.
    """
    out = []
    for symbol in a["symbols"]:
        sym = cfg["symbols"][symbol]
        for step, _ in market.news_steps(cfg):
            release = market.start_ms(cfg) + step * market.STEP_MS
            ts = release - int(rng.uniform(*a["lead_s"]) * 1000)
            lot_usd = sym["contract_size"] * ticks[symbol].mid(ts)
            lots = max(0.01, round(a["margin_used"] * balance * leverage / lot_usd, 2))
            close = release + int(rng.uniform(*a["hold_s"]) * 1000)
            out.append(intents([ts], symbol, int(rng.choice([-1, 1])), [lots], close, "hedge_pair"))
    return pd.concat(out)


def mirror(df, a, rng):
    """The partner's side of a hedge pair: the opposite position, a moment later."""
    delay = rng.integers(*a["partner_delay_ms"], len(df))
    return df.assign(side=-df["side"], ts=df["ts"] + delay, close_ts=df["close_ts"] + delay)


def make_intents(cfg, accounts, truth_accounts, ticks, lps, rng):
    """All trade intents of all accounts, in time order."""
    out = []
    balance = accounts.set_index("login")["balance"]
    leverage = accounts.set_index("login")["leverage"]
    waiting = None      # the second half of a hedge pair, for the next login
    for login, archetype in truth_accounts.itertuples(index=False):
        a = cfg["agents"][archetype]
        if a["style"] == "random":
            df = random_trader(cfg, a, ticks, rng, "institutional" if archetype == "institutional" else "retail")
        elif a["style"] == "momentum":
            df = scalper(cfg, a, ticks, rng)
        elif a["style"] == "latency":
            df = latency_arb(cfg, a, ticks, lps, rng)
        elif a["style"] == "news":
            df = news_trader(cfg, a, ticks, rng)
        elif a["style"] == "informed":
            df = informed(cfg, a, ticks, rng)
        elif a["style"] == "carry":
            df = swap_carry(cfg, a, rng)
        elif a["style"] == "hedge_pair":
            if waiting is None:
                smaller = min(balance[login], balance[login + 1])
                df = hedge_pair(cfg, a, ticks, rng, smaller, leverage[login]).assign(partner=login + 1)
                waiting = mirror(df, a, rng).assign(partner=login)
            else:
                df, waiting = waiting, None
        out.append(df.assign(login=login))
    df = pd.concat(out, ignore_index=True)
    end = end_ms(cfg)
    df = df[df["ts"] < end]
    # a position whose planned close is after the last simulated moment stays open
    df.loc[df["close_ts"] >= end, "close_ts"] = NO_CLOSE
    return df.sort_values("ts", ignore_index=True)
