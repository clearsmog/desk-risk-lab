-- Objects every check builds on. Run once after the tables are loaded.

-- USD notional of one lot.
CREATE OR REPLACE MACRO usd_per_lot(contract_size, profit_ccy, price) AS
    contract_size * CASE WHEN profit_ccy = 'USD' THEN price ELSE 1 END;

-- Convert an amount in the symbol's profit currency to USD.
CREATE OR REPLACE MACRO to_usd(amount, profit_ccy, price) AS
    CASE WHEN profit_ccy = 'USD' THEN amount ELSE amount / price END;

-- ref_mid: the reference price. At every moment any LP re-quotes, take each LP's
-- latest mid (columns lp1, lp2, lp3) and keep the middle one of the three as mid.
-- One stale or off-market LP cannot move it.
CREATE OR REPLACE TABLE ref_mid AS
WITH wide AS (
    SELECT symbol, ts,
           max(CASE WHEN lp = 'LP1' THEN (bid + ask) / 2 END) AS lp1,
           max(CASE WHEN lp = 'LP2' THEN (bid + ask) / 2 END) AS lp2,
           max(CASE WHEN lp = 'LP3' THEN (bid + ask) / 2 END) AS lp3
    FROM lp_quotes
    GROUP BY symbol, ts
),
latest AS (
    SELECT symbol, ts,
           last_value(lp1 IGNORE NULLS) OVER w AS lp1,
           last_value(lp2 IGNORE NULLS) OVER w AS lp2,
           last_value(lp3 IGNORE NULLS) OVER w AS lp3
    FROM wide
    WINDOW w AS (PARTITION BY symbol ORDER BY ts)
)
SELECT symbol, ts,
       lp1 + lp2 + lp3 - greatest(lp1, lp2, lp3) - least(lp1, lp2, lp3) AS mid,
       lp1, lp2, lp3
FROM latest
WHERE lp1 IS NOT NULL AND lp2 IS NOT NULL AND lp3 IS NOT NULL
ORDER BY symbol, ts;

