-- How concentrated the clients' profit is: the share of all winning accounts' profit
-- that the top 1, 5, 10 and 20 accounts took. B-book trades closed in [$from_ts, $to_ts).
-- Tables: trades.
-- A B-book expects many small winners. When a handful of accounts hold most of the
-- profit, the book's result depends on them, and they are the first to look at.
WITH p AS (
    SELECT account, sum(pnl_usd) AS pnl
    FROM trades
    WHERE route = 'B-book' AND close_ts >= $from_ts::TIMESTAMP AND close_ts < $to_ts::TIMESTAMP
    GROUP BY account
),
w AS (
    SELECT account, pnl, row_number() OVER (ORDER BY pnl DESC) AS rank,
           sum(pnl) OVER () AS all_winners, count(*) OVER () AS winners
    FROM p WHERE pnl > 0
)
SELECT top.n AS top_accounts,
       round(sum(w.pnl) FILTER (w.rank <= top.n)) AS profit_usd,
       round(sum(w.pnl) FILTER (w.rank <= top.n) / any_value(w.all_winners), 3) AS share_of_profit,
       any_value(w.winners) AS winning_accounts,
       round(any_value(w.all_winners)) AS all_winners_usd
FROM w
CROSS JOIN (SELECT unnest([1, 5, 10, 20]) AS n) top
GROUP BY top.n
ORDER BY top.n;
