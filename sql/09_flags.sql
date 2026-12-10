-- One flag per account, from the results of checks 03 to 06 for the same period.
-- Inputs (registered by desklab/detect.py): scorecard, markout, stale, news, linked.
-- Thresholds come from [flags] in config.toml.
-- The rules are applied in order; an account gets the first one it meets.
-- The news rule looks at behaviour only (where the volume is), not at whether the
-- account has made money yet: a handful of releases is too few to judge that.
WITH m AS (
    SELECT account,
           max(n) AS n,
           max(mean_pips) FILTER (horizon_s = 1) AS mean_1s,
           max(t_stat) FILTER (horizon_s = 1) AS t_1s,
           max(t_stat) FILTER (horizon_s = 60) AS t_60s,
           max(t_stat) FILTER (horizon_s = 300) AS t_300s
    FROM markout
    GROUP BY account
)
SELECT s.account, s.grp, s.ib, s.n_trades, s.pnl_usd, s.median_hold_s, s.share_under_10s,
       m.t_1s, m.t_60s, m.t_300s, st.share_stale, n.share_news_lots, s.swap_avoided_usd,
       CASE
           WHEN s.account IN (SELECT account_a FROM linked UNION SELECT account_b FROM linked)
               THEN 'linked_hedge'
           WHEN s.n_trades >= $min_trades AND m.mean_1s > 0 AND m.t_1s > $t_min
                AND s.share_under_10s > $la_share_under_10s
                AND st.share_stale > $la_share_stale
               THEN 'latency_arb'
           WHEN n.n_news >= $news_min_trades AND n.share_news_lots > $news_share_lots
               THEN 'news'
           WHEN s.n_trades >= $min_trades AND greatest(m.t_60s, m.t_300s) > $t_min
               THEN 'informed'
           WHEN s.swap_free AND s.max_rollovers >= $swap_min_rollovers
                AND s.swap_avoided_usd > $swap_min_usd
               THEN 'swap_abuse'
           WHEN s.n_trades >= $scalp_min_trades AND s.median_hold_s < $scalp_median_hold_s
               THEN 'scalping_watch'
           ELSE 'none'
       END AS flag
FROM scorecard s
JOIN m USING (account)
JOIN stale st USING (account)
JOIN news n USING (account)
ORDER BY flag, s.pnl_usd DESC;
