-- LP feed faults in [$from_ts, $to_ts), found from the quotes alone.
-- Tables: ref_mid (which carries each LP's latest mid), symbols.
-- An LP is "away" while its latest mid is more than 1.5 normal spreads from the
-- reference price. Consecutive moments away form one episode.
--   stale:      the reference moved and the LP did not follow for at least half a second.
--   off_market: the episode began with the LP's own new quote, more than four
--               normal spreads from the reference, and ended when the LP re-quoted.
-- After a sharp move every LP is away for a few tens of milliseconds: the slow
-- ones have not followed yet, and the fastest one is ahead of the reference until
-- the others catch up. The half-second minimum and the "ended when the LP
-- re-quoted" condition remove those.
WITH per_lp AS (
    SELECT symbol, ts, mid AS ref,
           unnest(['LP1', 'LP2', 'LP3']) AS lp,
           unnest([lp1, lp2, lp3]) AS lp_mid
    FROM ref_mid
    WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
),
marked AS (
    SELECT p.*, abs(p.lp_mid - p.ref) / (s.spread_pips * s.pip) AS gap_spreads,
           p.lp_mid <> lag(p.lp_mid) OVER w AS requoted,
           lead(p.ts) OVER w AS next_ts
    FROM per_lp p
    JOIN symbols s ON s.symbol = p.symbol
    WINDOW w AS (PARTITION BY p.symbol, p.lp ORDER BY p.ts)
),
starts AS (
    SELECT *, gap_spreads > 1.5 AS away,
           gap_spreads > 1.5 AND NOT coalesce(lag(gap_spreads > 1.5) OVER w, FALSE) AS starts_here
    FROM marked
    WINDOW w AS (PARTITION BY symbol, lp ORDER BY ts)
),
numbered AS (
    SELECT *, sum(starts_here::INT) OVER w AS episode,
           lead(requoted) OVER w AS next_is_own_quote
    FROM starts
    WINDOW w AS (PARTITION BY symbol, lp ORDER BY ts)
),
episodes AS (
    SELECT lp, symbol, min(ts) AS ts_from, max(next_ts) AS ts_to,
           arg_min(requoted, ts) AS began_with_own_quote,
           arg_min(gap_spreads, ts) AS first_gap,
           arg_max(next_is_own_quote, ts) AS ended_with_own_quote,
           max(gap_spreads) AS max_gap
    FROM numbered
    WHERE away
    GROUP BY lp, symbol, episode
)
SELECT lp, symbol, ts_from, ts_to,
       CASE WHEN began_with_own_quote AND ended_with_own_quote AND first_gap > 4
            THEN 'off_market' ELSE 'stale' END AS kind,
       epoch_ms(ts_to) - epoch_ms(ts_from) AS held_ms,
       round(max_gap, 2) AS max_gap_spreads
FROM episodes
WHERE (began_with_own_quote AND ended_with_own_quote AND first_gap > 4)
   OR epoch_ms(ts_to) - epoch_ms(ts_from) >= 500
ORDER BY ts_from, symbol;
