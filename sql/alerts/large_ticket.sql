-- Alert: one B-book deal is worth $warn or more of the symbol's limit.
-- Tables: deals, symbols.
SELECT d.ts, d.login::VARCHAR AS entity,
       round(d.lots * usd_per_lot(s.contract_size, s.profit_ccy, d.price) / s.limit_usd, 2) AS value,
       format('deal {} {} {} {} lots', d.deal_id, d.symbol,
              CASE WHEN d.side > 0 THEN 'buy' ELSE 'sell' END, d.lots) AS detail
FROM deals d
JOIN symbols s ON s.symbol = d.symbol
WHERE d.route = 'B-book' AND d.entry <> 'out'
  AND d.ts >= $from_ts::TIMESTAMP AND d.ts < $to_ts::TIMESTAMP
  AND d.lots * usd_per_lot(s.contract_size, s.profit_ccy, d.price) / s.limit_usd >= $warn
ORDER BY d.ts;
