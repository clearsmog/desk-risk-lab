-- Last look: does an LP reject evenly, or only when the price has moved its way?
-- Orders sent in [$from_ts, $to_ts). Tables: lp_fills, symbols, ref_mid.
-- For each order, the move of the reference mid between sending it and the LP's
-- answer, seen from the LP's side:
--   against the LP   the price moved in our favour, so filling at the quote costs the LP
--   for the LP       the price moved against us
--   flat             less than a tenth of a normal spread either way
-- A check for price and validity rejects when the market has left the quote, in either
-- direction. An LP that rejects only in the first row and fills everything in the
-- second is using the look as a free option (FX Global Code, Principle 17).
WITH f AS (
    SELECT l.lp, l.status,
           l.side * (r1.mid - r0.mid) / (s.spread_pips * s.pip) AS move_spreads
    FROM lp_fills l
    JOIN symbols s ON s.symbol = l.symbol
    ASOF JOIN ref_mid r0 ON r0.symbol = l.symbol AND l.ts >= r0.ts
    ASOF JOIN ref_mid r1 ON r1.symbol = l.symbol AND l.ts + to_milliseconds(l.latency_ms) >= r1.ts
    WHERE l.ts >= $from_ts::TIMESTAMP AND l.ts < $to_ts::TIMESTAMP
)
SELECT lp,
       CASE WHEN move_spreads > 0.1 THEN 'against the LP'
            WHEN move_spreads < -0.1 THEN 'for the LP'
            ELSE 'flat' END AS move,
       count(*) AS orders,
       count(*) FILTER (status = 'rejected') AS rejected,
       round(avg((status = 'rejected')::INT), 4) AS reject_rate
FROM f
GROUP BY ALL
ORDER BY lp, move;
