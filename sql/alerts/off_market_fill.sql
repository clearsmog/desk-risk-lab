-- Alert: a client deal was filled $warn normal spreads or more on the client's
-- side of the reference mid. A normal fill is about half a spread on the other side.
-- Tables: deals, symbols, ref_mid.
SELECT d.ts, d.login::VARCHAR AS entity,
       round(d.side * (r.mid - d.price) / (s.pip * s.spread_pips), 1) AS value,
       format('deal {} {} {} {} lots at {}, mid {}', d.deal_id, d.symbol,
              CASE WHEN d.side > 0 THEN 'buy' ELSE 'sell' END, d.lots, d.price, round(r.mid, s.digits::INTEGER)) AS detail
FROM deals d
JOIN symbols s ON s.symbol = d.symbol
ASOF JOIN ref_mid r ON r.symbol = d.symbol AND d.ts >= r.ts
WHERE d.ts >= $from_ts::TIMESTAMP AND d.ts < $to_ts::TIMESTAMP
  AND d.side * (r.mid - d.price) / (s.pip * s.spread_pips) >= $warn
ORDER BY d.ts;
