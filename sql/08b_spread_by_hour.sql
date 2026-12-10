-- Client feed spread by symbol and hour of day (UTC) in [$from_ts, $to_ts).
-- Tables: ticks, symbols.
-- share_wide: the share of ticks quoted at more than twice the symbol's median spread.
-- Medians and shares are over ticks, so busy minutes count more than quiet ones.
WITH spreads AS (
    SELECT t.symbol, t.ts, (t.ask - t.bid) / s.pip AS spread_pips
    FROM ticks t
    JOIN symbols s ON s.symbol = t.symbol
    WHERE t.ts >= $from_ts::TIMESTAMP AND t.ts < $to_ts::TIMESTAMP
),
normal AS (
    SELECT symbol, median(spread_pips) AS normal_pips FROM spreads GROUP BY symbol
)
SELECT sp.symbol, hour(sp.ts) AS hour_utc,
       round(median(sp.spread_pips), 2) AS median_spread_pips,
       round(max(sp.spread_pips), 2) AS max_spread_pips,
       round(avg((sp.spread_pips > 2 * n.normal_pips)::INT), 4) AS share_wide,
       count(*) AS ticks
FROM spreads sp
JOIN normal n USING (symbol)
GROUP BY sp.symbol, hour(sp.ts)
ORDER BY sp.symbol, hour_utc;
