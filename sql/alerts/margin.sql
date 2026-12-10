-- Alert: an account went under the margin-call level (warning) or was stopped out (breach).
-- Tables: margin_events, written by the server's once-a-second margin check.
-- value = 1 - margin level, so 0 is a margin call at 100% and 0.5 a stop-out at 50%.
SELECT ts, login::VARCHAR AS entity,
       round(CASE WHEN event = 'stop-out' THEN greatest(1 - margin_level, $breach)
                  ELSE least(greatest(1 - margin_level, $warn), $breach - 0.001) END, 3) AS value,
       format('{}: margin level {}%, equity {:,} USD against margin {:,}{}', event,
              round(margin_level * 100)::INT, equity::BIGINT, margin::BIGINT,
              CASE WHEN positions_closed > 0 THEN format(', {} position(s) closed', positions_closed) ELSE '' END) AS detail
FROM margin_events
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
ORDER BY ts;
