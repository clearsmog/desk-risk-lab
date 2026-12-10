"""The desk dashboard. Run with: uv run streamlit run app.py"""

import os
from datetime import timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from desklab import charts, config, db, detect

DB = os.environ.get("DESKLAB_DB", "desk.duckdb")
CFG = config.load(os.environ.get("DESKLAB_CONFIG", "config.toml"))
START = pd.Timestamp(CFG["sim"]["start"])
TRAIN_END = START + pd.Timedelta(days=CFG["detect"]["train_days"])
END = START + pd.Timedelta(days=CFG["sim"]["days"])


@st.cache_data(show_spinner=False)
def check(name, **params):
    """One file from sql/, as a DataFrame."""
    with db.connect(DB) as con:
        return db.run(con, name, **params)


@st.cache_data(show_spinner=False)
def flags(from_ts, to_ts):
    with db.connect(DB) as con:
        flagged = detect.flags(con, CFG, from_ts, to_ts)
        return flagged, charts.markout_curves(con, flagged, from_ts, to_ts), detect.score(con, flagged)


@st.cache_data(show_spinner=False)
def quote_window(symbol, lp, ts_from, ts_to):
    with db.connect(DB) as con:
        return charts.quote_window(con, symbol, lp, ts_from, ts_to)


@st.cache_data(show_spinner=False)
def recent_alerts(as_of):
    """Alerts stored by `desklab build` in the 24 hours before as_of, breaches first."""
    with db.connect(DB) as con:
        return con.execute(
            """
            SELECT ts, severity, rule, entity, value, threshold, detail FROM alerts
            WHERE ts <= ?::TIMESTAMP AND ts > ?::TIMESTAMP - INTERVAL 24 HOUR
            ORDER BY severity, ts DESC
            """,
            [as_of, as_of],
        ).df()


def show_sql(*names):
    with st.expander("SQL behind this section"):
        for name in names:
            st.code(db.sql_text(name), language="sql")


def plot(fig):
    fig.update_layout(width=None)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def period():
    """The two periods the client and LP pages can show."""
    options = {f"Days 1-{CFG['detect']['train_days']} (detection period)": (START, TRAIN_END), "Whole week": (START, END)}
    choice = st.segmented_control("Period", list(options), default=list(options)[0], key="period")
    return options[choice or list(options)[0]]


