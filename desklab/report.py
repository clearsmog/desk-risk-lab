"""The daily desk report: one Markdown page for one day, built from the checks in sql/."""

import pandas as pd

from . import alerts, db, detect


def table(df, digits=None):
    """A DataFrame as a Markdown table. digits: decimals per column; other numbers get thousands separators."""
    digits = digits or {}

    def cell(col, v):
        if pd.isna(v):
            return ""
        if col in digits:
            return f"{v:,.{digits[col]}f}"
        if isinstance(v, float) or col.endswith("_usd"):
            return f"{v:,.0f}"
        return str(v)

    lines = ["| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(cell(c, v) for c, v in row.items()) + " |" for _, row in df.iterrows()]
    return "\n".join(lines)


def build(con, cfg, date):
    start = pd.Timestamp(cfg["sim"]["start"])
    day, end = pd.Timestamp(date), pd.Timestamp(date) + pd.Timedelta(days=1)

    # house P&L for the day = P&L at the end of the day minus P&L at its start
    keys = ["symbol", "book"]
    pnl = db.run(con, "02", as_of=end).set_index(keys)["house_pnl_usd"].sub(
        db.run(con, "02", as_of=day).set_index(keys)["house_pnl_usd"], fill_value=0
    )
    pnl = pnl.unstack("book").fillna(0)
    pnl["total"] = pnl.sum(axis=1)
    pnl.loc["All symbols"] = pnl.sum()

    exposure = db.run(con, "01", as_of=end)
    history = db.run(con, "01c", from_ts=start, to_ts=end)
    history = history[history["ts"] > day]
    peak = history.loc[history.groupby("symbol")["signed_utilisation"].apply(lambda s: s.abs().idxmax())]
    exposure = exposure.merge(
        peak.assign(peak=peak["signed_utilisation"].abs(), peak_time=peak["ts"].dt.strftime("%H:%M"))[
            ["symbol", "peak", "peak_time"]
        ], on="symbol",
    )[["symbol", "house_net_lots", "house_net_usd", "limit_usd", "utilisation", "peak", "peak_time"]]

    found = alerts.run(con, cfg, day, end)
    counts = found.groupby(["rule", "severity"]).size().unstack(fill_value=0).reindex(columns=["breach", "warning"], fill_value=0)
    breaches = found[found["severity"] == "breach"].assign(time=lambda d: d["ts"].dt.strftime("%H:%M:%S"))

    flagged = detect.flags(con, cfg, start, end)
    toxic = flagged[flagged["flag"].isin(detect.TOXIC)][
        ["account", "grp", "ib", "flag", "n_trades", "pnl_usd", "t_1s", "t_60s", "share_stale", "share_news_lots"]
    ].sort_values(["flag", "account"])
    new = found[found["rule"] == "toxic_account"]["entity"].tolist()

    scorecard = db.run(con, "03", from_ts=day, to_ts=end).dropna(subset=["pnl_usd"]).sort_values("pnl_usd")
    cols = ["account", "grp", "n_trades", "lots", "pnl_usd", "win_rate", "median_hold_s"]
    lp = db.run(con, "07", from_ts=day, to_ts=end).query("symbol == 'ALL'").drop(columns="symbol")
    faults = db.run(con, "08", from_ts=day, to_ts=end)
    breaks = db.run(con, "12", from_ts=day, to_ts=end)
    margin = db.run(con, "10", as_of=end, **cfg["margin"]).query("status != 'ok'")
    stops = db.run(con, "10c", from_ts=day, to_ts=end)[
        ["ts", "account", "grp", "ib", "symbols", "margin_level", "closed_pnl_usd", "reset_usd"]
    ]
    near = db.run(con, "10b", as_of=end, **cfg["margin"]).head(5)[
        ["account", "ib", "symbol", "net_lots", "margin_level", "move_pct", "stop_out_price"]
    ]
    ibs = detect.with_flags(con, flagged, "03c", from_ts=start, to_ts=end)
    linked = db.run(con, "17", from_ts=start, to_ts=end, **cfg["flags"]).drop(columns=["first_ts"])
    linked["last_ts"] = linked["last_ts"].dt.strftime("%a %H:%M")
    swaps = db.run(con, "11b", from_ts=day, to_ts=end)
    swap_errors = db.run(con, "11", from_ts=day, to_ts=end)
    a_deals = con.execute(
        "SELECT count(*) FROM deals WHERE route <> 'B-book' AND ts >= ? AND ts < ?", [day, end]
    ).fetchall()[0][0]

    parts = [
        f"# Desk report, {day:%A %d %B %Y}",
        "Simulated data. Times are UTC. Every table comes from a query in `sql/`.",
        f"House P&L for the day was {pnl.loc['All symbols', 'total']:,.0f} USD. "
        f"Alerts: {len(breaches)} at breach level, {len(found) - len(breaches)} at warning level. "
        + (f"Newly flagged accounts: {', '.join(new)}." if new else "No account was newly flagged."),
        "## House P&L for the day, USD (check 02)",
        table(pnl.reset_index()),
        "## Position at the end of the day and the day's peak (checks 01, 01c)",
        table(exposure, {"house_net_lots": 2, "utilisation": 2, "peak": 2}),
        "## Alerts",
        table(counts.reset_index()) if len(found) else "None.",
    ]
    if len(breaches):
        parts += ["Breaches:", table(breaches[["time", "rule", "entity", "value", "threshold", "detail"]], {"value": 2, "threshold": 2})]
    parts += [
        "## Accounts carrying a toxic flag, on all trades up to the end of the day (check 09)",
        table(toxic, {"t_1s": 1, "t_60s": 1, "share_stale": 2, "share_news_lots": 2}) if len(toxic) else "None.",
        "## Client P&L on trades opened today (check 03)",
        "Five largest winners:",
        table(scorecard.tail(5)[::-1][cols], {"lots": 2, "win_rate": 2}),
        "Five largest losers:",
        table(scorecard.head(5)[cols], {"lots": 2, "win_rate": 2}),
        "## LP execution (check 07)",
        table(lp, {"reject_rate": 3, "slippage_spreads": 3, "share_worse": 3, "share_better": 3, "eff_spread_spreads": 2}),
        "## LP feed faults (check 08)",
        table(faults.groupby(["lp", "kind"]).size().rename("episodes").reset_index()) if len(faults) else "None found.",
        "## Introducing brokers, on all trades up to the end of the day (check 03c)",
        table(ibs, {"lots": 0, "share_winning": 2, "markout_1s": 2}),
        "Linked pairs (check 17): " + ("none found." if linked.empty else "\n\n" + table(linked, {"share": 2, "lots_each": 2})),
        "## Margin (checks 10, 10b, 10c)",
        "Stopped out today:",
        table(stops.assign(ts=stops["ts"].dt.strftime("%H:%M:%S")), {"margin_level": 2}) if len(stops) else "None.",
        "On margin call or under the stop-out level at the end of the day:",
        table(margin, {"margin_level": 2}) if len(margin) else "None.",
        "Nearest to a stop-out at the end of the day (move_pct: how far the symbol has to move):",
        table(near, {"net_lots": 2, "margin_level": 2, "move_pct": 2, "stop_out_price": 2}),
        "## Swaps charged at the 22:00 rollover (checks 11, 11b)",
        (table(swaps.assign(ts=swaps["ts"].dt.strftime("%a %H:%M")), {"lots": 2}) if len(swaps) else "No rollover.")
        + f"\n\nSwap check against the symbol table: {'no errors' if swap_errors.empty else f'{len(swap_errors)} errors'}.",
        "## Reconciliation with LPs (check 12)",
        f"{a_deals:,} A-book deals compared with LP fills: "
        + ("all match." if breaks.empty else f"{len(breaks)} breaks.\n\n" + table(breaks, {"our_lots": 2, "lp_lots": 2})),
    ]
    return "\n\n".join(parts) + "\n"
