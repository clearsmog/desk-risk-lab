-- The stop-outs in [$from_ts, $to_ts): what the server closed and what was left.
-- Tables: margin_events, balance_ops, orders, deals, accounts.
--   margin_level   just before the server acted. Far below the stop-out level means the price
--                  jumped past the level between two checks, so there was nothing to close at.
--   closed_pnl_usd the profit booked on the positions the server closed
--   reset_usd      the balance below zero that was written off (negative balance protection).
--                  On the B-book this is a loss the client's P&L shows but the house never collects.
WITH so AS (
    SELECT d.login, d.ts::DATE AS day, round(sum(d.profit)) AS closed_pnl_usd,
           string_agg(DISTINCT d.symbol, ', ') AS symbols
    FROM deals d
    JOIN orders o USING (order_id)
    WHERE o.reason = 'so'
    GROUP BY d.login, d.ts::DATE
)
SELECT e.ts, e.login AS account, a.grp, a.ib, e.margin_level, e.equity, e.margin,
       e.positions_closed, so.symbols, so.closed_pnl_usd,
       coalesce(b.amount_usd, 0) AS reset_usd
FROM margin_events e
JOIN accounts a ON a.login = e.login
LEFT JOIN so ON so.login = e.login AND so.day = e.ts::DATE
LEFT JOIN balance_ops b ON b.login = e.login AND b.ts = e.ts
WHERE e.event = 'stop-out' AND e.ts >= $from_ts::TIMESTAMP AND e.ts < $to_ts::TIMESTAMP
ORDER BY e.ts;
