-- House P&L per symbol and book, from the start of the data to $as_of.
-- Tables: deals, lp_fills, balance_ops, symbols, ref_mid.
-- B-book: the house is the counterparty, so its P&L is minus the clients' P&L.
--   Clients' total P&L (closed and open) = what they received minus what they paid,
--   plus their open position valued at the current mid.
--   realised = minus the profit booked on closing deals; floating = the rest.
-- A-book: no market risk. The house keeps the markup (half per side) and commission.
-- Hedge: the house's own positions at LPs, valued the same way as the B-book.
-- Reset: balances below zero that were written off after a stop-out. The B-book row
--   counts the whole of the client's loss as the house's gain; this takes back the part
--   the client never paid. It is booked on the symbol that caused the stop-out.
-- Amounts in a non-USD profit currency are converted at the current mid.
WITH price AS (
    SELECT s.*, r.mid
    FROM symbols s
    CROSS JOIN (SELECT $as_of::TIMESTAMP AS as_of) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.as_of >= r.ts
),
b_book AS (
    SELECT d.symbol, 'B-book' AS book, sum(d.lots) AS volume_lots,
           -sum(d.profit) AS realised_usd,
           -to_usd((sum(-d.side * d.lots * d.price) + sum(d.side * d.lots) * any_value(p.mid))
                   * any_value(p.contract_size), any_value(p.profit_ccy), any_value(p.mid)) AS total_usd,
           0 AS markup_usd, -sum(d.commission) AS commission_usd
    FROM deals d JOIN price p USING (symbol)
    WHERE d.route = 'B-book' AND d.ts <= $as_of::TIMESTAMP
    GROUP BY d.symbol
),
a_book AS (
    SELECT d.symbol, 'A-book' AS book, sum(d.lots) AS volume_lots, 0 AS realised_usd, 0 AS total_usd,
           sum(to_usd(d.lots * p.contract_size * p.markup_pips * p.pip / 2, p.profit_ccy, d.price)) AS markup_usd,
           -sum(d.commission) AS commission_usd
    FROM deals d JOIN price p USING (symbol)
    WHERE d.route <> 'B-book' AND d.ts <= $as_of::TIMESTAMP
    GROUP BY d.symbol
),
hedge AS (
    SELECT f.symbol, 'hedge' AS book, sum(f.filled) AS volume_lots, 0 AS realised_usd,
           to_usd((sum(-f.side * f.filled * f.price_fill) + sum(f.side * f.filled) * any_value(p.mid))
                  * any_value(p.contract_size), any_value(p.profit_ccy), any_value(p.mid)) AS total_usd,
           0 AS markup_usd, 0 AS commission_usd
    FROM lp_fills f JOIN price p USING (symbol)
    WHERE f.purpose = 'hedge' AND f.status = 'filled' AND f.ts <= $as_of::TIMESTAMP
    GROUP BY f.symbol
),
reset AS (
    SELECT symbol, 'reset' AS book, 0 AS volume_lots, -sum(amount_usd) AS realised_usd,
           -sum(amount_usd) AS total_usd, 0 AS markup_usd, 0 AS commission_usd
    FROM balance_ops
    WHERE ts <= $as_of::TIMESTAMP
    GROUP BY symbol
)
SELECT symbol, book, round(volume_lots, 2) AS volume_lots,
       round(realised_usd) AS realised_usd,
       round(total_usd - realised_usd) AS floating_usd,
       round(markup_usd) AS markup_usd,
       round(commission_usd) + 0 AS commission_usd,
       round(total_usd + markup_usd + commission_usd) AS house_pnl_usd
FROM (SELECT * FROM b_book UNION ALL SELECT * FROM a_book UNION ALL SELECT * FROM hedge
      UNION ALL SELECT * FROM reset)
ORDER BY book, symbol;
