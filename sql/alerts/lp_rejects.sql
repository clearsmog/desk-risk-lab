-- Alert: an LP rejected $warn or more of its orders in an hour (at least $min_orders orders).
-- Tables: lp_fills.
SELECT time_bucket(INTERVAL 1 HOUR, ts) + INTERVAL 1 HOUR AS ts, lp AS entity,
       round(avg((status = 'rejected')::INT), 3) AS value,
       format('{} of {} orders rejected', count(*) FILTER (status = 'rejected'), count(*)) AS detail
FROM lp_fills
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
GROUP BY ALL
HAVING count(*) >= $min_orders AND avg((status = 'rejected')::INT) >= $warn
ORDER BY ts;
