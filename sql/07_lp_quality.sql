-- Execution quality per LP, for orders sent in [$from_ts, $to_ts).  (Drill D3)
-- Tables: lp_fills, symbols, ref_mid. Rows with symbol = 'ALL' sum over symbols.
-- slippage = side * (fill price - quoted price): positive is worse for us.
--   It is shown in units of the symbol's normal spread so symbols can be added up.
-- share_worse / share_better: how often the fill was worse or better than quoted.
--   An LP that slips both ways is passing on the market; one that only slips
--   against us is keeping the favourable moves.
-- eff_spread = 2 * |fill price - reference mid when the order was sent|, in normal spreads.
WITH f AS (
    SELECT l.*, s.spread_pips * s.pip AS spread,
           l.side * (l.price_fill - l.price_req) AS slip,
           abs(l.price_fill - r.mid) AS dist
    FROM lp_fills l
    JOIN symbols s ON s.symbol = l.symbol
    ASOF JOIN ref_mid r ON r.symbol = l.symbol AND l.ts >= r.ts
    WHERE l.ts >= $from_ts::TIMESTAMP AND l.ts < $to_ts::TIMESTAMP
)
SELECT lp, coalesce(symbol, 'ALL') AS symbol,
       count(*) AS orders,
       round(avg((status = 'rejected')::INT), 4) AS reject_rate,
       round(quantile_cont(latency_ms, 0.5)) AS latency_p50_ms,
       round(quantile_cont(latency_ms, 0.95)) AS latency_p95_ms,
       round(avg(slip / spread), 3) AS slippage_spreads,
       round(avg((slip > 0)::INT) FILTER (status = 'filled'), 3) AS share_worse,
       round(avg((slip < 0)::INT) FILTER (status = 'filled'), 3) AS share_better,
       round(avg(2 * dist / spread), 2) AS eff_spread_spreads
FROM f
GROUP BY GROUPING SETS ((lp), (lp, symbol))
ORDER BY lp, symbol = 'ALL' DESC, symbol;
