# desk-risk-lab

A small simulated FX/CFD broker for practising dealing-desk risk monitoring: three liquidity-provider feeds, an aggregated client feed with markup, MT5-style orders and deals, and a bridge that routes each order to the A-book or the B-book. The desk's checks (exposure, markouts, stale quotes, LP execution quality) are SQL files run on DuckDB.

Personal project. All data is synthetic, and every parameter in `config.toml` is an assumption.

```
config.toml  (symbols, LPs, client groups and archetypes, limits, thresholds, seed)
     |
     v
market: one mid price per symbol, news jumps
     |
     +--> LP1, LP2, LP3 quotes (own spread, delay, LP3 freezes)   -> lp_quotes
     +--> client feed: best bid and ask across LPs plus markup    -> ticks
     |
     v
clients: account archetypes read the client feed and send orders
     |
     v
bridge: B-book fill in house | A-book order to an LP (latency, last look,
        reject, slippage) | overflow hedge       -> orders, deals, lp_fills
     |
     v
DuckDB  -->  sql/*.sql  -->  flags, alerts, daily report, deal investigator, dashboard
```

## Run

```
uv sync
uv run desklab build            # 5 simulated days, about 11 million rows, about 40 seconds
uv run desklab detect --score   # flag accounts from days 1-3, compare with the planted labels
uv run desklab sql 01           # any check in sql/ by number: exposure against limits
uv run desklab sql 07           # LP execution quality
uv run desklab routing          # A/B routing what-if: flag on days 1-3, measure on days 4-5
uv run desklab investigate --deal 1346    # one deal, for a dispute or complaint
uv run desklab sql 10 --as-of "2026-12-04 13:31"    # margin levels just after Friday's release
uv run desklab sql 16 --symbol XAUUSD --gap-pct 3  # gap scenario
uv run desklab alerts --date 2026-12-03   # the alerts raised that day
uv run desklab report --date 2026-12-03   # the daily desk report, as Markdown
uv run desklab charts           # writes docs/img/*.png
uv run streamlit run app.py     # the dashboard
uv run pytest -q
```

## Findings

The simulation plants a few accounts that trade in ways a dealing desk cares about (listed under "Clients" below) among 245 ordinary retail accounts. The checks see only what a desk would see: quotes, orders and deals. Flags are computed from the first three days.

| Planted behaviour | Accounts planted | Flagged | Correct | Missed |
|---|---|---|---|---|
| Latency arbitrage | 5 | 5 | 5 | 0 |
| News trading | 5 | 5 | 5 | 0 |
| Informed (5-minute edge) | 3 | 1 | 1 | 2 |
| Swap-free carry | 3 | 3 | 3 | 0 |
| Scalping (watch list, not toxic) | 15 | 14 | 14 | 1 |

No retail or institutional account was flagged, including the most profitable retail accounts.

Two of the three informed accounts were missed. Their edge builds over minutes, so each trade says little, and three days of trades did not reach the evidence bar (t above 3). With all five days, two of the three are flagged. Latency arbitrage is caught quickly because its edge is there one second after every fill.

![Markout curves by flag](docs/img/markout_curves.png)

What separates the groups:

- **Latency arbitrage.** The five accounts win 64% to 72% of their trades and hold for about 5 seconds. A fast scalper looks the same on those two numbers. The difference is where they are one second after the fill: 1.5 spreads ahead, while every other group is 0.8 spreads behind. Two thirds of their entries were at a price already on the wrong side of the reference mid (a stale quote); for every other group that share is under 1%.
- **News.** More than 90% of their volume is opened in the 30 seconds before a scheduled release. Their markout is negative at 1 and 5 seconds and large after the release.
- **Scalpers.** Holds of seconds to a minute, no edge at any horizon. They are listed to watch, not as toxic.

The stale quotes all come from one LP. Check 08 finds the episodes from the quotes alone: 465 in three days, every one of them a labelled LP3 fault (it finds 35% of all labelled faults; the rest are freezes shorter than half a second or during which the price moved less than 1.5 spreads).

LP execution quality, days 1 to 3 (check 07):

| LP | Orders | Reject rate | Latency p50 / p95 (ms) | Fills worse than quoted | Fills better than quoted |
|---|---|---|---|---|---|
| LP1 | 1,893 | 0.1% | 29 / 68 | 1.5% | 1.4% |
| LP2 | 740 | 4.5% | 59 / 142 | 0% | 0% |
| LP3 | 612 | 8.3% | 117 / 264 | 3.9% | 0% |

LP1 slips both ways, so it is passing on the market. LP2 never slips but rejects when the price has moved (last look). LP3 is the slowest, rejects the most, and only ever slips against us.

## Dashboard

`uv run streamlit run app.py` opens four pages. Every figure comes from one file in `sql/`, and each section shows that SQL.

