"""Charts for the README and the dashboard. Each function returns a plotly figure."""

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

# One palette for every chart. Identity colours are fixed per LP and per symbol;
# status colours (warning, breach) are used for nothing else.
INK, INK_2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"
WARNING, CRITICAL, NEUTRAL = "#fbb315", "#dc3c3d", "#8a8f98"
LP_COLOURS = {"LP1": BLUE, "LP2": ORANGE, "LP3": AQUA}
SYMBOL_COLOURS = {
    "EURUSD": BLUE, "GBPUSD": ORANGE, "US500": AQUA, "USDJPY": YELLOW, "USOIL": MAGENTA, "XAUUSD": GREEN,
}

pio.templates["desk"] = go.layout.Template(
    layout=dict(
        font=dict(family="'Source Sans Pro', 'Source Sans', 'Helvetica Neue', Arial, sans-serif", size=13, color=INK),
        title=dict(font=dict(size=15), x=0, xanchor="left", y=1, yanchor="top", yref="container", pad=dict(l=4, t=6)),
        paper_bgcolor="white", plot_bgcolor="white",
        xaxis=dict(gridcolor=GRID, linecolor=AXIS, zerolinecolor=AXIS, tickfont=dict(color=INK_2), title=dict(font=dict(color=INK_2))),
        yaxis=dict(gridcolor=GRID, linecolor=AXIS, zerolinecolor=AXIS, tickfont=dict(color=INK_2), title=dict(font=dict(color=INK_2))),
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, font=dict(color=INK_2)),
        margin=dict(l=10, r=10, t=70, b=10), barcornerradius=3,
        hoverlabel=dict(bgcolor="white", font=dict(color=INK)),
    )
)
pio.templates.default = "desk"


def usd(x):
    """1234567 -> '$1.23m'."""
    sign = "-" if x < 0 else ""
    x = abs(x)
    if x >= 1e6:
        return f"{sign}${x / 1e6:.2f}m"
    if x >= 1e3:
        return f"{sign}${x / 1e3:.1f}k"
    return f"{sign}${x:.0f}"


def exposure_bars(exposure, warn=0.8):
    """Share of each symbol's limit in use, from check 01."""
    df = exposure.sort_values("utilisation")
    state = ["over limit" if u >= 1 else "warning" if u >= warn else "" for u in df["utilisation"]]
    colour = [CRITICAL if u >= 1 else WARNING if u >= warn else BLUE for u in df["utilisation"]]
    side = ["long" if v > 0 else "short" if v < 0 else "flat" for v in df["house_net_usd"]]
    text = [
        f"{u:.0%}  {s} {usd(abs(v))}" + (f"  ({st})" if st else "")
        for u, s, v, st in zip(df["utilisation"], side, df["house_net_usd"], state)
    ]
    fig = go.Figure(go.Bar(
        x=df["utilisation"] * 100, y=df["symbol"], orientation="h", marker_color=colour,
        text=text, textposition="outside", textfont=dict(color=INK), cliponaxis=False,
        hovertemplate="%{y}: %{x:.1f}% of limit<extra></extra>",
    ))
    fig.add_vline(x=warn * 100, line_color=AXIS, line_dash="dot")
    fig.add_vline(x=100, line_color=INK_2, line_width=1)
    fig.update_xaxes(range=[0, max(150, df["utilisation"].max() * 145)], ticksuffix="%", title_text="share of limit in use")
    fig.update_layout(title="House position against the limit, by symbol", height=300, margin=dict(t=40))
    return fig


