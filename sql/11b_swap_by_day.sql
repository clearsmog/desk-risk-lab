-- Swap by rollover and symbol in [$from_ts, $to_ts). Below zero is paid by clients.
-- On B-book positions the house keeps what clients pay and pays what they earn.
-- Tables: swaps.
SELECT ts, symbol, any_value(nights) AS nights, count(*) AS positions, round(sum(lots), 2) AS lots,
       round(sum(swap_usd)) + 0 AS client_swap_usd,
       round(coalesce(-sum(swap_usd) FILTER (route = 'B-book'), 0)) + 0 AS house_b_book_usd
FROM swaps
WHERE ts >= $from_ts::TIMESTAMP AND ts < $to_ts::TIMESTAMP
GROUP BY ts, symbol
ORDER BY ts, symbol;
