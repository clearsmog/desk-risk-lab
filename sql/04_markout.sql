-- Markout per account and horizon for trades opened in [$from_ts, $to_ts).  (Drill D4)
-- Views: markouts (defined in 00_views.sql).
-- t_stat = mean / (standard deviation / sqrt(n)): how sure we can be that the mean
-- is not zero. Short-horizon markouts of different trades barely overlap, so the
-- usual formula is acceptable at 1 to 60 seconds; at 300 seconds treat it as a guide.
SELECT account, horizon_s,
       count(*) AS n,
       round(avg(markout_pips), 3) AS mean_pips,
       round(stddev_samp(markout_pips), 3) AS sd_pips,
       round(avg(markout_pips) / (stddev_samp(markout_pips) / sqrt(count(*))), 2) AS t_stat
FROM markouts
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
GROUP BY account, horizon_s
ORDER BY account, horizon_s;