def exposure_history(history, warn=0.8):
    """House position as a signed share of the limit through time, one panel per symbol, from check 01c."""
    symbols = sorted(history["symbol"].unique())
    cols = 3
    rows = -(-len(symbols) // cols)
    fig = make_subplots(rows=rows, cols=cols, subplot_titles=symbols, shared_yaxes=True, shared_xaxes=True,
                        vertical_spacing=0.14, horizontal_spacing=0.03)
    for i, symbol in enumerate(symbols):
        d = history[history["symbol"] == symbol]
        row, col = i // cols + 1, i % cols + 1
        fig.add_scatter(
            x=d["ts"], y=d["signed_utilisation"] * 100, mode="lines", showlegend=False,
            line=dict(color=BLUE, width=1.5), row=row, col=col,
            hovertemplate="%{x|%a %H:%M}  %{y:.0f}% of limit<extra>" + symbol + "</extra>",
        )
        for level in (100, -100):
            fig.add_hline(y=level, line_color=INK_2, line_width=1, row=row, col=col)
        for level in (warn * 100, -warn * 100):
            fig.add_hline(y=level, line_color=AXIS, line_dash="dot", row=row, col=col)
    fig.update_xaxes(tickformat="%a")
    fig.update_yaxes(ticksuffix="%", range=[-115, 115], tickvals=[-100, 0, 100])
    fig.update_annotations(font=dict(size=13, color=INK))
    fig.update_layout(
        title="House position as a share of the limit, up to the replay time (above zero = house is long)",
        height=400, margin=dict(t=75),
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
    titles = []
    for g in groups:
        n = df.loc[df["flag"] == g, "accounts"].iloc[0]
        titles.append(f"{FLAG_TITLES[g]}<br>accounts: {n}" + (" (noisy)" if n < 3 else ""))
    fig = make_subplots(rows=1, cols=len(groups), subplot_titles=titles, shared_yaxes=True, horizontal_spacing=0.03)
    for i, g in enumerate(groups, start=1):
        d = df[df["flag"] == g]
        colour = NEUTRAL if g in ("none", "scalping_watch") else CRITICAL
        fig.add_scatter(
            x=[f"{h}s" for h in d["horizon_s"]], y=d["mean_spreads"], mode="lines+markers",
            line=dict(color=colour, width=2.5), marker=dict(size=8), showlegend=False, row=1, col=i,
            hovertemplate="%{x}: %{y:.2f} spreads<extra></extra>",
        )
        first = d.iloc[0]
        fig.add_annotation(
            x=f"{first['horizon_s']}s", y=first["mean_spreads"], text=f"1s: {first['mean_spreads']:+.1f}",
            showarrow=False, xanchor="left", xshift=6,
            yanchor="bottom" if first["mean_spreads"] >= 0 else "top", yshift=6 if first["mean_spreads"] >= 0 else -6,
            font=dict(color=colour, size=13), row=1, col=i,
        )
        fig.add_hline(y=0, line_color=INK, line_width=1, row=1, col=i)
    fig.update_xaxes(title_text="time after the fill")
    fig.update_yaxes(range=[df["mean_spreads"].min() - 0.8, df["mean_spreads"].max() + 0.5])
    fig.update_yaxes(title_text="mean markout (normal spreads)", row=1, col=1)
    fig.update_layout(
        title="Mean markout after the opening fill, by flag (above zero = the client is ahead)",
        width=1300, height=430, margin=dict(t=110),
    )
    return fig


def account_markout(markout):
    """One account's mean markout by horizon with a band of two standard errors, from check 04."""
    d = markout.sort_values("horizon_s")
    se = d["sd_pips"] / d["n"] ** 0.5
    fig = go.Figure(go.Scatter(
        x=[f"{h}s" for h in d["horizon_s"]], y=d["mean_pips"], mode="lines+markers",
        line=dict(color=BLUE, width=2.5), marker=dict(size=8),
        error_y=dict(type="data", array=2 * se, color=AXIS, thickness=1.5, width=4),
        hovertemplate="%{x}: %{y:.2f} pips<extra></extra>",
    ))
    fig.add_hline(y=0, line_color=INK, line_width=1)
    fig.update_xaxes(title_text="time after the fill")
    fig.update_yaxes(title_text="mean markout (pips), with 2 standard errors")
    fig.update_layout(title="Markout after the opening fill", height=320)
    return fig


HOLD_BINS = [0, 5, 10, 60, 300, 1800, 7200, float("inf")]
HOLD_LABELS = ["under 5s", "5-10s", "10-60s", "1-5 min", "5-30 min", "30 min-2 h", "over 2 h"]


def hold_times(trades):
    """How long one account holds its trades, from check 03b."""
    counts = pd.cut(trades["hold_s"].dropna(), HOLD_BINS, labels=HOLD_LABELS, right=False).value_counts().reindex(HOLD_LABELS)
    fig = go.Figure(go.Bar(
        x=HOLD_LABELS, y=counts.values, marker_color=BLUE, text=counts.values, textposition="outside",
        textfont=dict(color=INK), cliponaxis=False, hovertemplate="%{x}: %{y} trades<extra></extra>",
    ))
    fig.update_yaxes(title_text="closed trades")
    fig.update_layout(title="Holding time", height=320)
    return fig


def lp_rejects(quality):
    """Reject rate by LP and symbol, from check 07."""
    d = quality[quality["symbol"] != "ALL"]
    fig = go.Figure()
    for lp, g in d.groupby("lp"):
        fig.add_bar(
            x=g["symbol"], y=g["reject_rate"] * 100, name=lp, marker_color=LP_COLOURS[lp],
            marker_line=dict(color="white", width=2),
            hovertemplate="%{x}: %{y:.1f}% of %{customdata} orders<extra>" + lp + "</extra>", customdata=g["orders"],
        )
    fig.update_yaxes(ticksuffix="%", title_text="orders rejected")
    fig.update_layout(title="Reject rate by LP and symbol", height=320, barmode="group")
    return fig


def lp_slippage(quality):
    """Share of fills worse and better than the quoted price, per LP, from check 07."""
    d = quality[quality["symbol"] == "ALL"].sort_values("lp", ascending=False)
    fig = go.Figure()
    fig.add_bar(
        y=d["lp"], x=-d["share_worse"] * 100, orientation="h", name="worse than quoted", marker_color=ORANGE,
        text=[f"{v:.1%}" for v in d["share_worse"]], textposition="outside", textfont=dict(color=INK),
        hovertemplate="%{y}: %{text} of fills worse<extra></extra>",
    )
    fig.add_bar(
        y=d["lp"], x=d["share_better"] * 100, orientation="h", name="better than quoted", marker_color=BLUE,
        text=[f"{v:.1%}" for v in d["share_better"]], textposition="outside", textfont=dict(color=INK),
        hovertemplate="%{y}: %{text} of fills better<extra></extra>",
    )
    reach = max(d["share_worse"].max(), d["share_better"].max()) * 100 * 1.5 + 0.5
    fig.add_vline(x=0, line_color=INK, line_width=1)
    fig.update_xaxes(range=[-reach, reach], showticklabels=False, title_text="share of fills")
    fig.update_layout(title="Slippage direction by LP", height=320, barmode="relative")
    return fig


def faults_by_hour(episodes):
    """Feed faults found by check 08, by hour of day."""
    d = episodes.assign(hour=episodes["ts_from"].dt.hour).groupby(["hour", "kind"]).size().unstack(fill_value=0)
    d = d.reindex(range(24), fill_value=0)
    colours = {"frozen quote": AQUA, "stale": AQUA, "off-market quote": YELLOW, "off_market": YELLOW}
    fig = go.Figure()
    for name, colour in colours.items():
        if name in d:
            fig.add_bar(
                x=d.index, y=d[name], name=name, marker_color=colour, marker_line=dict(color="white", width=1),
                hovertemplate="%{x}:00 UTC: %{y}<extra>" + name + "</extra>",
            )
    fig.update_xaxes(title_text="hour of day (UTC)", dtick=2)
    fig.update_yaxes(title_text="episodes")
    fig.update_layout(title="LP feed faults by hour of day", height=320, barmode="stack")
    return fig


CROSSED_NOTE = (
    "When a stale LP leaves the book crossed (best bid at or above best ask), "
    "the client feed quotes the midpoint plus markup."
)


def quote_window(con, symbol, lp, ts_from, ts_to, pad_s=2.0, price="ask"):
    """LP quotes and the client quote (ask or bid) around one episode, with the episode shaded."""
    window = "ts BETWEEN ?::TIMESTAMP - to_milliseconds(?) AND ?::TIMESTAMP + to_milliseconds(?)"
    args = [symbol, ts_from, pad_s * 1000, ts_to, pad_s * 1000]
    quotes = con.execute(
        f"SELECT ts, lp, {price} AS px FROM lp_quotes WHERE symbol = ? AND {window} ORDER BY ts", args
    ).df()
    ticks = con.execute(
        f"SELECT ts, {price} AS px FROM ticks WHERE symbol = ? AND {window} ORDER BY ts", args
    ).df()
    fig = go.Figure()
    for name, q in quotes.groupby("lp"):
        fig.add_scatter(
            x=q["ts"], y=q["px"], name=f"{name} {price}", mode="lines+markers",
            line=dict(shape="hv", color=LP_COLOURS[name], width=2), marker=dict(size=4),
        )
    fig.add_scatter(
        x=ticks["ts"], y=ticks["px"], name=f"client feed {price} (with markup)", mode="lines",
        line=dict(shape="hv", color=INK, width=2.5, dash="dot"),
    )
    fig.add_vrect(x0=ts_from, x1=ts_to, fillcolor=LP_COLOURS.get(lp, NEUTRAL), opacity=0.1, line_width=0)
    digits = con.execute("SELECT digits FROM symbols WHERE symbol = ?", [symbol]).fetchall()[0][0]
    fig.update_layout(
        title=dict(
            text=f"{symbol}: {lp} away from the other LPs (shaded)",
            subtitle=dict(text=CROSSED_NOTE, font=dict(color=INK_2, size=12)),
        ),
        width=900, height=420, margin=dict(t=90),
        xaxis_title="time (UTC)", yaxis_title=f"{price} price", yaxis_tickformat=f".{digits}f",
    )
    return fig


def deal_window(con, f, pad_s=3.0):
    """The quotes around one deal (facts from investigate.facts), with the fill marked."""
    price = "ask" if f["side"] > 0 else "bid"
    fig = quote_window(con, f["symbol"], "", f["ts_req"], f["ts_fill"], pad_s, price)
    fig.add_scatter(
        x=[f["ts_fill"]], y=[f["price"]], name="the fill", mode="markers",
        marker=dict(symbol="x", size=14, color=CRITICAL, line=dict(width=2, color=CRITICAL)),
    )
    side = "buy" if f["side"] > 0 else "sell"
    fig.update_layout(title_text=f"Deal {f['deal_id']}: {side} {f['lots']:g} lots {f['symbol']} and the {price} quotes around it")
    return fig


def stale_episode(con, symbol="EURUSD", pad_s=2.0):
    """The labelled freeze during which the other LPs moved furthest."""
    ts_from, ts_to, lp, _ = con.execute(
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
    ).fetchall()[0]
    fig = quote_window(con, symbol, lp, ts_from, ts_to, pad_s)
    fig.update_layout(title_text=f"{symbol}: {lp} stops updating while the market moves (shaded)")
    return fig


def routing_policies(policies):
    """House P&L on the test days under each routing policy, from check 13."""
    d = policies.iloc[::-1]
    fig = go.Figure(go.Bar(
        y=d["policy"], x=d["house_pnl_usd"], orientation="h", marker_color=BLUE,
        text=[usd(v) for v in d["house_pnl_usd"]], textposition="outside", textfont=dict(color=INK), cliponaxis=False,
        hovertemplate="%{y}: %{x:,.0f} USD<extra></extra>",
    ))
    fig.add_vline(x=0, line_color=INK, line_width=1)
    reach = d["house_pnl_usd"].abs().max() * 1.35
    fig.update_xaxes(range=[-reach, reach], title_text="house P&L, USD")
    fig.update_layout(title="House P&L on the test days under each routing policy", height=260, margin=dict(t=40))
    return fig


def spread_by_hour(spreads):
    """Share of ticks quoted wider than twice the symbol's median spread, by hour, from check 08b."""
    wide = spreads.pivot(index="symbol", columns="hour_utc", values="share_wide") * 100
    peak = spreads.pivot(index="symbol", columns="hour_utc", values="max_spread_pips")
    fig = go.Figure(go.Heatmap(
        z=wide.values, x=wide.columns, y=wide.index, customdata=peak.values,
        colorscale=[[0, "#eef4fb"], [0.15, "#84b9f3"], [1, "#0e3d7e"]], zmin=0, xgap=2, ygap=2,
        colorbar=dict(title="% of ticks", thickness=10, len=0.9),
        hovertemplate="%{y} %{x}:00 UTC: %{z:.2f}% of ticks wide, widest %{customdata} pips<extra></extra>",
    ))
    fig.update_xaxes(title_text="hour of day (UTC)", dtick=1, showgrid=False)
    fig.update_yaxes(showgrid=False, autorange="reversed")
    fig.update_layout(title="Share of ticks wider than twice the symbol's median spread", height=320, margin=dict(t=40))
    return fig
