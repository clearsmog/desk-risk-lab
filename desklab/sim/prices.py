"""Fast lookup of the latest bid and ask at a given time."""

from pathlib import Path

import numpy as np
import pandas as pd


def to_ms(ts):
    """Timestamps (datetime64) to integer milliseconds since 1970."""
    return np.asarray(ts).astype("datetime64[ms]").astype("int64")


class Series:
    """The bid/ask history of one price source for one symbol."""

    def __init__(self, df):
        self.ts = to_ms(df["ts"])
        self.bid = df["bid"].to_numpy()
        self.ask = df["ask"].to_numpy()

    def at(self, ts):
        """Latest (bid, ask) at ts (milliseconds; a number or an array)."""
        i = np.maximum(np.searchsorted(self.ts, ts, side="right") - 1, 0)
        return self.bid[i], self.ask[i]

    def mid(self, ts):
        bid, ask = self.at(ts)
        return (bid + ask) / 2


def load(data_dir, symbols):
    """Return (ticks, lps): ticks[symbol] and lps[symbol][lp] are Series."""
    data_dir = Path(data_dir)
    ticks, lps = {}, {}
    for symbol in symbols:
        ticks[symbol] = Series(pd.read_parquet(data_dir / "ticks" / f"{symbol}.parquet"))
        quotes = pd.read_parquet(data_dir / "lp_quotes" / f"{symbol}.parquet")
        lps[symbol] = {lp: Series(q) for lp, q in quotes.groupby("lp")}
    return ticks, lps
