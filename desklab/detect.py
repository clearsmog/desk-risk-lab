"""Flag accounts from the SQL checks, and score the flags against the simulation's labels."""

import pandas as pd

from . import db

# which flag each planted archetype should get
EXPECTED = {
    "latency_arb": "latency_arb",
    "news_trader": "news",
    "informed": "informed",
    "swap_carry": "swap_abuse",
    "scalper": "scalping_watch",
    "hedge_pair": "linked_hedge",
}
TOXIC = ["latency_arb", "news", "informed", "swap_abuse", "linked_hedge"]


def flags(con, cfg, from_ts, to_ts):
    """Run checks 03 to 06 and 17 for the period, then the flag rules on their results."""
    window = {"from_ts": from_ts, "to_ts": to_ts}
    inputs = {"scorecard": "03", "markout": "04", "stale": "05", "news": "06", "linked": "17"}
    for table, check in inputs.items():
        con.register(table, db.run(con, check, **window, **cfg["flags"]))
    out = db.run(con, "09", **cfg["flags"])
    for table in inputs:
        con.unregister(table)
    return out


def with_flags(con, flagged, check, **params):
    """Run a check that reads the flags (03c, 13) with them registered as the table flagged."""
    con.register("flagged", flagged[["account", "flag"]])
    out = db.run(con, check, **params)
    con.unregister("flagged")
    return out


def score(con, flagged):
    """Compare flags with truth_accounts. Returns (confusion matrix, precision and recall)."""
    truth = con.execute("SELECT login AS account, archetype FROM truth_accounts").df()
    both = truth.merge(flagged[["account", "flag"]], on="account", how="left").fillna({"flag": "no trades"})
    matrix = pd.crosstab(both["archetype"], both["flag"])
    rows = []
    for archetype, flag in EXPECTED.items():
        planted, raised = both["archetype"] == archetype, both["flag"] == flag
        hit = (planted & raised).sum()
        rows.append(
            {"flag": flag, "planted": planted.sum(), "flagged": raised.sum(), "correct": hit,
             "precision": hit / raised.sum() if raised.sum() else float("nan"),
             "recall": hit / planted.sum()}
        )
    return matrix, pd.DataFrame(rows)


def routing(con, cfg, train, test):
    """Flag on the train period, then compare routing policies on the test period (check 13).

    Returns (per account, per flag, per policy). House P&L per policy:
    all B-book = minus every client's P&L; all A-book = markup on every trade;
    by flag = A-book for accounts flagged latency_arb, news or informed, B-book for the rest;
    widen = everyone on the B-book, the same flagged accounts quoted a wider spread.
    """
    flagged = flags(con, cfg, *train)
    wider = cfg["routing"]["widen_spreads"]
    accounts = with_flags(con, flagged, "13", from_ts=test[0], to_ts=test[1], widen_spreads=wider)
    by_flag = accounts.groupby(["flag", "to_a_book"], as_index=False).agg(
        accounts=("account", "count"), trades=("trades", "sum"),
        client_pnl_usd=("client_pnl_usd", "sum"), markup_usd=("markup_usd", "sum"),
        widen_usd=("widen_usd", "sum"),
    ).sort_values("client_pnl_usd", ascending=False)
    a = accounts["to_a_book"]
    kept, passed = -accounts["client_pnl_usd"], accounts["markup_usd"]
    policies = pd.DataFrame(
        [
            ("all B-book", 0, kept.sum(), 0.0),
            ("all A-book", len(accounts), 0.0, passed.sum()),
            ("A-book the flagged accounts", int(a.sum()), kept[~a].sum(), passed[a].sum()),
            (f"B-book, flagged accounts {wider:g} spreads wider", 0, kept.sum() + accounts["widen_usd"][a].sum(), 0.0),
        ],
        columns=["policy", "accounts_on_a_book", "b_book_pnl_usd", "a_book_markup_usd"],
    )
    policies["house_pnl_usd"] = policies["b_book_pnl_usd"] + policies["a_book_markup_usd"]
    return accounts, by_flag, policies


def score_feed(con, from_ts, to_ts):
    """Compare the feed faults found by check 08 with truth_feed (same LP and symbol, overlapping in time)."""
    found = db.run(con, "08", from_ts=from_ts, to_ts=to_ts)
    truth = con.execute(
        "SELECT * FROM truth_feed WHERE ts_from >= ? AND ts_from < ?", [from_ts, to_ts]
    ).df()
    both = found.merge(truth, on=["lp", "symbol"], suffixes=("", "_true"))
    both = both[(both["ts_from"] < both["ts_to_true"]) & (both["ts_to"] > both["ts_from_true"])]
    found_ok = len(both[["lp", "symbol", "ts_from"]].drop_duplicates())
    truth_hit = len(both[["lp", "symbol", "ts_from_true"]].drop_duplicates())
    return {
        "found": len(found), "labelled": len(truth),
        "precision": found_ok / len(found), "recall": truth_hit / len(truth),
        "found_by_lp": found["lp"].value_counts().to_dict(),
    }


def markout_pandas(con, from_ts, to_ts, horizons=(1, 5, 30, 60, 300)):
    """The markouts view again, in pandas with merge_asof (Drill D4). Used to cross-check the SQL."""
    trades = con.execute(
        "SELECT position_id, account, symbol, ts, side, price FROM trades WHERE ts >= ? AND ts < ?",
        [from_ts, to_ts],
    ).df()
    ref = con.execute("SELECT symbol, ts, mid FROM ref_mid ORDER BY ts").df()
    pip = con.execute("SELECT symbol, pip FROM symbols").df().set_index("symbol")["pip"]
    out = []
    for h in horizons:
        t = trades.assign(horizon_s=h, at=trades["ts"] + pd.Timedelta(seconds=h)).sort_values("at")
        m = pd.merge_asof(t, ref, left_on="at", right_on="ts", by="symbol", suffixes=("", "_ref"))
        m["markout_pips"] = m["side"] * (m["mid"] - m["price"]) / m["symbol"].map(pip)
        out.append(m[["position_id", "account", "symbol", "ts", "horizon_s", "markout_pips"]])
    return pd.concat(out, ignore_index=True)
