-- The five accounts with the largest open B-book position in each symbol at $as_of.
-- Tables: deals, accounts.
-- share: the account's net lots over the clients' net lots in that symbol. It can
-- exceed 1 or be negative when accounts are on opposite sides.
WITH per_account AS (
    SELECT symbol, login AS account, sum(side * lots) AS net_lots
    FROM deals
    WHERE route = 'B-book' AND ts <= $as_of::TIMESTAMP
    GROUP BY symbol, login
    HAVING abs(sum(side * lots)) > 0.001
)
SELECT p.symbol, p.account, a.grp, a.ib, round(p.net_lots, 2) AS net_lots,
       round(p.net_lots / nullif(sum(p.net_lots) OVER (PARTITION BY p.symbol), 0), 2) AS share
FROM per_account p
JOIN accounts a ON a.login = p.account
QUALIFY row_number() OVER (PARTITION BY p.symbol ORDER BY abs(p.net_lots) DESC) <= 5
ORDER BY p.symbol, abs(p.net_lots) DESC;