def monitor():
    st.title("Monitor")
    as_of = st.slider(
        "Replay time (UTC)", min_value=START.to_pydatetime(), max_value=END.to_pydatetime(),
        value=(START + pd.Timedelta(days=3, hours=12, minutes=45)).to_pydatetime(),
        step=timedelta(minutes=15), format="ddd D MMM, HH:mm",
    )
    exposure = check("01", as_of=as_of)
    pnl = check("02", as_of=as_of)
    by_book = pnl.groupby("book")["house_pnl_usd"].sum()
    top = exposure.iloc[0]
    breaches = int((exposure["utilisation"] >= 1).sum())
    warnings = int((exposure["utilisation"] >= 0.8).sum()) - breaches

    a, b, c, d, e = st.columns(5)
    a.metric("House P&L since Monday", charts.usd(by_book.sum()))
    b.metric("B-book (minus client P&L)", charts.usd(by_book.get("B-book", 0)))
    c.metric("A-book (markup, commission)", charts.usd(by_book.get("A-book", 0)))
    d.metric("Hedges at LPs", charts.usd(by_book.get("hedge", 0)))
    e.metric("Symbols over limit / over 80%", f"{breaches} / {warnings}")

    left, right = st.columns(2)
    with left:
        plot(charts.exposure_bars(exposure))
    with right:
        st.dataframe(
            exposure, hide_index=True, width="stretch",
            column_config={
                "symbol": "Symbol",
                "client_net_lots": st.column_config.NumberColumn("Clients net", format="%.2f", help="B-book client lots, long minus short"),
                "hedge_lots": st.column_config.NumberColumn("Hedged", format="%.2f"),
                "house_net_lots": st.column_config.NumberColumn("House net", format="%.2f"),
                "house_net_usd": st.column_config.NumberColumn("House net USD", format="localized"),
                "limit_usd": st.column_config.NumberColumn("Limit USD", format="compact"),
                "utilisation": st.column_config.NumberColumn("Used", format="percent"),
            },
        )
    plot(charts.exposure_history(check("01c", from_ts=START, to_ts=as_of)))
    show_sql("01", "01c")

    found = recent_alerts(as_of)
    st.subheader("Alerts in the last 24 hours")
    st.caption(
        f"{(found['severity'] == 'breach').sum()} breaches and {(found['severity'] == 'warning').sum()} warnings. "
        "Rules and thresholds are in config.toml; each rule is a query in sql/alerts/."
    )
    st.dataframe(
        found, hide_index=True, width="stretch", height=280,
        column_config={
            "ts": st.column_config.DatetimeColumn("Time (UTC)", format="ddd HH:mm:ss"),
            "severity": "Severity", "rule": "Rule", "entity": "Entity",
            "value": st.column_config.NumberColumn("Value", format="%.2f"),
            "threshold": st.column_config.NumberColumn("Threshold", format="%.2f"), "detail": "Detail",
        },
    )

    st.subheader("House P&L by symbol and book")
    table = pnl.pivot(index="symbol", columns="book", values="house_pnl_usd").fillna(0)
    table["total"] = table.sum(axis=1)
    table.loc["All symbols"] = table.sum()
    st.dataframe(
        table.reset_index(), hide_index=True, width="stretch",
        column_config={c: st.column_config.NumberColumn(f"{c[0].upper()}{c[1:]} (USD)", format="localized") for c in table.columns} | {"symbol": "Symbol"},
    )
    st.caption(
        f"{top['symbol']} is the largest position at {top['utilisation']:.0%} of its limit. "
        "B-book P&L is realised plus floating; open positions are valued at the reference mid."
    )
    show_sql("02")

    st.subheader("Who the position comes from")
    left, right = st.columns(2)
    with left:
        symbol = st.selectbox("Symbol", list(exposure["symbol"]), key="top_symbol")
        accounts = check("01d", as_of=as_of)
        st.dataframe(
            accounts[accounts["symbol"] == symbol].drop(columns="symbol"), hide_index=True, width="stretch",
            column_config={
                "account": st.column_config.NumberColumn("Account", format="%d"), "grp": "Group",
                "net_lots": st.column_config.NumberColumn("Net lots", format="%.2f"),
                "share": st.column_config.NumberColumn("Share of client net", format="percent"),
            },
        )
    with right:
        routes = check("01b", as_of=as_of)
        st.markdown("Open position and volume by route")
        st.dataframe(
            routes[routes["symbol"] == symbol].drop(columns="symbol"), hide_index=True, width="stretch",
            column_config={
                "route": "Route", "purpose": "Purpose",
                "traded_lots": st.column_config.NumberColumn("Traded lots", format="%.2f"),
                "net_open_lots": st.column_config.NumberColumn("Net open lots", format="%.2f"),
                "net_open_usd": st.column_config.NumberColumn("Net open USD", format="localized"),
            },
        )
    show_sql("01d", "01b")


def flag_name(flag):
    return charts.FLAG_TITLES.get(flag, flag.replace("_", " "))


FLAG_COLUMNS = {
    "account": st.column_config.NumberColumn("Account", format="%d"),
    "grp": "Group", "flag": "Flag",
    "n_trades": st.column_config.NumberColumn("Trades"),
    "pnl_usd": st.column_config.NumberColumn("Client P&L (USD)", format="localized"),
    "median_hold_s": st.column_config.NumberColumn("Median hold (s)", format="%.0f"),
    "share_under_10s": st.column_config.NumberColumn("Held under 10s", format="percent"),
    "t_1s": st.column_config.NumberColumn("t, 1s markout", format="%.1f"),
    "t_60s": st.column_config.NumberColumn("t, 60s", format="%.1f"),
    "t_300s": st.column_config.NumberColumn("t, 300s", format="%.1f"),
    "share_stale": st.column_config.NumberColumn("Entries on stale price", format="percent"),
    "share_news_lots": st.column_config.NumberColumn("Volume near news", format="percent"),
    "swap_avoided_usd": st.column_config.NumberColumn("Swap avoided (USD)", format="localized"),
}


