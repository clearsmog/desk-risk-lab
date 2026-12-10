"""Charts for the README and the dashboard. Each function returns a plotly figure."""

import plotly.graph_objects as go
from plotly.subplots import make_subplots

LP_COLOURS = {"LP1": "#1f77b4", "LP2": "#2ca02c", "LP3": "#d62728"}


def stale_episode(con, symbol="EURUSD", pad_s=2.0):
    """The freeze during which the other LPs moved furthest: LP asks and the client ask."""
    ep = con.execute(
        """
        SELECT f.ts_from, f.ts_to, f.lp, abs(b.ask - a.ask) AS move
        FROM truth_feed f
        ASOF JOIN (SELECT * FROM lp_quotes WHERE lp = 'LP1') a
          ON a.symbol = f.symbol AND f.ts_from >= a.ts
        ASOF JOIN (SELECT * FROM lp_quotes WHERE lp = 'LP1') b
          ON b.symbol = f.symbol AND f.ts_to >= b.ts
        WHERE f.symbol = ? AND f.kind = 'stale'
        ORDER BY move DESC LIMIT 1
        """,
        [symbol],
    ).fetchone()
    ts_from, ts_to, stale_lp, _ = ep
    window = "ts BETWEEN ?::TIMESTAMP - to_milliseconds(?) AND ?::TIMESTAMP + to_milliseconds(?)"
    args = [symbol, ts_from, pad_s * 1000, ts_to, pad_s * 1000]
    quotes = con.execute(
        f"SELECT ts, lp, ask FROM lp_quotes WHERE symbol = ? AND {window} ORDER BY ts", args
    ).df()
    ticks = con.execute(
        f"SELECT ts, ask FROM ticks WHERE symbol = ? AND {window} ORDER BY ts", args
    ).df()

    fig = go.Figure()
    for lp, q in quotes.groupby("lp"):
        fig.add_scatter(
            x=q["ts"], y=q["ask"], name=f"{lp} ask", mode="lines+markers",
            line=dict(shape="hv", color=LP_COLOURS[lp], width=1.5), marker=dict(size=4),
        )
    fig.add_scatter(
        x=ticks["ts"], y=ticks["ask"], name="client feed ask (with markup)", mode="lines",
        line=dict(shape="hv", color="black", width=2.5, dash="dot"),
    )
    fig.add_vrect(x0=ts_from, x1=ts_to, fillcolor=LP_COLOURS[stale_lp], opacity=0.08, line_width=0)
    digits = con.execute("SELECT digits FROM symbols WHERE symbol = ?", [symbol]).fetchone()[0]
    fig.update_layout(
        title=f"{symbol}: {stale_lp} stops updating while the market moves (shaded)",
        template="plotly_white", width=900, height=480,
        xaxis_title="time (UTC)", yaxis_title="ask price", yaxis_tickformat=f".{digits}f",
        legend=dict(orientation="h", y=-0.2),
    )
    return fig


FLAG_TITLES = {
    "latency_arb": "latency arbitrage", "news": "news", "informed": "informed",
    "scalping_watch": "scalping (watch)", "none": "not flagged",
}


def markout_curves(con, flagged, from_ts, to_ts):
    """Mean markout by horizon for each flag group, one panel per group.

    Markouts are divided by the symbol's normal spread so that symbols can be averaged.
    """
    con.register("flagged", flagged[["account", "flag"]])
    df = con.execute(
        """
        SELECT f.flag, m.horizon_s, avg(m.markout_pips / s.spread_pips) AS mean_spreads,
               count(DISTINCT m.account) AS accounts
        FROM markouts m
        JOIN symbols s USING (symbol)
        JOIN flagged f USING (account)
        WHERE m.ts >= ? AND m.ts < ?
        GROUP BY f.flag, m.horizon_s
        ORDER BY f.flag, m.horizon_s
        """,
        [from_ts, to_ts],
    ).df()
    con.unregister("flagged")
    groups = [g for g in FLAG_TITLES if g in set(df["flag"])]
    titles = [
        f"{FLAG_TITLES[g]}<br>accounts: {df.loc[df['flag'] == g, 'accounts'].iloc[0]}" for g in groups
    ]
    fig = make_subplots(rows=1, cols=len(groups), subplot_titles=titles)
    for i, g in enumerate(groups, start=1):
        d = df[df["flag"] == g]
        colour = "#7f7f7f" if g in ("none", "scalping_watch") else "#d62728"
        fig.add_scatter(
            x=[f"{h}s" for h in d["horizon_s"]], y=d["mean_spreads"], mode="lines+markers",
            line=dict(color=colour, width=2.5), marker=dict(size=8), showlegend=False, row=1, col=i,
        )
        fig.add_hline(y=0, line_color="black", line_width=1, row=1, col=i)
    fig.update_xaxes(title_text="time after the fill")
    fig.update_yaxes(title_text="mean markout (normal spreads)", row=1, col=1)
    fig.update_layout(
        title="Mean markout after the opening fill, by flag (above zero = the client is ahead)",
        template="plotly_white", width=1300, height=430, margin=dict(t=110),
    )
    return fig
