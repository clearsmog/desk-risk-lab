-- Swap check: charges in [$from_ts, $to_ts) that do not agree with the symbol table.
-- Tables: swaps, symbols, accounts, ref_mid.
-- Finds a swap-free account that was charged, a wrong number of nights (a missed
-- triple day), and an amount that is not rate x lots x nights.
WITH expected AS (
    SELECT w.*, a.swap_free,
           CASE WHEN lower(dayname(w.ts)) = s.swap_3day THEN 3 ELSE 1 END AS nights_due,
           round(to_usd(CASE WHEN w.side > 0 THEN s.swap_long ELSE s.swap_short END
                        * power(10, -s.digits) * s.contract_size * w.lots
                        * CASE WHEN lower(dayname(w.ts)) = s.swap_3day THEN 3 ELSE 1 END,
                        s.profit_ccy, r.mid), 2) AS swap_due_usd
    FROM swaps w
    JOIN symbols s ON s.symbol = w.symbol
    JOIN accounts a ON a.login = w.account
    ASOF JOIN ref_mid r ON r.symbol = w.symbol AND w.ts >= r.ts
    WHERE w.ts >= $from_ts::TIMESTAMP AND w.ts < $to_ts::TIMESTAMP
)
SELECT ts, account, position_id, symbol, lots, nights, nights_due, swap_usd, swap_due_usd,
       CASE WHEN swap_free THEN 'swap-free account charged'
            WHEN nights <> nights_due THEN 'wrong number of nights'
            ELSE 'wrong amount' END AS problem
FROM expected
WHERE swap_free OR nights <> nights_due OR abs(swap_usd - swap_due_usd) > 0.01
ORDER BY ts, position_id;
