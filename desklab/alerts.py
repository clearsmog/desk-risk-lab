"""Run every alert rule in [alerts] of config.toml and give each alert a severity."""

import pandas as pd

from . import db, detect

COLUMNS = ["ts", "rule", "severity", "entity", "value", "threshold", "detail"]


def house_pnl(con, rule, from_ts, to_ts):
    """House loss since the start of each day, from check 02 once an hour. Alerts when it passes a level."""
    rows = []
    for day in pd.date_range(pd.Timestamp(from_ts).floor("D"), to_ts, freq="D", inclusive="left"):
        total = lambda t: db.run(con, "02", as_of=t)["house_pnl_usd"].sum()
        opening, before = total(day), 0.0
        for hour in pd.date_range(day, min(day + pd.Timedelta(days=1), pd.Timestamp(to_ts)), freq="h")[1:]:
            loss = opening - total(hour)
            if any(loss >= rule[level] > before for level in ("warn", "breach")):
                rows.append((hour, "house", round(loss), f"house P&L {-loss:,.0f} USD since 00:00"))
            before = loss
    return pd.DataFrame(rows, columns=["ts", "entity", "value", "detail"])


def toxic_account(con, cfg, from_ts, to_ts):
    """Accounts that carry a toxic flag at the end of a day and did not the day before."""
    start = pd.Timestamp(cfg["sim"]["start"])
    rows, known = [], set()
    for day_end in pd.date_range(start, to_ts, freq="D")[1:]:
        flagged = detect.flags(con, cfg, start, day_end)
        flagged = flagged[flagged["flag"].isin(detect.TOXIC)]
        for _, f in flagged[~flagged["account"].isin(known)].iterrows():
            if day_end > pd.Timestamp(from_ts):
                rows.append((day_end, str(f["account"]), 1, f"flagged {f['flag']} on {f['n_trades']} trades since the start"))
        known |= set(flagged["account"])
    return pd.DataFrame(rows, columns=["ts", "entity", "value", "detail"])


def run(con, cfg, from_ts, to_ts):
    """All alerts with a timestamp in [from_ts, to_ts), oldest first."""
    out = []
    for name, rule in cfg["alerts"].items():
        if name == "house_pnl":
            found = house_pnl(con, rule, from_ts, to_ts)
        elif name == "toxic_account":
            found = toxic_account(con, cfg, from_ts, to_ts)
        else:
            found = db.run(con, f"alerts/{name}", from_ts=from_ts, to_ts=to_ts, **rule)
        if found.empty:
            continue
        breach = found["value"] >= rule.get("breach", float("inf"))
        found = found.assign(
            rule=name, severity=breach.map({True: "breach", False: "warning"}),
            threshold=breach.map({True: rule.get("breach"), False: rule.get("warn", 1)}),
        )
        out.append(found[COLUMNS])
    if not out:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat(out, ignore_index=True).sort_values("ts", kind="stable").reset_index(drop=True)


def store(cfg, db_path):
    """Run every rule over the whole simulated period and save the result as the alerts table."""
    start = pd.Timestamp(cfg["sim"]["start"])
    with db.connect(db_path, read_only=False) as con:
        found = run(con, cfg, start, start + pd.Timedelta(days=cfg["sim"]["days"]))
        db.store(con, "alerts", found)
    return len(found)