**Monitor.** A replay clock steps through the week. At the chosen time the page shows house P&L by book, each symbol's position against its limit, how the position got there, and which accounts and routes it comes from.

![Monitor page](docs/img/dashboard_monitor.png)

**Client flow.** Markout curves by flag, the account table with the evidence behind each flag, and one account's markout, holding times and trades.

![Client flow page](docs/img/dashboard_clients.png)

**LP and feed quality.** Rejects, latency and slippage direction per LP, the feed faults found from the quotes, the quotes around any one fault, and the hours when the client spread widens.

![LP and feed quality page](docs/img/dashboard_quality.png)

**Routing and hedging.** The what-if below, the accounts it moves, and every overflow hedge order.

![Routing and hedging page](docs/img/dashboard_routing.png)

## A/B routing: does acting on the flags pay?

Accounts are flagged on days 1 to 3. The comparison is on the trades opened on days 4 and 5, which the flags never saw. Accounts already on the A-book (the institutional group) are left out.

| Policy for days 4-5 | Accounts on A-book | B-book: minus client P&L | A-book: markup kept | House P&L (USD) |
|---|---|---|---|---|
| All B-book | 0 | -11,952 | 0 | -11,952 |
| All A-book | 271 | 0 | 20,129 | 20,129 |
| A-book the 11 flagged accounts | 11 | 24,582 | 4,548 | 29,130 |

The 11 flagged accounts (5 latency arbitrage, 5 news, 1 informed) made 36,534 USD on days 4 and 5. Kept on the B-book, that is the house's loss; passed to an LP, the house keeps 4,548 of markup instead. The other 260 accounts lost 24,582 between them, which the house keeps only if they stay on the B-book. Sending everyone to the A-book gives that up.

What the number leaves out: it assumes the clients would have traded the same way and that an LP would have filled them at the same prices. An LP with last look would reject part of the latency-arbitrage flow, and might complain about the rest. Two days is a short test: the 14 scalpers lost 23,097 in it, which is most of the B-book gain. `sql/13_routing_whatif.sql` is the query.

Overflow hedges: when a symbol's house position passes its limit, the bridge hedges it back to 80% of the limit at the best-priced LP. When the clients' position shrinks and the hedge has pushed the house more than 20% of the limit the other way, the hedge is cut. The week has 18 hedge orders (4 rejected by LP3 and retried elsewhere); `sql/14_hedges.sql` lists them.

## Investigating one deal

`desklab investigate --deal N` answers a dispute or a complaint from one query (`sql/15_deal.sql`): what was requested and when, how it was routed and filled, the client feed and each LP at that moment, and whether the fill was on the market. It ends with a reply for the client.

A normal B-book fill:

```text
Deal 9415  (order 9416, account 10046, group retail)
  sell 0.03 lots XAUUSD, entry in, reason client
  requested  2026-12-01 10:04:14.977  at 4036.29
  filled     2026-12-01 10:04:14.980  at 4036.29  (3 ms, slippage +0 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   4036.29 / 4036.51
  reference mid at the fill    4036.45   (LP1 4036.45, LP2 4036.48, LP3 4036.32)
  fill against the mid         -0.66 normal spreads (above zero = in the client's favour)
Finding: on-market
  The fill was 0.66 normal spreads from the reference mid, which is the usual spread and markup.
Reply to the client
  Your market order to sell 0.03 lots of XAUUSD was received at 10:04:14.977 UTC and filled 3 ms later at 4036.29. At that moment our quote was 4036.29 / 4036.51, so you were filled at the price you asked for. The fill is consistent with the market at the time, so the trade stands.
```

A fill on a stale quote. LP3 had stopped updating, its old ask was the best ask, and the client feed followed it:

```text
Deal 1346  (order 1346, account 10265, group retail)
  buy 0.71 lots EURUSD, entry in, reason client
  requested  2026-11-30 08:01:26.460  at 1.15958
  filled     2026-11-30 08:01:26.463  at 1.15958  (3 ms, slippage +0 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   1.15953 / 1.15958
  reference mid at the fill    1.15966   (LP1 1.15966, LP2 1.15966, LP3 1.15944)
  fill against the mid         +4 normal spreads (above zero = in the client's favour)
Finding: off-market, in the client's favour
  The fill was 4.0 normal spreads better than the reference mid: the client dealt on a price that was behind the market (LP3 was 11.0 spreads away).
Reply to the client
  Your market order to buy 0.71 lots of EURUSD was received at 08:01:26.460 UTC and filled 3 ms later at 1.15958. At that moment our quote was 1.15953 / 1.15958, so you were filled at the price you asked for. The trade stands.
Desk action
  Check the account for latency arbitrage (check 05) and the LP's feed (check 08).
```

![Quotes around deal 1346](docs/img/deal_1346.png)

