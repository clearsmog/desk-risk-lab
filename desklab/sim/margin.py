"""Margin with leverage that falls as the position grows (the tiers in [margin_tiers])."""


def margin_lots(tiers, open_lots, floor_rate):
    """Open lots weighted by the margin rate of the tier each lot falls in.

    tiers: [[up to this many lots, leverage], ...] for the symbol's asset class.
    floor_rate: the stricter of the symbol's margin rate and 1 / the account's leverage.
    Margin in USD = this number x the USD notional of one lot.
    """
    total, done = 0.0, 0.0
    for up_to, leverage in tiers:
        part = min(open_lots, up_to) - done
        if part <= 0:
            break
        total += part * max(1.0 / leverage, floor_rate)
        done = up_to
    return total