-- trades: one row per round trip, built from MT5 deals.
--   ts, price            the opening deal
--   close_ts, close_price  the closing deal; NULL while the position is open
--   side                 +1 buy, -1 sell (the client's side)
-- Hedging accounts: each "in" deal opens a position and one "out" deal closes it.
-- Netting accounts: one position per symbol. A trade is the life of that position
-- from flat (or from a reversal) until it is flat (or reversed) again. An "inout"
-- deal is split into the part that closes the old position and the part that
-- opens the new one. Prices are volume-weighted over the deals involved.
CREATE OR REPLACE VIEW trades AS
WITH hedging AS (
    SELECT o.position_id, o.ts, o.login AS account, o.symbol, o.side, o.lots, o.price,
           c.ts AS close_ts, c.price AS close_price, o.route
    FROM deals o
    JOIN accounts a USING (login)
    LEFT JOIN deals c ON c.position_id = o.position_id AND c.entry = 'out'
    WHERE a.margin_mode = 'hedging' AND o.entry = 'in'
),
net_deals AS (
    -- volumes in whole 0.01 lots, and the position held just before each deal
    SELECT d.*, round(d.lots * 100)::INT AS centi,
           coalesce(sum(d.side * round(d.lots * 100)::INT) OVER (
               PARTITION BY d.login, d.symbol ORDER BY d.deal_id
               ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS held_before
    FROM deals d
    JOIN accounts a USING (login)
    WHERE a.margin_mode = 'netting'
),
split AS (
    SELECT *,
           CASE WHEN held_before * side < 0 THEN least(centi, abs(held_before)) ELSE 0 END AS closing
    FROM net_deals
),
numbered AS (
    -- a new trade starts when the position was flat, or when the deal reverses it
    SELECT *, centi - closing AS opening,
           sum(CASE WHEN held_before = 0 OR (closing > 0 AND centi > closing) THEN 1 ELSE 0 END)
               OVER (PARTITION BY login, symbol ORDER BY deal_id) AS trade_no
    FROM split
),
legs AS (
    SELECT login, symbol, trade_no, position_id, ts, side, price, opening, 0 AS closing
    FROM numbered WHERE opening > 0
    UNION ALL
    -- the closing part of a reversal belongs to the trade before it
    SELECT login, symbol, trade_no - (opening > 0)::INT, position_id, ts, side, price, 0, closing
    FROM numbered WHERE closing > 0
),
netting AS (
    SELECT any_value(position_id) AS position_id,
           min(ts) FILTER (opening > 0) AS ts,
           login AS account, symbol,
           any_value(side) FILTER (opening > 0) AS side,
           (sum(opening) - CASE WHEN sum(closing) < sum(opening) THEN sum(closing) ELSE 0 END) / 100.0 AS lots,
           sum(price * opening) / sum(opening) AS price,
           CASE WHEN sum(closing) = sum(opening) THEN max(ts) FILTER (closing > 0) END AS close_ts,
           CASE WHEN sum(closing) = sum(opening) THEN sum(price * closing) / sum(closing) END AS close_price,
           'B-book' AS route
    FROM legs
    GROUP BY login, symbol, trade_no
)
SELECT t.*,
       to_usd(t.side * (t.close_price - t.price) * t.lots * s.contract_size,
              s.profit_ccy, t.close_price) AS pnl_usd
FROM (SELECT * FROM hedging UNION ALL SELECT * FROM netting) t
JOIN symbols s USING (symbol);

-- markouts: how far the reference price moved in the client's favour after each
-- opening fill, in pips, at 1, 5, 30, 60 and 300 seconds.
--   markout = side * (ref_mid at ts + horizon - fill price) / pip
-- Positive means the client is ahead. An uninformed client starts about half a
-- spread behind and stays there.
CREATE OR REPLACE VIEW markouts AS
SELECT t.position_id, t.account, t.symbol, t.ts, h.horizon_s,
       t.side * (r.mid - t.price) / s.pip AS markout_pips
FROM trades t
JOIN symbols s ON s.symbol = t.symbol
CROSS JOIN (SELECT unnest([1, 5, 30, 60, 300]) AS horizon_s) h
ASOF JOIN ref_mid r
  ON r.symbol = t.symbol AND t.ts + to_seconds(h.horizon_s) >= r.ts;

-- swaps: the rollover. One row per position for every 22:00 UTC rollover (17:00
-- New York in winter) it was held through.
--   swap = points per lot (swap_long or swap_short) x point x contract size x lots x nights
--   nights is 3 on the symbol's triple-swap weekday (the weekend's interest), else 1.
-- Below zero is paid by the client. Swap-free accounts get no rows.
CREATE OR REPLACE TABLE swaps AS
WITH rollovers AS (
    SELECT unnest(range(min(ts)::DATE + INTERVAL 22 HOUR, max(ts), INTERVAL 1 DAY)) AS roll_ts FROM deals
),
weekdays AS (
    -- no rollover on Saturday or Sunday; the triple day covers the weekend
    SELECT roll_ts FROM rollovers WHERE isodow(roll_ts) < 6
),
held AS (
    SELECT ro.roll_ts AS ts, tr.account, tr.position_id, tr.symbol, tr.side, tr.lots, tr.route,
           CASE WHEN lower(dayname(ro.roll_ts)) = s.swap_3day THEN 3 ELSE 1 END AS nights,
           CASE WHEN tr.side > 0 THEN s.swap_long ELSE s.swap_short END AS points,
           s.digits, s.contract_size, s.profit_ccy
    FROM trades tr
    JOIN weekdays ro ON tr.ts < ro.roll_ts AND (tr.close_ts IS NULL OR tr.close_ts >= ro.roll_ts)
    JOIN symbols s ON s.symbol = tr.symbol
    JOIN accounts a ON a.login = tr.account
    WHERE NOT a.swap_free
)
SELECT h.ts, h.account, h.position_id, h.symbol, h.side, h.lots, h.route, h.nights, h.points,
       round(to_usd(h.points * power(10, -h.digits) * h.contract_size * h.lots * h.nights,
                    h.profit_ccy, r.mid), 2) AS swap_usd
FROM held h
ASOF JOIN ref_mid r ON r.symbol = h.symbol AND h.ts >= r.ts
ORDER BY h.ts, h.position_id;

-- account_state(moment, gap_symbol, gap_pct): every account's money at one moment.
--   equity       = balance + closed P&L + commission + swaps + balance resets + floating P&L
--   margin       = per symbol, the account's open lots x the USD notional of one lot x a
--                  margin rate that rises with size: each tier of margin_tiers covers the
--                  lots between from_lots and to_lots at 1 / its leverage. The symbol's
--                  margin rate and 1 / the account's leverage are floors on every tier.
--   margin_level = equity / margin (1.0 = 100%)
-- Open positions are valued at the reference mid, after moving gap_symbol by
-- gap_pct percent (pass '' and 0 for no move). Both legs of a hedged pair count.
CREATE OR REPLACE MACRO account_state(moment, gap_symbol, gap_pct) AS TABLE
WITH price AS (
    SELECT s.*, r.mid * (1 + CASE WHEN s.symbol = gap_symbol THEN gap_pct / 100.0 ELSE 0 END) AS px
    FROM symbols s
    CROSS JOIN (SELECT moment::TIMESTAMP AS at_ts) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.at_ts >= r.ts
),
pos AS (
    -- one row per account and symbol
    SELECT tr.account, tr.symbol,
           sum(CASE WHEN tr.close_ts <= moment::TIMESTAMP THEN tr.pnl_usd ELSE 0 END) AS closed_pnl,
           sum(CASE WHEN tr.close_ts <= moment::TIMESTAMP THEN 0 ELSE
               to_usd(tr.side * (p.px - tr.price) * tr.lots * p.contract_size, p.profit_ccy, p.px) END) AS floating,
           sum(CASE WHEN tr.close_ts <= moment::TIMESTAMP THEN 0 ELSE tr.lots END) AS open_lots,
           sum(CASE WHEN tr.close_ts <= moment::TIMESTAMP THEN 0 ELSE tr.side * tr.lots END) AS net_lots,
           count(*) FILTER (tr.close_ts IS NULL OR tr.close_ts > moment::TIMESTAMP) AS open_positions
    FROM trades tr
    JOIN price p ON p.symbol = tr.symbol
    WHERE tr.ts <= moment::TIMESTAMP
    GROUP BY tr.account, tr.symbol
),
m AS (
    SELECT pos.account,
           sum(greatest(0, least(pos.open_lots, mt.to_lots) - mt.from_lots)
               * usd_per_lot(p.contract_size, p.profit_ccy, p.px)
               * greatest(p.margin_rate, 1.0 / a.leverage, 1.0 / mt.leverage)) AS margin
    FROM pos
    JOIN price p ON p.symbol = pos.symbol
    JOIN accounts a ON a.login = pos.account
    JOIN margin_tiers mt ON mt.asset_class = p.asset_class
    GROUP BY pos.account
),
t AS (
    SELECT account, sum(closed_pnl) AS closed_pnl, sum(floating) AS floating,
           sum(open_positions) AS open_positions
    FROM pos GROUP BY account
),
c AS (SELECT login AS account, sum(commission) AS commission FROM deals WHERE ts <= moment::TIMESTAMP GROUP BY login),
w AS (SELECT account, sum(swap_usd) AS swap FROM swaps WHERE ts <= moment::TIMESTAMP GROUP BY account),
b AS (SELECT login AS account, sum(amount_usd) AS reset FROM balance_ops WHERE ts <= moment::TIMESTAMP GROUP BY login),
e AS (
    SELECT a.login AS account, a.grp, a.ib, a.leverage, a.balance, t.open_positions, m.margin,
           a.balance + t.closed_pnl + coalesce(c.commission, 0) + coalesce(w.swap, 0)
               + coalesce(b.reset, 0) + t.floating AS equity
    FROM accounts a
    JOIN t ON t.account = a.login
    JOIN m ON m.account = a.login
    LEFT JOIN c ON c.account = a.login
    LEFT JOIN w ON w.account = a.login
    LEFT JOIN b ON b.account = a.login
)
SELECT account, grp, ib, leverage, balance, open_positions,
       round(equity, 2) AS equity, round(margin, 2) AS margin,
       round(equity / nullif(margin, 0), 3) AS margin_level
FROM e;
