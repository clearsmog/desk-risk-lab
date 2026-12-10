"""The "true" market: one mid price per symbol on a 100 ms grid.

Nobody in the simulation sees this path directly. LPs quote around it (lp.py)
and everything downstream works from those quotes.
"""

import numpy as np

STEP_MS = 100
STEPS_PER_DAY = 24 * 3600 * 1000 // STEP_MS
STEPS_PER_HOUR = STEPS_PER_DAY // 24
NEWS_SIZE = {"high": 1.0, "medium": 0.4}


def n_steps(cfg):
    return cfg["sim"]["days"] * STEPS_PER_DAY


def start_ms(cfg):
    return np.datetime64(cfg["sim"]["start"], "ms").astype("int64")


def to_ts(cfg, step, offset_ms=0):
    """Grid step (plus an offset in ms) to a millisecond timestamp."""
    ms = start_ms(cfg) + np.asarray(step, dtype="int64") * STEP_MS + offset_ms
    return ms.astype("datetime64[ms]")


def activity(cfg):
    """Relative market activity for every step, from the hourly profile. Mean is 1."""
    hourly = np.array(cfg["market"]["activity"], dtype=float)
    hourly = hourly / hourly.mean()
    return np.tile(np.repeat(hourly, STEPS_PER_HOUR), cfg["sim"]["days"])


def news_steps(cfg):
    """Grid step of each scheduled release that falls inside the simulated days."""
    out = []
    for ev in cfg.get("news", []):
        if ev["day"] > cfg["sim"]["days"]:
            continue
        hh, mm = ev["time"].split(":")
        step = (ev["day"] - 1) * STEPS_PER_DAY + (int(hh) * 3600 + int(mm) * 60) * 1000 // STEP_MS
        out.append((step, ev))
    return out


def decay_after(n, steps, tau_s, lead_s=0):
    """Sum of exp(-t / tau) pulses starting at each step (flat at 1 during the lead)."""
    tau = tau_s * 1000 / STEP_MS
    lead = int(lead_s * 1000 / STEP_MS)
    length = int(8 * tau)
    pulse = np.exp(-np.arange(length) / tau)
    out = np.zeros(n)
    for s in steps:
        out[s - lead : s] += 1.0
        end = min(n, s + length)
        out[s:end] += pulse[: end - s]
    return out


def mid_path(cfg, sym, rng):
    """Return (mid, jump_steps) for one symbol.

    mid: random walk in event time with intraday seasonality, a volatility burst after each
    news release, a large jump at the release and small jumps at random times.
    jump_steps: steps where a sudden move happens (the slow LP tends to freeze there).
    """
    m, n = cfg["market"], n_steps(cfg)
    act = activity(cfg)
    news = [s for s, _ in news_steps(cfg)]
    spread = sym["spread_pips"] * sym["pip"]

    # The price moves only at "events" (more of them when the market is active), not at
    # every step. Each move is scaled so that the day's volatility still equals daily_vol.
    burst = 1.0 + m["news_burst"] * decay_after(n, news, m["news_burst_tau_s"])
    p_event = np.clip(m["event_rate"] * act * burst, 0, 1)
    var = sym["daily_vol"] ** 2 / STEPS_PER_DAY * (act * burst) ** 2 / (act**2).mean()
    event = rng.random(n) < p_event
    logret = np.where(event, rng.standard_normal(n) * np.sqrt(var / p_event), 0.0)

    n_micro = rng.poisson(m["micro_jumps_per_day"] * cfg["sim"]["days"])
    micro = rng.choice(n, size=n_micro, replace=False, p=act / act.sum())
    logret[micro] += rng.normal(0, m["micro_jump_spreads"] * spread, n_micro) / sym["price"]
    size = np.array([NEWS_SIZE[ev["importance"]] for _, ev in news_steps(cfg)])
    logret[news] += rng.normal(0, m["news_jump_spreads"] * spread * size) / sym["price"]

    mid = sym["price"] * np.exp(np.cumsum(logret))
    jump_steps = np.sort(np.concatenate([micro, np.array(news, dtype=int)]))
    return mid, jump_steps
