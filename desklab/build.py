"""Run the simulation and write one parquet file (or folder) per table."""

from pathlib import Path

import numpy as np
import pandas as pd

from .sim import agents, bridge, feed, lp, market, prices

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

    tiers = pd.DataFrame(
        [
            {"asset_class": asset_class, "from_lots": float(lower), "to_lots": float(upper), "leverage": leverage}
            for asset_class, steps in cfg["margin_tiers"].items()
            for lower, (upper, leverage) in zip([0] + [s[0] for s in steps], steps)
        ]
    )
    tiers.to_parquet(out / "margin_tiers.parquet", index=False)

    truth = pd.concat(truth).sort_values(["ts_from", "symbol"], ignore_index=True)
    truth.to_parquet(out / "truth_feed.parquet", index=False)
    counts |= {"symbols": len(symbols), "news_events": len(news), "truth_feed": len(truth)}
    return counts


def build_flow(cfg, out_dir):
    """Write accounts, routing_rules, orders, deals, lp_fills, margin_events, balance_ops and the truth tables."""
    out = Path(out_dir)
    # a separate generator, so changing the clients does not change the market
    rng = np.random.default_rng([cfg["sim"]["seed"], 1000])
    ticks, lps = prices.load(out, cfg["symbols"])

    accounts, truth_accounts = agents.make_accounts(cfg, rng)
    rules = pd.DataFrame(
        [
            {"grp": grp, "symbol": symbol, "book": g["book"], "valid_from": market.to_ts(cfg, 0)}
            for grp, g in cfg["groups"].items()
            for symbol in cfg["symbols"]
        ]
    )
    intents = agents.make_intents(cfg, accounts, truth_accounts, ticks, lps, rng)
    tables = bridge.run(cfg, accounts, intents, ticks, lps, rng)
    tables |= {"accounts": accounts, "routing_rules": rules, "truth_accounts": truth_accounts}
    for name, df in tables.items():
        df.to_parquet(out / f"{name}.parquet", index=False)
    return {name: len(df) for name, df in tables.items()}
