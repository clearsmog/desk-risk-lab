-- House net position per symbol at the end of every 5 minutes in [$from_ts, $to_ts),
-- as a signed share of its limit.
-- Tables: deals, lp_fills, symbols, ref_mid.
-- Same definition as 01_exposure.sql: minus the clients' net B-book position plus hedges.
-- Each 5-minute bucket is valued at the last reference mid inside it.
WITH moves AS (
    SELECT symbol, ts, -side * lots AS house_lots FROM deals WHERE route = 'B-book'
    UNION ALL
    SELECT symbol, ts, side * filled FROM lp_fills WHERE purpose = 'hedge' AND status = 'filled'
),
traded AS (
    SELECT symbol, time_bucket(INTERVAL 5 MINUTE, ts) AS bucket, sum(house_lots) AS house_lots
    FROM moves
    WHERE ts < $to_ts::TIMESTAMP
    GROUP BY symbol, bucket
),
price AS (
    SELECT symbol, time_bucket(INTERVAL 5 MINUTE, ts) AS bucket, arg_max(mid, ts) AS mid
    FROM ref_mid
    WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
    GROUP BY symbol, bucket
),
position AS (
    SELECT p.symbol, p.bucket, p.mid,
           sum(coalesce(t.house_lots, 0)) OVER (PARTITION BY p.symbol ORDER BY p.bucket) AS house_net_lots
    FROM price p
    LEFT JOIN traded t USING (symbol, bucket)
)
SELECT p.bucket + INTERVAL 5 MINUTE AS ts, p.symbol, round(p.house_net_lots, 2) AS house_net_lots,
       round(p.house_net_lots * usd_per_lot(s.contract_size, s.profit_ccy, p.mid)) AS house_net_usd,
       round(p.house_net_lots * usd_per_lot(s.contract_size, s.profit_ccy, p.mid) / s.limit_usd, 4)
           AS signed_utilisation
FROM position p
JOIN symbols s USING (symbol)
ORDER BY p.symbol, p.bucket;
