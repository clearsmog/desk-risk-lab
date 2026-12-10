-- Reconciliation in [$from_ts, $to_ts): every A-book client deal against the LP fill
-- for the same order. Returns one row per break; no rows means everything matches.
-- Tables: deals, lp_fills.
WITH ours AS (
    SELECT * FROM deals
    WHERE route <> 'B-book' AND ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
),
theirs AS (
    SELECT * FROM lp_fills
    WHERE purpose = 'client' AND status = 'filled'
      AND ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
)
SELECT coalesce(d.order_id, f.order_id) AS order_id, d.deal_id,
       coalesce(d.symbol, f.symbol) AS symbol, d.route, f.lp,
       d.side * d.lots AS our_lots, f.side * f.filled AS lp_lots,
       CASE WHEN f.order_id IS NULL THEN 'deal has no LP fill'
            WHEN d.order_id IS NULL THEN 'LP fill has no deal'
            WHEN d.route <> f.lp THEN 'different LP'
            ELSE 'volume differs' END AS problem
FROM ours d
FULL JOIN theirs f ON f.order_id = d.order_id
WHERE f.order_id IS NULL OR d.order_id IS NULL OR d.route <> f.lp
   OR abs(d.side * d.lots - f.side * f.filled) > 1e-9
ORDER BY order_id;