def clients():
    st.title("Client flow")
    from_ts, to_ts = period()
    flagged, curves, (matrix, summary) = flags(from_ts, to_ts)
    counts = flagged["flag"].value_counts()
    st.caption(
        f"{len(flagged)} accounts traded. Flagged: "
        + ", ".join(f"{flag_name(f)} {n}" for f, n in counts.items() if f != "none")
        + ". Markout is the move of the reference mid in the client's favour after the fill."
    )
    plot(curves)

    st.subheader("Accounts")
    only_flagged = st.toggle("Flagged accounts only", value=True)
    table = flagged[flagged["flag"] != "none"] if only_flagged else flagged
    table = table[["account", "grp", "flag"] + [c for c in FLAG_COLUMNS if c not in ("account", "grp", "flag")]]
    table = table.assign(flag=table["flag"].map(flag_name), swap_avoided_usd=table["swap_avoided_usd"] + 0.0)
    picked = st.dataframe(
        table, hide_index=True, width="stretch", height=330, column_config=FLAG_COLUMNS,
        on_select="rerun", selection_mode="single-row", key="accounts",
    )
    show_sql("09", "03", "04", "05", "06")

    if table.empty:
        st.info("No account is flagged in this period. Turn the switch off to list every account.")
        return
    rows = picked.selection.rows
    account = int(table.iloc[rows[0]]["account"]) if rows else int(table.iloc[0]["account"])
    row = flagged[flagged["account"] == account].iloc[0]
    st.subheader(f"Account {account}")
    st.caption(f"Group {row['grp']}. Select a row in the table above to change the account.")
    trades = check("03b", account=account, from_ts=from_ts, to_ts=to_ts)
    markout = check("04", from_ts=from_ts, to_ts=to_ts)
    a, b, c, d, e = st.columns(5)
    a.metric("Flag", flag_name(row["flag"]))
    b.metric("Trades", f"{int(row['n_trades'])}")
    c.metric("Client P&L", charts.usd(0 if pd.isna(row["pnl_usd"]) else row["pnl_usd"]))
    d.metric("Median hold", "open" if pd.isna(row["median_hold_s"]) else f"{row['median_hold_s']:.0f} s")
    e.metric("Entries on a stale price", f"{row['share_stale']:.0%}")
    left, right = st.columns(2)
    with left:
        plot(charts.account_markout(markout[markout["account"] == account]))
    with right:
        plot(charts.hold_times(trades))
    st.dataframe(
        trades, hide_index=True, width="stretch", height=300,
        column_config={
            "ts": st.column_config.DatetimeColumn("Opened (UTC)", format="ddd HH:mm:ss.SSS"),
            "symbol": "Symbol", "side": st.column_config.NumberColumn("Side", help="1 buy, -1 sell"),
            "lots": st.column_config.NumberColumn("Lots", format="%.2f"), "price": "Fill", "route": "Route",
            "hold_s": st.column_config.NumberColumn("Hold (s)", format="%.1f"),
            "pnl_usd": st.column_config.NumberColumn("P&L", format="dollar"),
            "edge_spreads": st.column_config.NumberColumn("Edge at fill (spreads)", format="%.2f", help="Above 0.5: the fill was on a price behind the market"),
            "markout_1s_pips": st.column_config.NumberColumn("Markout 1s (pips)", format="%.2f"),
            "markout_60s_pips": st.column_config.NumberColumn("Markout 60s (pips)", format="%.2f"),
        },
    )
    show_sql("03b")

    with st.expander("How the flags compare with the labels planted in the simulation"):
        st.markdown("Rows are the behaviour each account was generated with. The checks never read these labels.")
        st.dataframe(matrix, width="stretch")
        st.dataframe(summary, hide_index=True, width="stretch")


