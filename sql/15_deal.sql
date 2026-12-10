-- Everything known about one deal ($deal), for a dispute or a complaint.
-- Tables: deals, orders, accounts, symbols, ticks, ref_mid, lp_fills.
--   feed_bid / feed_ask: the client feed when the order was requested.
--   ref_mid, lp1..lp3: the reference mid and each LP's mid when the deal was filled.
--   slippage_pips: fill against the requested price; above zero is worse for the client.
--   edge_spreads: how far the fill was on the client's side of the reference mid, in
--                 normal spreads. A normal fill is about -0.5 to -1.
WITH d AS (
    SELECT d.*, o.ts_req, o.price_req, o.reason
    FROM deals d JOIN orders o USING (order_id)
    WHERE d.deal_id = $deal
)
SELECT d.deal_id, d.order_id, d.login AS account, a.grp, d.symbol, d.side, d.lots, d.entry, d.reason, d.route,
       d.ts_req, d.ts AS ts_fill, epoch_ms(d.ts) - epoch_ms(d.ts_req) AS fill_ms,
       d.price_req, d.price, t.bid AS feed_bid, t.ask AS feed_ask,
       r.mid AS ref_mid, r.lp1, r.lp2, r.lp3,
       s.pip, s.digits, s.spread_pips, s.markup_pips,
       round(d.side * (d.price - d.price_req) / s.pip, 2) AS slippage_pips,
       round(d.side * (r.mid - d.price) / (s.pip * s.spread_pips), 2) AS edge_spreads,
       f.latency_ms AS lp_latency_ms, f.price_fill AS lp_price,
       (SELECT string_agg(lp, ', ') FROM lp_fills x
        WHERE x.order_id = d.order_id AND x.status = 'rejected') AS rejected_by
FROM d
JOIN accounts a ON a.login = d.login
JOIN symbols s ON s.symbol = d.symbol
ASOF JOIN ticks t ON t.symbol = d.symbol AND d.ts_req >= t.ts
ASOF JOIN ref_mid r ON r.symbol = d.symbol AND d.ts >= r.ts
LEFT JOIN lp_fills f ON f.order_id = d.order_id AND f.status = 'filled' AND f.purpose = 'client';
