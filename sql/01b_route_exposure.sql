-- Open client positions and house hedges by execution route, at $as_of.
-- Tables: deals, lp_fills, symbols, ref_mid.
-- B-book rows are risk the house carries. LP rows for client flow are positions
-- the house holds at that LP back-to-back with clients (no market risk, but
-- credit and margin at the LP). Hedge rows are the house's own positions there.
WITH legs AS (
    SELECT symbol, route, 'client' AS purpose, side * lots AS signed_lots, abs(lots) AS lots
    FROM deals WHERE ts <= $as_of::TIMESTAMP
    UNION ALL
    SELECT symbol, lp, 'hedge', side * filled, filled
    FROM lp_fills
    WHERE purpose = 'hedge' AND status = 'filled' AND ts <= $as_of::TIMESTAMP
),
price AS (
    SELECT s.symbol, s.contract_size, s.profit_ccy, r.mid
    FROM symbols s
    CROSS JOIN (SELECT $as_of::TIMESTAMP AS as_of) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.as_of >= r.ts
)
SELECT l.route, l.purpose, l.symbol,
       round(sum(l.lots), 2) AS traded_lots,
       round(sum(l.signed_lots), 2) AS net_open_lots,
       round(sum(l.signed_lots) * usd_per_lot(p.contract_size, p.profit_ccy, p.mid)) AS net_open_usd
FROM legs l
JOIN price p USING (symbol)
GROUP BY l.route, l.purpose, l.symbol, p.contract_size, p.profit_ccy, p.mid
ORDER BY l.route, l.purpose, l.symbol;
