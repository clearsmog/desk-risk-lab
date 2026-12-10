"""Liquidity-provider quotes around the true mid.

Each LP re-quotes when the mid moves, with its own spread, its own delay and
its own size. The slow LP also freezes its
quote for short periods and occasionally sends an off-market price. Those
episodes are returned separately as ground truth.
"""

import numpy as np
import pandas as pd

from . import market


def stale_windows(lp, jump_steps, act, days, rng):
    """(start_step, end_step) of each freeze, non-overlapping and sorted."""
    n = len(act)
    lo, hi = (int(s * 1000 / market.STEP_MS) for s in lp["stale_s"])
    n_random = rng.poisson(lp["stale_per_day"] * days)
    starts = rng.choice(n, size=n_random, replace=False, p=act / act.sum())
    # a freeze that begins one step before a sudden move leaves the pre-move price on screen
    on_jump = jump_steps[rng.random(len(jump_steps)) < lp["stale_on_jump"]] - 1
    starts = np.sort(np.concatenate([starts, on_jump]))
    ends = starts + rng.integers(lo, hi + 1, len(starts))
    windows, last_end = [], -1
    for s, e in zip(starts, ends):
        if s > last_end and e < n:
            windows.append((int(s), int(e)))
            last_end = e
    return windows


def quotes(cfg, symbol, lp_name, mid, jump_steps, rng):
    """Return (quotes, truth) for one LP and one symbol.

    quotes: ts, lp, symbol, bid, ask, bid_size, ask_size (one row per price change)
    truth:  ts_from, ts_to, symbol, lp, kind ('stale' or 'off_market')
    """
    sym, lp, m = cfg["symbols"][symbol], cfg["lps"][lp_name], cfg["market"]
    n = len(mid)
    act = market.activity(cfg)
    news = [s for s, _ in market.news_steps(cfg)]
    point = 10.0 ** -sym["digits"]
    spread = sym["spread_pips"] * sym["pip"]

    # every LP re-quotes whenever the true mid moves, unless it is frozen
    moved = np.diff(mid, prepend=np.nan) != 0
    update = moved.copy()
    windows = stale_windows(lp, jump_steps, act, cfg["sim"]["days"], rng) if "stale_s" in lp else []
    # a freeze only matters if the market moved while it lasted
    windows = [(s, e) for s, e in windows if moved[s:e].any()]
    for s, e in windows:
        update[s:e] = False
    steps = np.flatnonzero(update)

    quote_mid = mid[steps] + rng.normal(0, 0.1 * spread, len(steps))
    n_off = rng.poisson(lp.get("off_market_per_day", 0) * cfg["sim"]["days"])
    off = rng.choice(len(steps), size=n_off, replace=False)
    quote_mid[off] += rng.choice([-1, 1], n_off) * lp.get("off_market_spreads", 0) * spread

    widen = 1.0 + m["news_widen"] * market.decay_after(
        n, news, m["news_widen_tau_s"], m["news_widen_lead_s"]
    )
    half = spread * lp["spread_mult"] * widen[steps] / 2
    bid = np.round(quote_mid - half, sym["digits"])
    ask = np.maximum(np.round(quote_mid + half, sym["digits"]), bid + point)
    ask = np.round(ask, sym["digits"])

    in_news = widen[steps] > 1.5
    size = lp["size_lots"] * np.where(in_news, 0.3, 1.0)
    jitter = rng.integers(0, 10, len(steps))
    q = pd.DataFrame(
        {
            "ts": market.to_ts(cfg, steps, lp["lag_ms"] + jitter),
            "lp": lp_name,
            "symbol": symbol,
            "bid": bid,
            "ask": ask,
            "bid_size": size * rng.choice([0.5, 1.0, 2.0], len(steps)),
            "ask_size": size * rng.choice([0.5, 1.0, 2.0], len(steps)),
        }
    )
    is_off = np.zeros(len(q), dtype=bool)
    is_off[off] = True
    changed = (q["bid"].diff() != 0) | (q["ask"].diff() != 0) | is_off
    q, is_off = q[changed].reset_index(drop=True), is_off[changed.to_numpy()]

    truth = []
    ts = q["ts"].to_numpy()
    for s, e in windows:
        # the freeze lasts until the LP's first quote after the window
        nxt = np.searchsorted(ts, market.to_ts(cfg, e, lp["lag_ms"]))
        if nxt < len(ts):
            truth.append((market.to_ts(cfg, s, lp["lag_ms"]), ts[nxt], symbol, lp_name, "stale"))
    for i in np.flatnonzero(is_off):
        if i + 1 < len(ts):
            truth.append((ts[i], ts[i + 1], symbol, lp_name, "off_market"))
    truth = pd.DataFrame(truth, columns=["ts_from", "ts_to", "symbol", "lp", "kind"])
    return q, truth
