-- One row per account for trades opened in [$from_ts, $to_ts).  (Drill D2)
-- Tables: trades, accounts, symbols.
-- P&L, win rate and holding time use the trades closed before $to_ts.
-- rollovers: how many 22:00 UTC rollovers (17:00 New York in winter) a position
-- was held through. swap_avoided_usd: the swap a normal account would have paid
-- on those nights (single rate, no triple day) on positions whose side pays swap.
WITH t AS (
    SELECT tr.*,
           tr.close_ts IS NOT NULL AND tr.close_ts < $to_ts::TIMESTAMP AS closed,
           epoch_ms(tr.close_ts) / 1000.0 - epoch_ms(tr.ts) / 1000.0 AS hold_s,
           tr.lots * usd_per_lot(s.contract_size, s.profit_ccy, tr.price) AS notional_usd,
           date_diff('day', (tr.ts - INTERVAL 22 HOUR)::DATE,
                     (least(coalesce(tr.close_ts, $to_ts::TIMESTAMP), $to_ts::TIMESTAMP)
                      - INTERVAL 22 HOUR)::DATE) AS rollovers,
           CASE WHEN tr.side > 0 THEN s.swap_long ELSE s.swap_short END
               * power(10, -s.digits) * s.contract_size * tr.lots AS swap_per_night
    FROM trades tr
    JOIN symbols s USING (symbol)
    WHERE tr.ts >= $from_ts::TIMESTAMP AND tr.ts < $to_ts::TIMESTAMP
)
SELECT t.account, a.grp, a.ib, a.swap_free,
       count(*) AS n_trades,
       count(*) FILTER (closed) AS n_closed,
       round(sum(lots), 2) AS lots,
       coalesce(round(sum(pnl_usd) FILTER (closed)), 0) AS pnl_usd,
       round(avg((pnl_usd > 0)::INT) FILTER (closed), 3) AS win_rate,
       round(median(hold_s) FILTER (closed), 1) AS median_hold_s,
       round(avg((hold_s < 10)::INT) FILTER (closed), 3) AS share_under_10s,
       round(avg((hold_s < 60)::INT) FILTER (closed), 3) AS share_under_60s,
       round(sum(pnl_usd) FILTER (closed) / nullif(sum(notional_usd) FILTER (closed), 0) * 1e6) AS pnl_per_million,
       max(rollovers) AS max_rollovers,
       round(-sum(least(swap_per_night, 0) * rollovers)) AS swap_avoided_usd
FROM t
JOIN accounts a ON a.login = t.account
GROUP BY t.account, a.grp, a.ib, a.swap_free
ORDER BY pnl_usd DESC NULLS LAST;
