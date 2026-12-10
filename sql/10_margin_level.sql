-- Margin level of every account with open positions at $as_of, lowest first.
-- Uses: account_state (sql/00_views.sql), which reads trades, deals, swaps, ref_mid.
-- Under $call (1.0 = 100%) the account is on margin call; under $stop_out its
-- positions would be closed by the server, largest loss first.
SELECT account, grp, ib, leverage, balance, open_positions, equity, margin, margin_level,
       CASE WHEN margin_level < $stop_out THEN 'stop-out'
            WHEN margin_level < $call THEN 'margin call'
            ELSE 'ok' END AS status
FROM account_state($as_of, '', 0)
WHERE open_positions > 0
ORDER BY margin_level;
