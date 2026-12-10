-- The shape of each account's markout curve, for trades opened in [$from_ts, $to_ts).
-- Tables: trades, symbols, ref_mid; view: markouts. All figures in normal spreads.
-- The shape says what kind of edge it is, and so what to do about it:
--   speed        ahead one second after the fill. The client saw the move before our
--                price did. Fix the price first (the feed, the slow LP), then the account.
--   information  behind at one second like everyone else, ahead a minute or five later.
--                Nothing is wrong with the price; the client knows something. Widen or route.
--   none         no edge that passes the evidence bar ($t_min, at least $min_trades trades).
-- drift_5s: the move of the reference mid in the trade's direction over the 5 seconds
-- before the fill. Above zero means the account buys what has just gone up.
WITH d AS (
    SELECT t.account,
           avg(t.side * (r1.mid - r0.mid) / s.pip / s.spread_pips) AS drift_5s
    FROM trades t
    JOIN symbols s ON s.symbol = t.symbol
    ASOF JOIN ref_mid r1 ON r1.symbol = t.symbol AND t.ts >= r1.ts
    ASOF JOIN ref_mid r0 ON r0.symbol = t.symbol AND t.ts - INTERVAL 5 SECOND >= r0.ts
    WHERE t.ts >= $from_ts::TIMESTAMP AND t.ts < $to_ts::TIMESTAMP
    GROUP BY t.account
),
m AS (
    SELECT mk.account, mk.horizon_s, count(*) AS n,
           avg(mk.markout_pips / s.spread_pips) AS mean,
           avg(mk.markout_pips) / (stddev_samp(mk.markout_pips) / sqrt(count(*))) AS t
    FROM markouts mk
    JOIN symbols s ON s.symbol = mk.symbol
    WHERE mk.ts >= $from_ts::TIMESTAMP AND mk.ts < $to_ts::TIMESTAMP
    GROUP BY mk.account, mk.horizon_s
),
wide AS (
    SELECT account, max(n) AS n_trades,
           max(mean) FILTER (horizon_s = 1) AS m_1s, max(t) FILTER (horizon_s = 1) AS t_1s,
           max(mean) FILTER (horizon_s = 60) AS m_60s, max(t) FILTER (horizon_s = 60) AS t_60s,
           max(mean) FILTER (horizon_s = 300) AS m_300s, max(t) FILTER (horizon_s = 300) AS t_300s
    FROM m GROUP BY account
)
SELECT w.account, w.n_trades, round(d.drift_5s, 2) AS drift_5s,
       round(w.m_1s, 2) AS m_1s, round(w.m_60s, 2) AS m_60s, round(w.m_300s, 2) AS m_300s,
       CASE WHEN w.n_trades < $min_trades THEN 'none'
            WHEN w.m_1s > 0 AND w.t_1s > $t_min THEN 'speed'
            WHEN greatest(w.t_60s, w.t_300s) > $t_min THEN 'information'
            ELSE 'none' END AS shape
FROM wide w
JOIN d USING (account)
ORDER BY shape = 'none', shape DESC, w.m_1s DESC;
