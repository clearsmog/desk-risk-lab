"""Look into one deal: what was asked, what the market was, how it was filled, and what to tell the client."""

from . import db

AWAY = 1.5        # an LP this many normal spreads from the reference mid is off the market
FAVOUR = 0.5      # a fill this many spreads on the client's side of the mid was on a late price
AGAINST = -2.5    # a fill this many spreads on the wrong side of the mid was a bad price


def clock(ts, date=False):
    """A timestamp to the millisecond."""
    return ts.strftime("%Y-%m-%d %H:%M:%S.%f" if date else "%H:%M:%S.%f")[:-3]


def facts(con, deal):
    """Check 15 as a dict, plus which LPs were away from the reference mid at the fill."""
    rows = db.run(con, "15", deal=deal)
    if rows.empty:
        raise ValueError(f"no deal {deal}")
    f = rows.iloc[0].to_dict()
    f["slippage_pips"] += 0.0          # -0.0 becomes 0.0
    spread = f["pip"] * f["spread_pips"]
    f["lps_away"] = {
        lp.upper(): round((f[lp] - f["ref_mid"]) / spread, 1)
        for lp in ("lp1", "lp2", "lp3") if abs(f[lp] - f["ref_mid"]) / spread > AWAY
    }
    return f


def verdict(f):
    """(label, one sentence): was the fill on the market?"""
    if f["edge_spreads"] > FAVOUR:
        late = ", ".join(f"{lp} was {abs(gap)} spreads away" for lp, gap in f["lps_away"].items())
        return "off-market, in the client's favour", (
            f"The fill was {f['edge_spreads']} normal spreads better than the reference mid: the client dealt on a price "
            f"that was behind the market" + (f" ({late})." if late else ".")
        )
    if f["edge_spreads"] < AGAINST:
        return "off-market, against the client", (
            f"The fill was {-f['edge_spreads']} normal spreads worse than the reference mid. That is outside a normal "
            f"spread and markup and needs a correction or an explanation."
        )
    return "on-market", (
        f"The fill was {-f['edge_spreads']} normal spreads from the reference mid, which is the usual spread and markup."
    )


def reply(f, label):
    """A short answer to the client, in plain words."""
    p = lambda x: f"{x:.{int(f['digits'])}f}"
    side = "buy" if f["side"] > 0 else "sell"
    what = {"client": "market order", "sl": "stop loss", "tp": "take profit"}.get(f["reason"], f["reason"])
    if f["reason"] == "so":
        return (
            f"Your position of {f['lots']:g} lots of {f['symbol']} was closed by the system at {clock(f['ts_req'])} UTC "
            f"at {p(f['price'])}, because your account's margin level had fallen below the stop-out level. At that moment "
            f"our quote was {p(f['feed_bid'])} / {p(f['feed_ask'])}. When the level is reached, positions are closed at the "
            f"price then available, the largest loss first. The close is consistent with the market at the time and stands."
        )
    opening = (
        f"Your {what} to {side} {f['lots']:g} lots of {f['symbol']} was "
        f"{'received' if f['reason'] == 'client' else 'triggered'} at {clock(f['ts_req'])} UTC "
        f"and filled {int(f['fill_ms'])} ms later at {p(f['price'])}."
    )
    quote = f"At that moment our quote was {p(f['feed_bid'])} / {p(f['feed_ask'])}"
    if f["slippage_pips"] == 0:
        middle = f"{quote}, so you were filled at the price you asked for."
    elif f["reason"] != "client":
        middle = (
            f"{quote}. A {what} becomes a market order when its level ({p(f['price_req'])}) is reached, and is filled at "
            f"the next available price, which was {abs(f['slippage_pips'])} pips "
            + ("worse" if f["slippage_pips"] > 0 else "better") + " than the level."
        )
    else:
        middle = (
            f"{quote}. Your order was executed in the market, and the price moved {abs(f['slippage_pips'])} pips "
            + ("against you" if f["slippage_pips"] > 0 else "in your favour")
            + " between your request and the fill."
        )
    closing = {
        "on-market": "The fill is consistent with the market at the time, so the trade stands.",
        "off-market, against the client": "The fill was not consistent with the market at the time. We are correcting the price and will confirm the adjustment.",
        "off-market, in the client's favour": "The trade stands.",
    }[label]
    return " ".join([opening, middle, closing])


def render(f):
    """The whole investigation as text."""
    p = lambda x: f"{x:.{int(f['digits'])}f}"
    label, why = verdict(f)
    route = "B-book (filled in house at the client feed price)" if f["route"] == "B-book" else (
        f"A-book, {f['route']} filled at {p(f['lp_price'])} after {int(f['lp_latency_ms'])} ms; "
        f"the client price is the LP price with {f['markup_pips'] / 2:g} pips of markup"
        + (f"; rejected first by {f['rejected_by']}" if f["rejected_by"] else "")
    )
    lines = [
        f"Deal {f['deal_id']}  (order {f['order_id']}, account {f['account']}, group {f['grp']})",
        f"  {'buy' if f['side'] > 0 else 'sell'} {f['lots']:g} lots {f['symbol']}, entry {f['entry']}, reason {f['reason']}",
        f"  requested  {clock(f['ts_req'], date=True)}  at {p(f['price_req'])}",
        f"  filled     {clock(f['ts_fill'], date=True)}  at {p(f['price'])}  ({int(f['fill_ms'])} ms, slippage {f['slippage_pips']:+g} pips)",
        f"  route      {route}",
        "Market at the time",
        f"  client feed at the request   {p(f['feed_bid'])} / {p(f['feed_ask'])}",
        f"  reference mid at the fill    {p(f['ref_mid'])}   (LP1 {p(f['lp1'])}, LP2 {p(f['lp2'])}, LP3 {p(f['lp3'])})",
        f"  fill against the mid         {f['edge_spreads']:+g} normal spreads (above zero = in the client's favour)",
        f"Finding: {label}",
        f"  {why}",
        "Reply to the client",
        f"  {reply(f, label)}",
    ]
    if label == "off-market, in the client's favour":
        lines += ["Desk action", "  Check the account for latency arbitrage (check 05) and the LP's feed (check 08)."]
    return "\n".join(lines)
