-- Every trade one account opened in [$from_ts, $to_ts), with the evidence per trade.
-- Tables: trades, markouts, symbols, ref_mid.
-- edge_spreads: how far the fill was on the client's side of the reference mid at the
-- time of the fill, in normal spreads. A normal fill is about -0.5 or lower.
WITH m AS (
    SELECT position_id, ts,
           max(markout_pips) FILTER (horizon_s = 1) AS markout_1s_pips,
           max(markout_pips) FILTER (horizon_s = 60) AS markout_60s_pips
    FROM markouts
    WHERE account = $account
    GROUP BY position_id, ts
)
SELECT t.ts, t.symbol, t.side, t.lots, t.price, t.route,
       round(epoch_ms(t.close_ts) / 1000.0 - epoch_ms(t.ts) / 1000.0, 1) AS hold_s,
       round(t.pnl_usd, 2) AS pnl_usd,
       round(t.side * (r.mid - t.price) / (s.pip * s.spread_pips), 2) AS edge_spreads,
       round(m.markout_1s_pips, 2) AS markout_1s_pips,
       round(m.markout_60s_pips, 2) AS markout_60s_pips
FROM trades t
JOIN symbols s ON s.symbol = t.symbol
ASOF JOIN ref_mid r ON r.symbol = t.symbol AND t.ts >= r.ts
LEFT JOIN m ON m.position_id = t.position_id AND m.ts = t.ts
WHERE t.account = $account AND t.ts >= $from_ts::TIMESTAMP AND t.ts < $to_ts::TIMESTAMP
ORDER BY t.ts;