def quality():
    st.title("LP and feed quality")
    from_ts, to_ts = period()
    lp = check("07", from_ts=from_ts, to_ts=to_ts)
    st.dataframe(
        lp[lp["symbol"] == "ALL"].drop(columns="symbol"), hide_index=True, width="stretch",
        column_config={
            "lp": "LP", "orders": st.column_config.NumberColumn("Orders"),
            "reject_rate": st.column_config.NumberColumn("Rejected", format="percent"),
            "latency_p50_ms": st.column_config.NumberColumn("Latency p50 (ms)", format="%.0f"),
            "latency_p95_ms": st.column_config.NumberColumn("Latency p95 (ms)", format="%.0f"),
            "slippage_spreads": st.column_config.NumberColumn("Mean slippage (spreads)", format="%.3f", help="Above zero is against the house"),
            "share_worse": st.column_config.NumberColumn("Fills worse", format="percent"),
            "share_better": st.column_config.NumberColumn("Fills better", format="percent"),
            "eff_spread_spreads": st.column_config.NumberColumn("Effective spread (spreads)", format="%.2f"),
        },
    )
    left, right = st.columns(2)
    with left:
        plot(charts.lp_rejects(lp))
    with right:
        plot(charts.lp_slippage(lp))
    show_sql("07")

    st.subheader("Feed faults")
    episodes = check("08", from_ts=from_ts, to_ts=to_ts)
    episodes = episodes.assign(kind=episodes["kind"].map({"stale": "frozen quote", "off_market": "off-market quote"}))
    if episodes.empty:
        st.info("No feed fault was found in this period.")
        return
    by_lp = episodes.groupby(["lp", "kind"]).size()
    st.caption(
        "Found from the quotes alone: an LP more than 1.5 normal spreads from the middle of the three LPs. "
        + ", ".join(f"{lp_} {kind} {n}" for (lp_, kind), n in by_lp.items()) + "."
    )
    left, right = st.columns(2)
    with left:
        plot(charts.faults_by_hour(episodes))
        worst = episodes.sort_values("max_gap_spreads", ascending=False).head(200).reset_index(drop=True)
        picked = st.dataframe(
            worst, hide_index=True, width="stretch", height=280,
            on_select="rerun", selection_mode="single-row", key="episodes",
            column_config={
                "lp": "LP", "symbol": "Symbol", "kind": "Kind",
                "ts_from": st.column_config.DatetimeColumn("From (UTC)", format="ddd HH:mm:ss.SSS"),
                "ts_to": st.column_config.DatetimeColumn("To", format="HH:mm:ss.SSS"),
                "held_ms": st.column_config.NumberColumn("Lasted (ms)"),
                "max_gap_spreads": st.column_config.NumberColumn("Max gap", format="%.1f", help="Largest distance from the other LPs, in normal spreads"),
            },
        )
    with right:
        ep = worst.iloc[picked.selection.rows[0] if picked.selection.rows else 0]
        plot(quote_window(ep["symbol"], ep["lp"], ep["ts_from"], ep["ts_to"]).update_layout(height=600))
        st.caption("The 200 largest episodes are listed. Select a row to see the quotes around it.")
    show_sql("08")

    st.subheader("Client spread")
    plot(charts.spread_by_hour(check("08b", from_ts=from_ts, to_ts=to_ts)))
    show_sql("08b")


@st.cache_data(show_spinner=False)
def routing_whatif():
    with db.connect(DB) as con:
        return detect.routing(con, CFG, (START, TRAIN_END), (TRAIN_END, END))


