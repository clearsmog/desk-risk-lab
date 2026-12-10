-- House net position per symbol against its limit, at $as_of.  (Drill D1)
-- Tables: deals, lp_fills, symbols, ref_mid.
-- The house is the other side of every B-book deal, so its position is minus the
-- clients' net B-book position, plus whatever it has hedged at LPs.
WITH clients AS (
    SELECT symbol, sum(side * lots) AS client_net_lots
    FROM deals
    WHERE route = 'B-book' AND ts <= $as_of::TIMESTAMP
    GROUP BY symbol
),
hedges AS (
    SELECT symbol, sum(side * filled) AS hedge_lots
    FROM lp_fills
    WHERE purpose = 'hedge' AND status = 'filled' AND ts <= $as_of::TIMESTAMP
    GROUP BY symbol
),
price AS (
    SELECT s.symbol, r.mid
    FROM symbols s
    CROSS JOIN (SELECT $as_of::TIMESTAMP AS as_of) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.as_of >= r.ts
)
SELECT s.symbol,
       round(coalesce(c.client_net_lots, 0), 2) AS client_net_lots,
       round(coalesce(h.hedge_lots, 0), 2) AS hedge_lots,
       round(coalesce(h.hedge_lots, 0) - coalesce(c.client_net_lots, 0), 2) AS house_net_lots,
       round((coalesce(h.hedge_lots, 0) - coalesce(c.client_net_lots, 0))
             * usd_per_lot(s.contract_size, s.profit_ccy, p.mid)) AS house_net_usd,
       s.limit_usd,
       round(abs(coalesce(h.hedge_lots, 0) - coalesce(c.client_net_lots, 0))
             * usd_per_lot(s.contract_size, s.profit_ccy, p.mid) / s.limit_usd, 3) AS utilisation
FROM symbols s
JOIN price p USING (symbol)
LEFT JOIN clients c USING (symbol)
LEFT JOIN hedges h USING (symbol)
ORDER BY utilisation DESC;
