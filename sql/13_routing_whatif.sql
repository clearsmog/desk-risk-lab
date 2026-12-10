-- Routing what-if: for trades opened in [$from_ts, $to_ts) on B-book accounts, what
-- the house makes from each account if it keeps the trades (B-book) or passes them
-- to an LP (A-book). Input: flagged(account, flag), the flags from an EARLIER period.
-- Tables: trades, symbols, ref_mid.
--   B-book: the house is the counterparty, so it makes minus the client's P&L.
--   A-book: the house keeps the markup only (half per side).
--   Wider:  the trades stay on the B-book and the account is quoted $widen_spreads
--           normal spreads wider (half per side), which it pays on every round trip.
-- Assumes the clients would have traded the same way and that an LP would have
-- filled them at the same prices. That is weakest for the wider spread: an account
-- that lives on a small edge would trade less once the edge is gone, so widen_usd is
-- the most the house would collect. Open trades are valued at the mid at $to_ts.
-- Balances reset from below zero are not taken off the B-book figure here.
WITH price AS (
    SELECT s.*, r.mid AS last_mid
    FROM symbols s
    CROSS JOIN (SELECT $to_ts::TIMESTAMP AS at) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.at >= r.ts
),
t AS (
    SELECT tr.account,
           tr.close_ts IS NOT NULL AND tr.close_ts < $to_ts::TIMESTAMP AS closed,
           tr.pnl_usd,
           to_usd(tr.side * (p.last_mid - tr.price) * tr.lots * p.contract_size, p.profit_ccy, p.last_mid) AS open_pnl_usd,
           to_usd(tr.lots * p.contract_size * p.markup_pips * p.pip, p.profit_ccy, tr.price) AS markup_usd,
           to_usd(tr.lots * p.contract_size * $widen_spreads * p.spread_pips * p.pip, p.profit_ccy, tr.price) AS widen_usd
    FROM trades tr
    JOIN price p ON p.symbol = tr.symbol
    WHERE tr.route = 'B-book' AND tr.ts >= $from_ts::TIMESTAMP AND tr.ts < $to_ts::TIMESTAMP
)
SELECT t.account, coalesce(f.flag, 'none') AS flag,
       coalesce(f.flag, 'none') IN ('latency_arb', 'news', 'informed') AS to_a_book,
       count(*) AS trades,
       round(sum(CASE WHEN closed THEN pnl_usd ELSE open_pnl_usd END)) AS client_pnl_usd,
       round(sum(markup_usd * CASE WHEN closed THEN 1 ELSE 0.5 END)) AS markup_usd,
       round(sum(widen_usd * CASE WHEN closed THEN 1 ELSE 0.5 END)) AS widen_usd
FROM t
LEFT JOIN flagged f USING (account)
GROUP BY ALL
ORDER BY client_pnl_usd DESC;
