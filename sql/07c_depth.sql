-- Liquidity depth: the size each LP shows at its best price, against the orders we send it.
-- Quotes and orders in [$from_ts, $to_ts). Tables: lp_quotes, lp_fills.
--   size_median / size_p10  lots at the LP's best price (mean of bid and ask size), per quote
--   over_size               orders larger than the size the LP was showing when they were sent
-- The model has one price level per LP, and the simulated LPs fill the whole order
-- whatever its size, so this shows where a real LP would have filled in parts or
-- further from the quote; it does not cost that out.
WITH q AS (
    SELECT lp, symbol,
           round(median((bid_size + ask_size) / 2), 1) AS size_median,
           round(quantile_cont((bid_size + ask_size) / 2, 0.1), 1) AS size_p10
    FROM lp_quotes
    WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
    GROUP BY lp, symbol
),
o AS (
    SELECT l.lp, l.symbol, l.requested,
           CASE WHEN l.side > 0 THEN k.ask_size ELSE k.bid_size END AS shown
    FROM lp_fills l
    ASOF JOIN lp_quotes k ON k.lp = l.lp AND k.symbol = l.symbol AND l.ts >= k.ts
    WHERE l.ts >= $from_ts::TIMESTAMP AND l.ts < $to_ts::TIMESTAMP
),
s AS (
    SELECT lp, symbol, count(*) AS orders,
           count(*) FILTER (requested > shown) AS over_size,
           round(max(requested), 2) AS largest_order
    FROM o GROUP BY lp, symbol
)
SELECT q.lp, q.symbol, q.size_median, q.size_p10,
       coalesce(s.orders, 0) AS orders, coalesce(s.over_size, 0) AS over_size,
       round(coalesce(s.over_size, 0) / nullif(s.orders, 0), 3) AS share_over_size,
       s.largest_order
FROM q
LEFT JOIN s USING (lp, symbol)
ORDER BY q.symbol, q.lp;