The finding is by distance from the reference mid, in normal spreads: more than 0.5 on the client's side is a late price; more than 2.5 on the other side is a bad fill that needs correcting; anything between is on-market. For an A-book deal the output also gives the LP, its latency, any LP that rejected the order first, and the slippage.

## Rollover, margin and a gap scenario

**Rollover.** At 22:00 UTC (17:00 New York in winter) every open position is charged or paid swap: points per lot from the symbol table x point x contract size x lots, three nights on the symbol's triple-swap weekday (Wednesday for FX, metals and oil, Friday for the index here). Swap-free accounts are skipped. A test holds 2 lots of EURUSD long at -6.5 points from Monday to the next Monday: -13 USD a night, 1 + 1 + 3 + 1 + 1 = 7 nights, -91 USD.

| Rollover | Nights (FX / index) | Positions | Client swap (USD) |
|---|---|---|---|
| Mon | 1 / 1 | 59 | -113 |
| Tue | 1 / 1 | 67 | 12 |
| Wed | 3 / 1 | 76 | -523 |
| Thu | 1 / 1 | 77 | -210 |
| Fri | 1 / 3 | 62 | -11 |

Over the week 174 accounts were charged a net 845 USD, 479 of it on B-book positions, which the house keeps. `sql/11_swap_check.sql` compares every charge with the symbol table and reports a swap-free account that was charged, a missed triple night, or a wrong amount. It finds none here; the test plants one of each of the first two.

**Margin level.** `sql/10_margin_level.sql` gives each account's equity (balance, closed P&L, commission, swaps, floating P&L), margin and margin level at any moment. Under 100% is a margin call, under 50% a stop-out. One minute after Friday's release, account 10198 (retail, balance 1,350) has equity of -103. At the end of the week one account is under the stop-out level, 10083 with equity of -1,309. The simulator does not close them, so the check shows what a stop-out would have prevented.

**Gap scenario.** `sql/16_gap_scenario.sql` moves one symbol by a given percentage with no trading in between. Gold at the end of the week, house short 13.27 lots:

| Gold gap | Price | House P&L (USD) | Accounts under stop-out | Negative equity (USD) |
|---|---|---|---|---|
| -3% | 3,899.39 | +160,036 | 7 | 85,062 |
| none | 4,019.98 | 0 | 1 | 1,309 |
| +3% | 4,140.58 | -160,036 | 4 | 4,802 |

The house loses 160,036 if gold gaps up. If it gaps down the house gains the same on paper, but 85,062 of client equity is below zero, and a broker that resets negative balances does not collect it.

## Alerts, daily report, reconciliation

`desklab build` runs nine alert rules over the week and stores what they raise. Seven are one query each in `sql/alerts/`; two (house loss for the day, newly flagged accounts) call existing checks from `desklab/alerts.py`. Thresholds are in `config.toml`.

| Rule | Raised when | Warning | Breach | Raised in 5 days |
|---|---|---|---|---|
| `exposure` | A symbol's house position passes a share of its limit | 80% | 100% | 14 |
| `house_pnl` | House loss since 00:00, checked hourly | 50k USD | 100k USD | 2 |
| `toxic_account` | An account is newly flagged at the end of a day | any | | 15 |
| `feed_fault` | Feed faults for one LP and symbol in an hour | 5 | 10 | 21 |
| `spread_wide` | Client spread above 3x its median, away from news | 10 s | 60 s | 0 |
| `lp_rejects` | Share of orders an LP rejected in an hour (20 orders or more) | 10% | 25% | 8 |
| `lp_latency` | An LP's 95th-percentile latency in an hour | 300 ms | 500 ms | 0 |
| `off_market_fill` | A fill on the client's side of the mid, in normal spreads | 4 | 8 | 43 |
| `large_ticket` | One B-book deal as a share of the symbol's limit | 50% | 100% | 17 |

Every `feed_fault` alert falls in an hour where a fault was planted for that LP and symbol (tested). `spread_wide` raised nothing because in this simulation the spread widens only around scheduled news, which the rule excludes.

`desklab report --date D` writes the day's report from the same checks: house P&L by book, positions and their peak, alerts, flagged accounts, client winners and losers, LP execution, feed faults and reconciliation. A sample is in [docs/report-2026-12-03.md](docs/report-2026-12-03.md).

`sql/12_recon.sql` compares every A-book client deal with the LP fill for the same order and returns the breaks. The simulated week has none; the test deletes a fill, changes a volume and deletes a deal, and expects those three breaks.

## The SQL

Three of the checks, then the full list.

Markout (`sql/00_views.sql`): how far the reference price moved in the client's favour after each opening fill.

