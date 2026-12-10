"""Charts for the README and the dashboard. Each function returns a plotly figure."""

import plotly.graph_objects as go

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
