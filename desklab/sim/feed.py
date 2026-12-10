"""The client feed: what the MT5 server shows to clients.

Best bid and best ask across the LPs, plus the broker's markup, published after
a short delay. There is no check on how old each LP quote is, so a frozen LP
quote stays in the feed for as long as it is the best price.
"""

import numpy as np
import pandas as pd


def aggregate(lp_quotes, sym, symbol, delay_ms):
    """lp_quotes: list of per-LP quote frames for one symbol. Returns ts, symbol, bid, ask."""
    point = 10.0 ** -sym["digits"]
    ts = np.unique(np.concatenate([q["ts"].to_numpy() for q in lp_quotes]))

    bids, asks = [], []
    for q in lp_quotes:
        # the LP's latest quote at each time; nothing before its first quote
        i = np.searchsorted(q["ts"].to_numpy(), ts, side="right") - 1
        bids.append(np.where(i >= 0, q["bid"].to_numpy()[i], np.nan))
        asks.append(np.where(i >= 0, q["ask"].to_numpy()[i], np.nan))
    bid = np.nanmax(bids, axis=0)
    ask = np.nanmin(asks, axis=0)

    # a crossed book (best bid >= best ask) is collapsed to its midpoint, one point wide
    crossed = bid >= ask
    centre = (bid + ask) / 2
    bid = np.where(crossed, centre - point / 2, bid)
    ask = np.where(crossed, centre + point / 2, ask)

    half_markup = sym["markup_pips"] * sym["pip"] / 2
    bid = np.round(bid - half_markup, sym["digits"])
    ask = np.round(ask + half_markup, sym["digits"])

    ticks = pd.DataFrame(
        {"ts": ts + np.timedelta64(delay_ms, "ms"), "symbol": symbol, "bid": bid, "ask": ask}
    )
    changed = (ticks["bid"].diff() != 0) | (ticks["ask"].diff() != 0)
    return ticks[changed].reset_index(drop=True)
