-- Gap scenario: $symbol opens $gap_pct percent away from the price at $as_of, down
-- and up, with no chance to trade in between.
-- Uses: account_state (sql/00_views.sql). Tables: deals, lp_fills, symbols, ref_mid.
--   house_pnl_usd      the house's net position (B-book plus hedges) x the move
--   stop_outs          accounts whose margin level is under $stop_out after the move
--   negative_accounts  accounts whose equity is below zero after the move
--   uncollectable_usd  that negative equity: part of the house's paper gain on those
--                      clients that it will not collect if balances are reset to zero
WITH house AS (
    SELECT s.symbol, s.contract_size, s.profit_ccy, r.mid,
           coalesce((SELECT sum(side * filled) FROM lp_fills
                     WHERE symbol = s.symbol AND purpose = 'hedge' AND status = 'filled' AND ts <= $as_of::TIMESTAMP), 0)
         - coalesce((SELECT sum(side * lots) FROM deals
                     WHERE symbol = s.symbol AND route = 'B-book' AND ts <= $as_of::TIMESTAMP), 0) AS house_net_lots
    FROM symbols s
    CROSS JOIN (SELECT $as_of::TIMESTAMP AS as_of) clock
    ASOF JOIN ref_mid r ON r.symbol = s.symbol AND clock.as_of >= r.ts
    WHERE s.symbol = $symbol
),
moves AS (SELECT unnest([-1, 0, 1]) * $gap_pct::DOUBLE AS gap_pct),
clients AS (
    SELECT m.gap_pct,
           count(*) FILTER (st.margin_level < $stop_out) AS stop_outs,
           count(*) FILTER (st.equity < 0) AS negative_accounts,
           round(coalesce(-sum(st.equity) FILTER (st.equity < 0), 0)) AS uncollectable_usd
    FROM moves m, account_state($as_of, $symbol, m.gap_pct) st
    WHERE st.open_positions > 0
    GROUP BY m.gap_pct
)
SELECT h.symbol, c.gap_pct, round(h.mid * (1 + c.gap_pct / 100), 2) AS price,
       round(h.house_net_lots, 2) AS house_net_lots,
       round(to_usd(h.house_net_lots * h.contract_size * h.mid * c.gap_pct / 100,
                    h.profit_ccy, h.mid * (1 + c.gap_pct / 100))) + 0 AS house_pnl_usd,
       c.stop_outs, c.negative_accounts, c.uncollectable_usd
FROM house h CROSS JOIN clients c
ORDER BY c.gap_pct;
