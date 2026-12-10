-- Alert: an LP had $warn or more feed faults in one symbol within an hour.
-- Tables: feed_faults (the result of 08_feed_quality.sql, stored at load time).
SELECT time_bucket(INTERVAL 1 HOUR, ts_from) + INTERVAL 1 HOUR AS ts,
       lp || ' ' || symbol AS entity, count(*) AS value,
       format('{} frozen, {} off-market, longest {} ms',
              count(*) FILTER (kind = 'stale'), count(*) FILTER (kind = 'off_market'), max(held_ms)) AS detail
FROM feed_faults
WHERE ts_from >= $from_ts::TIMESTAMP AND ts_from < $to_ts::TIMESTAMP
GROUP BY ALL
HAVING count(*) >= $warn
ORDER BY ts;
