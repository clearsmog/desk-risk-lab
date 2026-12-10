-- How much of each account's volume was opened around scheduled news?
-- Trades opened in [$from_ts, $to_ts). Tables: trades, news_events.
-- A trade is "in the window" if it was opened from 30 seconds before a release
-- to 10 seconds after it.
WITH t AS (
    SELECT tr.account, tr.lots,
           epoch_ms(tr.close_ts) / 1000.0 - epoch_ms(tr.ts) / 1000.0 AS hold_s,
           EXISTS (SELECT 1 FROM news_events n
                   WHERE tr.ts BETWEEN n.ts - INTERVAL 30 SECOND AND n.ts + INTERVAL 10 SECOND) AS in_window
    FROM trades tr
    WHERE tr.ts >= $from_ts::TIMESTAMP AND tr.ts < $to_ts::TIMESTAMP
)
SELECT account,
       count(*) AS n,
       count(*) FILTER (in_window) AS n_news,
       round(coalesce(sum(lots) FILTER (in_window), 0) / sum(lots), 3) AS share_news_lots,
       round(median(hold_s) FILTER (in_window), 1) AS median_news_hold_s
FROM t
GROUP BY account
ORDER BY share_news_lots DESC, n_news DESC;
