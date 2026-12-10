-- One row per introducing broker (IB) for trades opened in [$from_ts, $to_ts).
-- Input: flagged(account, flag), the flags of check 09. Tables: trades, accounts,
-- symbols, markouts, balance_ops.
-- An IB's clients arrive together and often trade alike, so flow is also read per IB:
-- who brings the accounts that take money from the book, and who brings the ones that
-- were reset from below zero.
--   client_pnl_usd   closed trades; above zero is the house's loss on a B-book
--   markout_1s       mean markout one second after the fill, in normal spreads
--   flagged          accounts with a toxic flag (not the scalping watch list)
WITH t AS (
    SELECT tr.*, a.ib,
           tr.close_ts IS NOT NULL AND tr.close_ts < $to_ts::TIMESTAMP AS closed
    FROM trades tr
    JOIN accounts a ON a.login = tr.account
    WHERE tr.ts >= $from_ts::TIMESTAMP AND tr.ts < $to_ts::TIMESTAMP
),
per_ib AS (
    SELECT ib, count(DISTINCT account) AS accounts, count(*) AS trades, round(sum(lots), 2) AS lots,
           round(sum(pnl_usd) FILTER (closed)) AS client_pnl_usd
    FROM t GROUP BY ib
),
winners AS (
    SELECT ib, round(avg((pnl > 0)::INT), 2) AS share_winning
    FROM (SELECT ib, account, sum(pnl_usd) FILTER (closed) AS pnl FROM t GROUP BY ib, account)
    GROUP BY ib
),
mk AS (
    SELECT a.ib, round(avg(m.markout_pips / s.spread_pips), 2) AS markout_1s
    FROM markouts m
    JOIN accounts a ON a.login = m.account
    JOIN symbols s ON s.symbol = m.symbol
    WHERE m.horizon_s = 1 AND m.ts >= $from_ts::TIMESTAMP AND m.ts < $to_ts::TIMESTAMP
    GROUP BY a.ib
),
fl AS (
    SELECT a.ib, count(*) AS flagged, string_agg(DISTINCT f.flag, ', ' ORDER BY f.flag) AS flags
    FROM flagged f
    JOIN accounts a ON a.login = f.account
    WHERE f.flag NOT IN ('none', 'scalping_watch')
    GROUP BY a.ib
),
resets AS (
    SELECT a.ib, round(sum(b.amount_usd)) AS reset_usd
    FROM balance_ops b
    JOIN accounts a ON a.login = b.login
    WHERE b.ts >= $from_ts::TIMESTAMP AND b.ts < $to_ts::TIMESTAMP
    GROUP BY a.ib
)
SELECT p.ib, p.accounts, p.trades, p.lots, p.client_pnl_usd, w.share_winning, mk.markout_1s,
       coalesce(fl.flagged, 0) AS flagged, coalesce(fl.flags, '') AS flags,
       coalesce(r.reset_usd, 0) AS reset_usd
FROM per_ib p
JOIN winners w USING (ib)
LEFT JOIN mk USING (ib)
LEFT JOIN fl USING (ib)
LEFT JOIN resets r USING (ib)
ORDER BY p.client_pnl_usd DESC;
