-- Alert: a symbol's house position reaches $warn or $breach of its limit.
-- Tables: deals, lp_fills, symbols, ref_mid. Same position as 01c_exposure_history.sql.
-- One row at the 5-minute mark where the position first passes a level.
WITH moves AS (
    SELECT symbol, ts, -side * lots AS house_lots FROM deals WHERE route = 'B-book'
    UNION ALL
    SELECT symbol, ts, side * filled FROM lp_fills WHERE purpose = 'hedge' AND status = 'filled'
),
traded AS (
    SELECT symbol, time_bucket(INTERVAL 5 MINUTE, ts) AS bucket, sum(house_lots) AS house_lots
    FROM moves GROUP BY symbol, bucket
),
price AS (
    SELECT symbol, time_bucket(INTERVAL 5 MINUTE, ts) AS bucket, arg_max(mid, ts) AS mid
    FROM ref_mid GROUP BY symbol, bucket
),
position AS (
    SELECT p.symbol, p.bucket + INTERVAL 5 MINUTE AS ts,
           sum(coalesce(t.house_lots, 0)) OVER (PARTITION BY p.symbol ORDER BY p.bucket)
               * usd_per_lot(s.contract_size, s.profit_ccy, p.mid) AS house_net_usd,
           s.limit_usd
    FROM price p
    JOIN symbols s USING (symbol)
    LEFT JOIN traded t USING (symbol, bucket)
),
used AS (
    SELECT *, abs(house_net_usd) / limit_usd AS value,
           lag(abs(house_net_usd) / limit_usd, 1, 0) OVER (PARTITION BY symbol ORDER BY ts) AS before
    FROM position
)
SELECT ts, symbol AS entity, round(value, 3) AS value,
       format('house {} {:,} USD against a limit of {:,}',
              CASE WHEN house_net_usd > 0 THEN 'long' ELSE 'short' END,
              abs(house_net_usd)::BIGINT, limit_usd::BIGINT) AS detail
FROM used
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
  AND ((value >= $warn AND before < $warn) OR (value >= $breach AND before < $breach))
ORDER BY ts;
