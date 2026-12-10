-- How far each open position's symbol can move before the account is stopped out, at $as_of.
-- Uses: account_state (sql/00_views.sql). Tables: trades, symbols, ref_mid.
-- For an account with equity E, margin M and a net position of N lots in a symbol, a
-- move of x in that symbol changes equity by N x (USD notional of one lot) x x. The
-- stop-out comes where E + that = $stop_out x M, so
--   move_pct = ($stop_out x M - E) / (N x USD per lot)
-- Other symbols are held where they are and M is not re-priced, so it is a close guide,
-- not the server's exact level. Nearest first: these are the accounts a gap would reach.
WITH price AS (
    SELECT s.symbol, s.contract_size, s.profit_ccy, r.mid
    FROM symbols s
    CROSS JOIN (SELECT $as_of::TIMESTAMP AS as_of) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.as_of >= r.ts
),
net AS (
    SELECT account, symbol, sum(side * lots) AS net_lots
    FROM trades
    WHERE ts <= $as_of::TIMESTAMP AND (close_ts IS NULL OR close_ts > $as_of::TIMESTAMP)
    GROUP BY account, symbol
    HAVING abs(sum(side * lots)) > 0.001
)
SELECT st.account, st.grp, st.ib, n.symbol, round(n.net_lots, 2) AS net_lots,
       st.equity, st.margin, st.margin_level,
       round(($stop_out * st.margin - st.equity)
             / (n.net_lots * usd_per_lot(p.contract_size, p.profit_ccy, p.mid)) * 100, 2) AS move_pct,
       round(p.mid * (1 + ($stop_out * st.margin - st.equity)
             / (n.net_lots * usd_per_lot(p.contract_size, p.profit_ccy, p.mid))), 2) AS stop_out_price
FROM account_state($as_of, '', 0) st
JOIN net n ON n.account = st.account
JOIN price p ON p.symbol = n.symbol
WHERE st.margin_level >= $stop_out
ORDER BY abs(move_pct);
