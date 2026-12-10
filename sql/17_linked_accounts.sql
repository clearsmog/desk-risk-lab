-- Linked accounts: pairs of accounts that open opposite positions of about the same
-- size in the same symbol within seconds of each other, more than once.
-- Trades opened in [$from_ts, $to_ts). Tables: trades, accounts.
-- Together the pair has no market risk. It is done to collect something on one leg
-- (a bonus, a rebate, a swap-free account) or to leave the losing leg below zero for
-- the broker to reset. Thresholds are [flags] linked_* in config.toml.
--   matches  pairs of opening orders that fit
--   share    matches over the trades of the quieter account: two busy accounts will
--            cross by chance now and then, but not on half of everything they do
WITH opens AS (
    SELECT account, symbol, ts, side, lots
    FROM trades
    WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
),
n AS (SELECT account, count(*) AS n_trades FROM opens GROUP BY account),
matched AS (
    SELECT a.account AS account_a, b.account AS account_b, a.symbol, a.ts, a.lots
    FROM opens a
    JOIN opens b
      ON b.symbol = a.symbol AND b.side = -a.side AND b.account > a.account
     AND b.ts BETWEEN a.ts - to_seconds($linked_window_s) AND a.ts + to_seconds($linked_window_s)
     AND abs(a.lots - b.lots) <= $linked_lots_tol * greatest(a.lots, b.lots)
)
SELECT m.account_a, m.account_b, xa.ib AS ib_a, xb.ib AS ib_b,
       count(*) AS matches,
       round(count(*) / least(any_value(na.n_trades), any_value(nb.n_trades)), 2) AS share,
       round(sum(m.lots), 2) AS lots_each,
       min(m.ts) AS first_ts, max(m.ts) AS last_ts
FROM matched m
JOIN n na ON na.account = m.account_a
JOIN n nb ON nb.account = m.account_b
JOIN accounts xa ON xa.login = m.account_a
JOIN accounts xb ON xb.login = m.account_b
GROUP BY ALL
HAVING count(*) >= $linked_min_matches
   AND count(*) / least(any_value(na.n_trades), any_value(nb.n_trades)) >= $linked_min_share
ORDER BY matches DESC, account_a;
