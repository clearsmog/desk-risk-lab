-- Did the account open at prices that were already behind the market?
-- Trades opened in [$from_ts, $to_ts). Tables: trades, symbols, ref_mid.
-- edge = side * (reference mid at the fill - fill price), in pips.
-- A normal fill is on the wrong side of the mid by half the spread plus half the
-- markup, so its edge is negative. An edge above half a normal spread means the
-- client bought below (or sold above) the market: the price it dealt on was stale.
WITH e AS (
    SELECT t.account, t.symbol, t.ts,
           t.side * (r.mid - t.price) / s.pip AS edge_pips,
           s.spread_pips
    FROM trades t
    JOIN symbols s ON s.symbol = t.symbol
    ASOF JOIN ref_mid r ON r.symbol = t.symbol AND t.ts >= r.ts
    WHERE t.ts >= $from_ts::TIMESTAMP AND t.ts < $to_ts::TIMESTAMP
)
SELECT account,
       count(*) AS n,
       count(*) FILTER (edge_pips > 0.5 * spread_pips) AS n_stale,
       round(avg((edge_pips > 0.5 * spread_pips)::INT), 3) AS share_stale,
       round(avg(edge_pips / spread_pips), 2) AS mean_edge_spreads
FROM e
GROUP BY account
ORDER BY share_stale DESC, n DESC;