```sql
SELECT t.position_id, t.account, t.symbol, t.ts, h.horizon_s,
       t.side * (r.mid - t.price) / s.pip AS markout_pips
FROM trades t
JOIN symbols s ON s.symbol = t.symbol
CROSS JOIN (SELECT unnest([1, 5, 30, 60, 300]) AS horizon_s) h
ASOF JOIN ref_mid r
  ON r.symbol = t.symbol AND t.ts + to_seconds(h.horizon_s) >= r.ts;
```

Stale-quote entries (`sql/05_stale_quote.sql`): a normal fill is on the wrong side of the mid, so its edge is negative. An edge above half a spread means the client dealt on a price that was behind the market.

```sql
SELECT t.account,
       t.side * (r.mid - t.price) / s.pip AS edge_pips
FROM trades t
JOIN symbols s ON s.symbol = t.symbol
ASOF JOIN ref_mid r ON r.symbol = t.symbol AND t.ts >= r.ts
```

House exposure against limits (`sql/01_exposure.sql`): the house is the other side of every B-book deal.

```sql
SELECT symbol, sum(side * lots) AS client_net_lots
FROM deals
WHERE route = 'B-book' AND ts <= $as_of::TIMESTAMP
GROUP BY symbol
```

| File | Question |
|---|---|
| `01_exposure.sql` | House net position per symbol against its limit, at a given time |
| `01b_route_exposure.sql` | Open positions and volume by route (B-book, each LP, hedges) |
| `01c_exposure_history.sql` | House position against its limit every 5 minutes |
| `01d_top_accounts.sql` | The accounts with the largest open B-book position per symbol |
| `02_house_pnl.sql` | House P&L by symbol and book: realised, floating, markup, commission |
| `03_account_scorecard.sql` | Per account: trades, P&L, win rate, holding time, swap avoided |
| `03b_account_trades.sql` | One account's trades with edge at the fill and markouts |
| `04_markout.sql` | Per account and horizon: mean markout and its t-statistic |
| `05_stale_quote.sql` | Per account: share of entries on a stale price |
| `06_news_window.sql` | Per account: share of volume opened around news |
| `07_lp_quality.sql` | Per LP: rejects, latency, slippage and its direction |
| `08_feed_quality.sql` | LP feed faults: frozen quotes and off-market prices |
| `08b_spread_by_hour.sql` | Client spread by symbol and hour |
| `09_flags.sql` | One flag per account from checks 03 to 06 |
| `10_margin_level.sql` | Equity, margin and margin level per account; margin call and stop-out candidates |
| `11_swap_check.sql` | Swap charges that disagree with the symbol table |
| `11b_swap_by_day.sql` | Swap by rollover and symbol |
| `12_recon.sql` | A-book deals against LP fills: breaks |
| `13_routing_whatif.sql` | Per account on the test days: client P&L (B-book) against markup (A-book) |
| `14_hedges.sql` | The house's hedge orders and the hedge position after each |
| `15_deal.sql` | One deal with its order, route, LP fill and the market at that moment |
| `16_gap_scenario.sql` | House P&L and client negative equity if one symbol gaps |
| `alerts/*.sql` | One alert rule each |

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
| `deals` | 36,489 | One per filled order: entry `in` / `out` / `inout`, position id, price, profit, route |
| `lp_fills` | 5,447 | Every order sent to an LP (client A-book orders and house hedges): latency, status, quoted and filled price |
| `swaps` | 341 | One row per position per 22:00 rollover it was held through: nights, points, swap in USD. Built by `sql/00_views.sql` |
| `truth_accounts`, `truth_deals` | 286 / 18,278 | The archetype behind each account and each opening deal. Used only for scoring |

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
- After each B-book fill the house compares its net position in the symbol with the limit and hedges the excess at an LP. When the clients' position shrinks, the hedge is cut back.

## Limits

- Nothing here connects to a real platform: no MT5 server or Manager API, no bridge, no FIX session. The tables follow MT5's order, deal and position model; the bridge is a simulation of the steps a real one takes.
- Symbols move independently of each other apart from the shared news times.
- LPs show one price and one size each (top of book only), and order size does not affect the fill.
- Prices run 24 hours a day for five days with no session breaks.
- Stop-loss and take-profit levels are checked every 10 seconds, not on every tick, so a stop hit during a fast move is filled further from its level than a real server would fill it.
- Swaps are computed after the simulation (`swaps` table) and are in account equity, but not in the house P&L of check 02 or in `deals.swap`. Margin calls and stop-outs are reported, not enforced, and there is no margin alert rule. Margin counts both legs of a hedged pair, and open positions are valued at the mid.
- Alerts are computed after the fact over stored data. An alert that depends on a level (exposure, house loss) is raised each time the level is passed, so a position hovering at 80% raises several.
- The flag thresholds were set before looking at the results, with one change afterwards: the news rule first required a positive markout and missed two news accounts that had not made money yet. It now looks only at where the volume is.
- Detection is scored against behaviour I generated. The rules would need recalibrating on real flow.
