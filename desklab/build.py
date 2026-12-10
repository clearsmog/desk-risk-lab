"""Run the simulation and write one parquet file (or folder) per table."""

from pathlib import Path

import numpy as np
import pandas as pd

from .sim import feed, lp, market

SYMBOL_COLUMNS = [
    "asset_class", "digits", "pip", "contract_size", "profit_ccy", "spread_pips",
    "markup_pips", "swap_long", "swap_short", "swap_3day", "margin_rate", "limit_usd",
]


def build_market(cfg, out_dir):
    """Write symbols, news_events, lp_quotes, ticks and truth_feed. Returns row counts."""
    out = Path(out_dir)
    (out / "lp_quotes").mkdir(parents=True, exist_ok=True)
    (out / "ticks").mkdir(exist_ok=True)
    counts = {"lp_quotes": 0, "ticks": 0}

    symbols = pd.DataFrame(
        [{"symbol": s, **{c: spec[c] for c in SYMBOL_COLUMNS}} for s, spec in cfg["symbols"].items()]
    )
    symbols.to_parquet(out / "symbols.parquet", index=False)

    news = pd.DataFrame(
        [
            {"ts": market.to_ts(cfg, step), "name": ev["name"],
             "symbols": ",".join(cfg["symbols"]), "importance": ev["importance"]}
            for step, ev in market.news_steps(cfg)
        ],
        columns=["ts", "name", "symbols", "importance"],
    )
    news.to_parquet(out / "news_events.parquet", index=False)

    truth = []
    for i, (symbol, sym) in enumerate(cfg["symbols"].items()):
        # one generator per symbol, so adding a symbol does not change the others
        rng = np.random.default_rng([cfg["sim"]["seed"], i])
        mid, jump_steps = market.mid_path(cfg, sym, rng)
        per_lp = []
        for lp_name in cfg["lps"]:
            q, t = lp.quotes(cfg, symbol, lp_name, mid, jump_steps, rng)
            per_lp.append(q)
            truth.append(t)
        quotes = pd.concat(per_lp).sort_values(["ts", "lp"], ignore_index=True)
        ticks = feed.aggregate(per_lp, sym, symbol, cfg["sim"]["feed_delay_ms"])
        quotes.to_parquet(out / "lp_quotes" / f"{symbol}.parquet", index=False)
        ticks.to_parquet(out / "ticks" / f"{symbol}.parquet", index=False)
        counts["lp_quotes"] += len(quotes)
        counts["ticks"] += len(ticks)

    truth = pd.concat(truth).sort_values(["ts_from", "symbol"], ignore_index=True)
    truth.to_parquet(out / "truth_feed.parquet", index=False)
    counts |= {"symbols": len(symbols), "news_events": len(news), "truth_feed": len(truth)}
    return counts
