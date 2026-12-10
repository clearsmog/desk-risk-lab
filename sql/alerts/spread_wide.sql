-- Alert: the client spread stayed above $mult times the symbol's median for
-- $warn seconds or more, away from scheduled news (30 s before to 3 min after).
-- Tables: ticks, symbols, news_events.
WITH s AS (
    SELECT t.symbol, t.ts, (t.ask - t.bid) / sy.pip AS spread_pips,
           lead(t.ts) OVER (PARTITION BY t.symbol ORDER BY t.ts) AS next_ts
    FROM ticks t JOIN symbols sy ON sy.symbol = t.symbol
),
marked AS (
    SELECT *, spread_pips > $mult * median(spread_pips) OVER (PARTITION BY symbol) AS wide FROM s
),
numbered AS (
    SELECT *, sum((wide AND NOT coalesce(was_wide, FALSE))::INT) OVER (PARTITION BY symbol ORDER BY ts) AS episode
    FROM (SELECT *, lag(wide) OVER (PARTITION BY symbol ORDER BY ts) AS was_wide FROM marked)
),
episodes AS (
    SELECT symbol, min(ts) AS ts_from, max(next_ts) AS ts_to, max(spread_pips) AS widest_pips
    FROM numbered WHERE wide GROUP BY symbol, episode
)
SELECT e.ts_from AS ts, e.symbol AS entity,
       round((epoch_ms(e.ts_to) - epoch_ms(e.ts_from)) / 1000.0, 1) AS value,
       format('spread up to {} pips', round(e.widest_pips, 2)) AS detail
FROM episodes e
WHERE e.ts_from >= $from_ts::TIMESTAMP AND e.ts_from < $to_ts::TIMESTAMP
  AND epoch_ms(e.ts_to) - epoch_ms(e.ts_from) >= 1000 * $warn
  AND NOT EXISTS (
      SELECT 1 FROM news_events n
      WHERE e.ts_from BETWEEN n.ts - INTERVAL 30 SECOND AND n.ts + INTERVAL 3 MINUTE
  )
ORDER BY ts;
