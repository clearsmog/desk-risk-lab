-- The house's own hedge orders in [$from_ts, $to_ts) and the hedge position after each.
-- Tables: lp_fills.
SELECT ts, symbol, lp, CASE WHEN side > 0 THEN 'buy' ELSE 'sell' END AS side,
       requested AS lots, status, price_fill, latency_ms,
       round(sum(side * filled) OVER (PARTITION BY symbol ORDER BY ts), 2) AS hedge_position_lots
FROM lp_fills
WHERE purpose = 'hedge'
QUALIFY ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
ORDER BY ts;
