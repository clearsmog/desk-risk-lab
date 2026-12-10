-- Alert: an LP's 95th-percentile latency in an hour was $warn ms or more (at least $min_orders orders).
-- Tables: lp_fills.
SELECT time_bucket(INTERVAL 1 HOUR, ts) + INTERVAL 1 HOUR AS ts, lp AS entity,
       round(quantile_cont(latency_ms, 0.95)) AS value,
       format('median {} ms over {} orders', round(median(latency_ms))::INT, count(*)) AS detail
FROM lp_fills
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
GROUP BY ALL
HAVING count(*) >= $min_orders AND quantile_cont(latency_ms, 0.95) >= $warn
ORDER BY ts;