def routing():
    st.title("Routing and hedging")
    accounts, by_flag, policies = routing_whatif()
    days = CFG["detect"]["train_days"]
    st.caption(
        f"Accounts are flagged on days 1-{days} only. The table compares what the house would have made on the "
        f"trades opened on days {days + 1}-{CFG['sim']['days']}, so the flags never saw the trades they are judged on. "
        "Accounts already on the A-book (the institutional group) are left out."
    )
    left, right = st.columns(2)
    with left:
        plot(charts.routing_policies(policies))
    with right:
        st.dataframe(
            policies, hide_index=True, width="stretch",
            column_config={
                "policy": "Policy", "accounts_on_a_book": st.column_config.NumberColumn("On A-book"),
                "b_book_pnl_usd": st.column_config.NumberColumn("B-book (USD)", format="localized", help="Minus the P&L of the clients kept on the B-book"),
                "a_book_markup_usd": st.column_config.NumberColumn("A-book (USD)", format="localized", help="Markup kept on the trades passed to an LP"),
                "house_pnl_usd": st.column_config.NumberColumn("House (USD)", format="localized"),
            },
        )
    st.subheader("Where the difference comes from")
    money = {
        "client_pnl_usd": st.column_config.NumberColumn("Client P&L (USD)", format="localized", help="What the house loses if it keeps these trades"),
        "markup_usd": st.column_config.NumberColumn("Markup (USD)", format="localized", help="What the house keeps if it passes them to an LP"),
        "to_a_book": st.column_config.CheckboxColumn("Moved to A-book"), "trades": st.column_config.NumberColumn("Trades"),
    }
    left, right = st.columns(2)
    with left:
        st.markdown("By flag")
        st.dataframe(
            by_flag.assign(flag=by_flag["flag"].map(flag_name)), hide_index=True, width="stretch",
            column_config=money | {"flag": "Flag", "accounts": st.column_config.NumberColumn("Accounts")},
        )
    with right:
        st.markdown("The accounts moved to the A-book")
        moved = accounts[accounts["to_a_book"]].drop(columns="to_a_book")
        st.dataframe(
            moved.assign(flag=moved["flag"].map(flag_name)), hide_index=True, width="stretch",
            column_config=money | {"flag": "Flag", "account": st.column_config.NumberColumn("Account", format="%d")},
        )
    show_sql("13")

    st.subheader("Overflow hedges")
    hedges = check("14", from_ts=START, to_ts=END)
    pnl = check("02", as_of=END)
    b = CFG["bridge"]
    st.caption(
        f"When a symbol's house position passes its limit the bridge hedges it back to {b['hedge_to']:.0%} of the limit at the "
        f"best-priced LP. When the clients' position shrinks and the hedge has pushed the house more than {b['unwind_at']:.0%} of "
        f"the limit the other way, the hedge is cut. Hedge P&L for the week: {charts.usd(pnl[pnl['book'] == 'hedge']['house_pnl_usd'].sum())}."
    )
    hedges = hedges.assign(price_fill=hedges["price_fill"].map(lambda p: "—" if pd.isna(p) else f"{p:g}"))
    st.dataframe(
        hedges, hide_index=True, width="stretch", height=320,
        column_config={
            "ts": st.column_config.DatetimeColumn("Time (UTC)", format="ddd HH:mm:ss"), "symbol": "Symbol", "lp": "LP",
            "side": "Side", "lots": st.column_config.NumberColumn("Lots", format="%.2f"), "status": "Status",
            "price_fill": "Fill", "latency_ms": st.column_config.NumberColumn("Latency (ms)"),
            "hedge_position_lots": st.column_config.NumberColumn("Hedge position after (lots)", format="%.2f"),
        },
    )
    show_sql("14")


if __name__ == "__main__":
    st.set_page_config(page_title="Desk risk lab", layout="wide")
    if not Path(DB).exists():
        st.error(f"No database at {DB}. Build the simulated week first: `uv run desklab build`")
        st.stop()
    st.navigation(
        [
            st.Page(monitor, title="Monitor", url_path="monitor", default=True),
            st.Page(clients, title="Client flow", url_path="clients"),
            st.Page(quality, title="LP and feed quality", url_path="quality"),
            st.Page(routing, title="Routing and hedging", url_path="routing"),
        ],
        position="top",
    ).run()
