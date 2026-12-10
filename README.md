# desk-risk-lab

A small simulated FX/CFD broker for practising dealing-desk risk monitoring: three liquidity-provider feeds, an aggregated client feed with markup, MT5-style orders and deals, and a bridge that routes each order to the A-book or the B-book. The desk's checks (exposure, markouts, stale quotes, LP execution quality) are SQL files run on DuckDB.

Personal project. All data is synthetic, and every parameter in `config.toml` is an assumption.

Status: the simulation is built (market data, clients, bridge, MT5-style orders and deals). The checks come next.

## Run

```
uv sync
uv run desklab build      # 5 simulated days, about 11 million rows, about 12 seconds
uv run desklab charts     # writes docs/img/*.png
uv run pytest -q
```

## Market data

| Table | Rows (5 days) | Content |
|---|---|---|
| `lp_quotes` | 6.6 million | Bid, ask and size from LP1, LP2, LP3 for six symbols |
| `ticks` | 4.5 million | The client feed: best bid and ask across LPs plus markup |
| `news_events` | 6 | Scheduled releases (synthetic calendar) |
| `symbols` | 6 | MT5-style symbol specification |
| `truth_feed` | 2,184 | Where the slow LP froze or sent an off-market price. The checks never read this table; it exists to score them |

How it is generated:

1. One true mid price per symbol moves at random moments, more often in busy hours, with a jump and a burst of volatility at each news release.
2. Each LP quotes around that mid with its own spread and delay (5, 20 and 80 ms). LPs widen around news.
3. LP3 sometimes stops updating for 0.5 to 3 seconds, most often just as the market jumps.
4. The client feed takes the best bid and best ask across the three LPs and does not check how old each quote is. A frozen LP3 quote therefore stays in the feed as long as it is the best price.

The chart shows one such episode at a news release. The market rises 25 pips; LP3 keeps its old price for 2.6 seconds, and the client feed's ask sits about 12 pips below the other two LPs for that time. A client who buys at the client ask in that window is buying below the market.

![LP3 freezes while the market moves](docs/img/stale_episode.png)

## Clients, bridge and trade records

| Table | Rows (5 days) | Content |
|---|---|---|
| `accounts` | 286 | Login, group, leverage, balance, swap-free flag, hedging or netting |
| `routing_rules` | 30 | A-book or B-book per group and symbol |
| `orders` | 36,499 | Every order request, filled or rejected, with the requested price and both timestamps |
| `deals` | 36,487 | One per filled order: entry `in` / `out` / `inout`, position id, price, profit, route |
| `lp_fills` | 5,437 | Every order sent to an LP (client A-book orders and house hedges): latency, status, quoted and filled price |
| `truth_accounts`, `truth_deals` | 286 / 18,277 | The archetype behind each account and each opening deal. Used only for scoring |

Orders, deals and positions follow MetaTrader 5: each filled order produces one deal; a deal opens (`in`), closes (`out`) or reverses (`inout`) a position; the position id is the ticket of the opening order. Hedging accounts hold one position per trade. Netting accounts hold one position per symbol, and an order larger than the opposite position reverses it.

Client archetypes (in `config.toml`, never visible to the checks):

| Archetype | Accounts | What it does |
|---|---|---|
| Retail directional | 200 | Random entries, holds of minutes to days, stop-loss and take-profit |
| Retail active | 45 | The same with more trades and shorter holds; half are netting accounts |
| Scalper | 15 | Follows the last few seconds' move, holds seconds to a minute. Has no information |
| Latency arbitrage | 5 | Watches a faster feed and trades when the client feed is behind it; also places ordinary trades |
| News trader | 5 | Opens seconds before a release, right about the direction 70% of the time |
| Informed | 3 | Right about the next 5 minutes 75% of the time |
| Swap-free carry | 3 | Swap-free accounts holding the side that normally pays swap |
| Institutional | 10 | Larger tickets, routed to the A-book |

No account is given a profit. Each one reads the same client feed and its orders are filled at the price in force when they arrive, so any edge has to show up in the fills.

The bridge:

- B-book orders are filled in house at the client feed price.
- A-book orders go to the LP showing the best price. Each LP has its own response time, last-look tolerance and slippage policy: LP1 fills at the new price either way, LP2 fills at the quoted price or rejects, LP3 passes on only the moves that hurt the client. After a reject the order is tried once at the next LP.
- After each B-book fill the house compares its net position in the symbol with the limit and hedges the excess at an LP.

## Limits

- Symbols move independently of each other apart from the shared news times.
- LPs show one price and one size each (top of book only), and order size does not affect the fill.
- Prices run 24 hours a day for five days with no session breaks.
- Stop-loss and take-profit levels are checked every 10 seconds, not on every tick.
- Swaps, margin calls and stop-outs are not applied yet.
