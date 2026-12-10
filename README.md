# desk-risk-lab

[![tests](https://github.com/clearsmog/desk-risk-lab/actions/workflows/tests.yml/badge.svg)](https://github.com/clearsmog/desk-risk-lab/actions/workflows/tests.yml)
[中文简介](README.zh-CN.md)

A simulated FX/CFD broker for practising dealing-desk risk monitoring. Three liquidity providers quote six symbols (gold first), 292 client accounts trade through an MT5-style server and a bridge that routes each order to the A-book or the B-book, and the desk's checks are SQL files run on DuckDB.

Personal project. All data is synthetic, and every parameter in `config.toml` is an assumption.

**In 30 seconds**

- **What the desk sees.** Exposure against limits, house P&L by book, margin levels and stop-outs, alerts, LP execution quality, and a daily report. One page per job in a Streamlit dashboard; every figure is one file in `sql/`.
- **What it finds.** 24 accounts planted among 245 ordinary retail ones: latency arbitrage on a stale LP quote, news trading, swap-free carry, and pairs of accounts under one introducing broker (IB) that hedge each other across a news release and leave the losing side with a negative balance. The checks read only quotes, orders and deals, and are scored against the planted labels, misses included.
- **What to do about it.** Each finding maps to a desk action (table below), and a what-if on unseen days prices three of them.
- **One deal.** `desklab investigate --deal N` rebuilds a disputed fill, a slipped stop-loss or a stop-out from the records and writes the reply to the client.

![Monitor page](docs/img/dashboard_monitor.png)

| Finding | Evidence (check) | Desk action |
|---|---|---|
| Edge one second after the fill, entries on a price behind the market | Markout shape "speed", stale-entry share (04b, 05) | Fix the feed first: drop the stale LP quote from the aggregation (08 names the LP). Then delay or A-book the account |
| Edge only after a minute or more | Markout shape "information", volume before releases (04b, 06) | Widen or A-book around releases; do not treat as abuse |
| Two accounts, opposite positions, same size, seconds apart | Linked pairs (17), per-IB roll-up (03c) | Compliance: terms on hedging across accounts and negative-balance protection; review the IB |
| Swap-free account holding the side that pays swap | Swap avoided (03) | Admin fee or withdraw swap-free status |
| Short holds, no edge | Scalping watch list (09) | Leave on the B-book and watch |
| An LP that rejects when the price moved against it, or only slips one way | Last look by direction, slippage direction (07, 07b) | Take it up with the LP; lower its routing priority |
| Accounts close to the stop-out level in one symbol | Distance to stop-out (10b), gap scenario (16) | Know the negative-balance exposure before a release, not after |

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
uv run desklab build            # 5 simulated days, about 11 million rows, about 80 seconds
uv run desklab detect --score   # flag accounts from days 1-3, compare with the planted labels
uv run desklab sql 01           # any check in sql/ by number: exposure against limits
uv run desklab sql 07           # LP execution quality
uv run desklab routing          # A/B routing what-if: flag on days 1-3, measure on days 4-5
uv run desklab investigate --deal 30667   # one deal, for a dispute or complaint
uv run desklab sql 10c          # stop-outs and the negative balances written off
uv run desklab sql 10b --as-of "2026-12-04 13:29"   # who is nearest a stop-out a minute before Friday's release
uv run desklab sql 17           # linked accounts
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
| Latency arbitrage | 5 | 4 | 4 | 1 |
| News trading | 5 | 5 | 5 | 0 |
| Linked hedging pairs | 6 | 6 | 6 | 0 |
| Informed (5-minute edge) | 3 | 0 | 0 | 3 |
| Swap-free carry | 3 | 2 | 2 | 1 |
| Scalping (watch list, not toxic) | 15 | 13 | 12 | 3 |

No retail or institutional account was flagged, including the most profitable retail accounts.

The misses, all against a bar set in advance (t above 3, 500 USD of swap avoided):

- **Informed, 0 of 3.** Their edge builds over minutes, so each trade says little, and three days did not reach the bar. With all five days one of the three is flagged. The profit-concentration check below is the backstop for an account that makes money without tripping a rule.
- **One latency-arbitrage account** had t = 2.95 at one second and landed on the scalping watch list (the 13th account there). With five days all five are flagged.
- **One swap-free account** had avoided 368 USD by Wednesday night. It is flagged from Thursday.

![Markout curves by flag](docs/img/markout_curves.png)

What separates the groups:

- **Latency arbitrage.** The accounts win 51% to 75% of their trades and hold for about 5 seconds. A fast scalper looks the same on those two numbers. The difference is where they are one second after the fill: 2.2 spreads ahead, while every other group is 0.7 to 0.8 spreads behind. Between half and five sixths of their entries were at a price already on the wrong side of the reference mid (a stale quote); for every other group the average share is about 1% or less.
- **News.** More than 95% of their volume is opened in the 30 seconds before a scheduled release. Their markout is negative at 1 and 5 seconds and large after the release.
- **Scalpers.** Holds of seconds to a minute, no edge at any horizon. They are listed to watch, not as toxic.

**Speed or information.** `sql/04b_markout_shape.sql` puts the two side by side per account: the move of the reference mid in the five seconds before the fill, and the markout at 1, 60 and 300 seconds. The four flagged latency-arbitrage accounts enter after the market has already moved 5.6 spreads their way and are 2.3 spreads ahead a second later: they are reacting to a price the client feed has not shown yet. The news accounts enter with no move before (0.0) and are behind at one second (-0.7), then 11.8 spreads ahead at a minute. The first is a feed problem the broker can fix; the second is a pricing and routing decision.

**Linked accounts.** `sql/17_linked_accounts.sql` pairs orders from two accounts in the same symbol, opposite sides, sizes within 10%, within 5 seconds. Three pairs come out, every one of their trades matched, all under IB-104:

| Pair | Matched orders | Lots each (mean) | First seen |
|---|---|---|---|
| 10281 / 10282 | 4 | 1.54 | Mon 14:35 |
| 10277 / 10278 | 2 | 2.88 | Mon 14:44 |
| 10279 / 10280 | 2 | 5.55 | Mon 14:33 |

Each pair opens gold both ways at high leverage minutes before a release. On Tuesday's release the short sides of two pairs were stopped out at a margin level of -172% and -163%; the broker wrote off 5,881 USD of negative balance, and the two long sides are up 13,383 over the three days. That is the pattern the rule exists for.

**By introducing broker** (check 03c, days 1 to 3):

| IB | Accounts | Client P&L (USD) | Markout 1s (spreads) | Flagged | Flags | Written off (USD) |
|---|---|---|---|---|---|---|
| direct | 103 | 17,756 | -0.85 | 0 | | 0 |
| IB-104 | 25 | 12,975 | -0.80 | 8 | linked hedge, news, swap abuse | 5,881 |
| IB-103 | 44 | 767 | -0.28 | 6 | latency arbitrage, news, swap abuse | 0 |
| IB-102 | 61 | -960 | -0.86 | 3 | news | 0 |
| IB-101 | 59 | -12,539 | -0.79 | 0 | | 0 |

IB-103's one-second markout stands out before any single account is looked at (-0.28 against -0.8 everywhere else): the latency-arbitrage accounts all came through it.

**Profit concentration** (check 03d, B-book, days 1 to 3): 127 accounts were in profit for 82,946 USD in total. The top account took 17% of that, the top five 47%, the top ten 65%. Over the whole week the top account took 30%.

The stale quotes all come from one LP. Check 08 finds the episodes from the quotes alone: 465 in three days, every one of them a labelled LP3 fault (it finds 35% of all labelled faults; the rest are freezes shorter than half a second or during which the price moved less than 1.5 spreads).

LP execution quality, days 1 to 3 (check 07):

| LP | Orders | Reject rate | Latency p50 / p95 (ms) | Fills worse than quoted | Fills better than quoted |
|---|---|---|---|---|---|
| LP1 | 1,486 | 0.1% | 29 / 65 | 1.8% | 1.3% |
| LP2 | 579 | 2.9% | 62 / 136 | 0% | 0% |
| LP3 | 471 | 9.8% | 124 / 273 | 5.9% | 0% |

LP1 slips both ways, so it is passing on the market. LP2 never slips but rejects. LP3 is the slowest, rejects the most, and only ever slips against us.

Last look (check 07b) splits the rejects by how the reference mid moved while the LP held the order:

| LP | Price moved against the LP | Price flat | Price moved for the LP |
|---|---|---|---|
| LP1 | 3.8% (1 of 26) | 0% | 0% |
| LP2 | 38.2% (13 of 34) | 0.6% | 2.9% |
| LP3 | 39.7% (27 of 68) | 5.1% | 0% |

LP2 and LP3 reject four orders in ten when the price has moved against them and almost none when it moved their way, so the house carries the bad half of every move.

Depth (check 07c) compares the size each LP shows at its best price with the orders sent to it. On gold LP1 shows a median of 62.5 lots, LP3 25 and in its thinnest tenth 10 or less; over the week 5 gold orders were larger than the size shown (largest order 25.67 lots). The simulated LPs fill them in full anyway, which a real one would not (see Limits).

## Dashboard

`uv run streamlit run app.py` opens four pages. Every figure comes from one file in `sql/`, and each section shows that SQL.

**Monitor.** A replay clock steps through the week. At the chosen time the page shows house P&L by book, each symbol's position against its limit, the accounts nearest a stop-out and the stop-outs so far, the alerts of the last 24 hours, and which accounts and routes the position comes from. The screenshot is at the top of this page.

**Client flow.** Markout curves by flag, the account table with the evidence behind each flag, one account's markout, holding times and trades, and the IB roll-up, linked pairs and profit concentration.

![Client flow page](docs/img/dashboard_clients.png)

**LP and feed quality.** Rejects, latency and slippage direction per LP, last look by direction, depth, the feed faults found from the quotes, the quotes around any one fault, and the hours when the client spread widens.

![LP and feed quality page](docs/img/dashboard_quality.png)

**Routing and hedging.** The what-if below, the accounts it moves, and every overflow hedge order.

![Routing and hedging page](docs/img/dashboard_routing.png)

## A/B routing: does acting on the flags pay?

Accounts are flagged on days 1 to 3. The comparison is on the trades opened on days 4 and 5, which the flags never saw. Accounts already on the A-book (the institutional group) are left out. The flagged accounts here are the 4 latency-arbitrage and 5 news accounts; linked pairs are a compliance matter, not a routing one.

| Policy for days 4-5 | Accounts on A-book | B-book: minus client P&L | A-book: markup kept | House P&L (USD) |
|---|---|---|---|---|
| All B-book | 0 | -7,597 | 0 | -7,597 |
| All A-book | 273 | 0 | 19,328 | 19,328 |
| A-book the 9 flagged accounts | 9 | -16,276 | 3,018 | -13,258 |
| B-book, flagged accounts quoted 2 spreads wider | 0 | 4,838 | 0 | 4,838 |

In this test, moving the flagged accounts to the A-book made things worse, and the table says why:

| Flag | Accounts | Trades | Client P&L (USD) | Markup if A-booked | Collected if 2 spreads wider |
|---|---|---|---|---|---|
| Latency arbitrage | 4 | 237 | 4,652 | 2,508 | 10,334 |
| News | 5 | 33 | -13,331 | 510 | 2,101 |
| Scalping (watch) | 13 | 1,693 | -12,794 | 6,543 | |
| Not flagged | 249 | 4,441 | 29,361 | 9,751 | |

- The four latency-arbitrage accounts made 4,652 again. Passing them to an LP is worth 7,160 to the house (the loss avoided plus the markup).
- The five news accounts lost 13,331 over two releases, 16,133 of it one account on the wrong side of Friday's number. They are right 70% of the time by construction, so over many releases they win; over two, the B-book kept a loss that the A-book would have given away. Thirty-three trades cannot price a news rule either way, and that is the finding: the flag describes behaviour correctly and two days of P&L still cannot say what it is worth.
- Quoting the same nine accounts 2 normal spreads wider, on the same trades, collects 12,435 and keeps them on the B-book. The latency-arbitrage edge is 2.2 spreads at one second, so this is about the width that removes it.

What the numbers leave out: they assume the clients would have traded the same way at a wider spread (they would trade less, or leave) and that an LP would have filled them at the same prices (one with last look would reject part of the latency-arbitrage flow). The unflagged accounts made 29,361 in these two days, which is why the all-A-book row looks best; two days of a random-walk market decide that row, not the flags. `sql/13_routing_whatif.sql` is the query.

Overflow hedges: when a symbol's house position passes its limit, the bridge hedges it back to 80% of the limit at the best-priced LP. When the clients' position shrinks and the hedge has pushed the house more than 20% of the limit the other way, the hedge is cut. The week has 27 hedge orders (8 rejected by LP3 and retried elsewhere) and the hedges made 8,794 USD; `sql/14_hedges.sql` lists them.

## Investigating one deal

`desklab investigate --deal N` answers a dispute or a complaint from one query (`sql/15_deal.sql`): what was requested and when, how it was routed and filled, the client feed and each LP at that moment, and whether the fill was on the market. It ends with a reply for the client.

A normal B-book fill on gold:

```text
Deal 9478  (order 9480, account 10111, group retail)
  sell 0.07 lots XAUUSD, entry in, reason client
  requested  2026-12-01 10:21:53.643  at 4032.47
  filled     2026-12-01 10:21:53.644  at 4032.47  (1 ms, slippage +0 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   4032.47 / 4032.60
  reference mid at the fill    4032.64   (LP1 4032.64, LP2 4032.73, LP3 4032.41)
  fill against the mid         -0.7 normal spreads (above zero = in the client's favour)
Finding: on-market
  The fill was 0.7 normal spreads from the reference mid, which is the usual spread and markup.
Reply to the client
  Your market order to sell 0.07 lots of XAUUSD was received at 10:21:53.643 UTC and filled 1 ms later at 4032.47. At that moment our quote was 4032.47 / 4032.60, so you were filled at the price you asked for. The fill is consistent with the market at the time, so the trade stands.
```

A fill on a stale quote. Gold fell 3 USD; LP3 had stopped updating, its old bid was the best bid, and the client feed followed it:

```text
Deal 30667  (order 30695, account 10261, group retail)
  sell 1.98 lots XAUUSD, entry in, reason client
  requested  2026-12-04 08:51:05.893  at 4056.72
  filled     2026-12-04 08:51:05.896  at 4056.72  (3 ms, slippage +0 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   4056.72 / 4056.83
  reference mid at the fill    4055.18   (LP1 4055.18, LP2 4055.19, LP3 4058.38)
  fill against the mid         +6.14 normal spreads (above zero = in the client's favour)
Finding: off-market, in the client's favour
  The fill was 6.14 normal spreads better than the reference mid: the client dealt on a price that was behind the market (LP3 was 12.8 spreads away).
Reply to the client
  Your market order to sell 1.98 lots of XAUUSD was received at 08:51:05.893 UTC and filled 3 ms later at 4056.72. At that moment our quote was 4056.72 / 4056.83, so you were filled at the price you asked for. The trade stands.
Desk action
  Check the account for latency arbitrage (check 05) and the LP's feed (check 08).
```

![Quotes around deal 30667](docs/img/deal_30667.png)

The complaint a gold desk hears most: "my stop-loss was at 4062.62 and you filled me at 4072.91". The stop was hit by the first tick of Friday's release, which was already 10 USD through the level:

```text
Deal 32711  (order 32746, account 10030, group retail)
  buy 0.08 lots XAUUSD, entry out, reason sl
  requested  2026-12-04 13:30:00.113  at 4062.62
  filled     2026-12-04 13:30:00.116  at 4072.91  (3 ms, slippage +102.9 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   4071.81 / 4072.91
  reference mid at the fill    4072.34   (LP1 4072.02, LP2 4072.39, LP3 4072.34)
  fill against the mid         -2.28 normal spreads (above zero = in the client's favour)
Finding: on-market
  The fill was 2.28 normal spreads from the reference mid, which is the usual spread and markup.
Reply to the client
  Your stop loss to buy 0.08 lots of XAUUSD was triggered at 13:30:00.113 UTC and filled 3 ms later at 4072.91. At that moment our quote was 4071.81 / 4072.91. A stop loss becomes a market order when its level (4062.62) is reached, and is filled at the next available price, which was 102.9 pips worse than the level. The fill is consistent with the market at the time, so the trade stands.
```

A stop-out. The account was the short side of a linked pair, with 2.77 lots on a 3,000 USD balance:

```text
Deal 10764  (order 10766, account 10280, group retail)
  buy 2.77 lots XAUUSD, entry out, reason so
  requested  2026-12-01 13:30:01.000  at 4074.09
  filled     2026-12-01 13:30:01.001  at 4074.09  (1 ms, slippage +0 pips)
  route      B-book (filled in house at the client feed price)
Market at the time
  client feed at the request   4073.24 / 4074.09
  reference mid at the fill    4073.65   (LP1 4073.78, LP2 4073.63, LP3 4073.65)
  fill against the mid         -1.76 normal spreads (above zero = in the client's favour)
Finding: on-market
  The fill was 1.76 normal spreads from the reference mid, which is the usual spread and markup.
Reply to the client
  Your position of 2.77 lots of XAUUSD was closed by the system at 13:30:01.000 UTC at 4074.09, because your account's margin level had fallen below the stop-out level. At that moment our quote was 4073.24 / 4074.09. When the level is reached, positions are closed at the price then available, the largest loss first. The close is consistent with the market at the time and stands.
```

The finding is by distance from the reference mid, in normal spreads: more than 0.5 on the client's side is a late price; more than 2.5 on the other side is a bad fill that needs correcting; anything between is on-market. A stop that fills beyond its level is on-market if the fill is at the feed price of that moment; the check is the same. For an A-book deal the output also gives the LP, its latency, any LP that rejected the order first, and the slippage.

## Rollover, margin and a gap scenario

**Rollover.** At 22:00 UTC (17:00 New York in winter) every open position is charged or paid swap: points per lot from the symbol table x point x contract size x lots, three nights on the symbol's triple-swap weekday (Wednesday for FX, metals and oil, Friday for the index here). Swap-free accounts are skipped. A test holds 2 lots of EURUSD long at -6.5 points from Monday to the next Monday: -13 USD a night, 1 + 1 + 3 + 1 + 1 = 7 nights, -91 USD.

| Rollover | Nights (FX / index) | Positions | Client swap (USD) |
|---|---|---|---|
| Mon | 1 / 1 | 63 | -94 |
| Tue | 1 / 1 | 80 | -79 |
| Wed | 3 / 1 | 76 | -618 |
| Thu | 1 / 1 | 69 | 104 |
| Fri | 1 / 3 | 47 | -225 |

Over the week 166 accounts were charged a net 912 USD, 557 of it on B-book positions, which the house keeps. `sql/11_swap_check.sql` compares every charge with the symbol table and reports a swap-free account that was charged, a missed triple night, or a wrong amount. It finds none here; the test plants one of each of the first two.

**Margin.** Margin is tiered by position size, as brokers do for gold: the first 5 lots of an account's gold position at 1:500, the next 10 at 1:200, the next 15 at 1:100 and anything above at 1:50, never better than the account's own leverage (`[margin_tiers]` in `config.toml`). The server checks every account once a second. Under 100% it logs a margin call; under 50% it closes positions, largest loss first, until the level is restored; if the account ends below zero the balance is reset and the house takes the loss. An order that the account's equity cannot cover is refused (57 in the week, from 3 accounts).

`sql/10_margin_level.sql` rebuilds equity, margin and margin level for every account at any moment from the deals alone, and a test checks that it agrees with the server at each stop-out. The week has 28 margin calls on 8 accounts and 5 stop-outs (`sql/10c_stop_outs.sql`):

| Time (UTC) | Account | IB | Margin level before | Closed P&L (USD) | Written off (USD) |
|---|---|---|---|---|---|
| Tue 13:30:01 | 10278 | IB-104 | -172% | -4,166 | 2,083 |
| Tue 13:30:01 | 10280 | IB-104 | -163% | -7,570 | 3,798 |
| Thu 13:30:46 | 10042 | IB-102 | 48% | -731 | 0 |
| Thu 17:07:04 | 10195 | IB-101 | 50% | -111 | 0 |
| Fri 13:30:01 | 10282 | IB-104 | -36% | -902 | 134 |

The two ordinary accounts were closed just under 50% with money left, which is the stop-out working. The three linked-pair accounts were closed far below zero: gold jumped past their level inside one second, and no stop-out can close at a price that never traded. The 6,014 USD written off is a line of its own in house P&L (`sql/02_house_pnl.sql`, book `reset`).

`sql/10b_stop_out_distance.sql` answers the question before the event: how far each account's largest symbol has to move, other prices unchanged, to take it to 50%. One minute before Friday's release:

| Account | IB | Symbol | Net lots | Margin level | Move to stop-out | At price |
|---|---|---|---|---|---|---|
| 10282 | IB-104 | XAUUSD | -0.39 | 264% | +0.43% | 4,066.01 |
| 10281 | IB-104 | XAUUSD | +0.39 | 457% | -0.81% | 4,015.72 |
| 10251 | IB-103 | XAUUSD | +1.35 | 496% | -2.23% | 3,958.33 |

The first two rows are a linked pair again, and 10282 was stopped out a minute later.

**Gap scenario.** `sql/16_gap_scenario.sql` moves one symbol by a given percentage with no trading in between. Gold at the end of the week, house short 6.72 lots:

| Gold gap | Price | House P&L (USD) | Accounts under stop-out | Negative equity (USD) |
|---|---|---|---|---|
| -3% | 3,899.39 | +81,043 | 1 | 1,435 |
| none | 4,019.98 | 0 | 0 | 0 |
| +3% | 4,140.58 | -81,043 | 4 | 2,571 |

The house loses 81,043 if gold gaps up, and on top of that 2,571 of client equity is below zero, which a broker that resets negative balances does not collect.

## Alerts, daily report, reconciliation

`desklab build` runs ten alert rules over the week and stores what they raise. Eight are one query each in `sql/alerts/`; two (house loss for the day, newly flagged accounts) call existing checks from `desklab/alerts.py`. Thresholds are in `config.toml`.

| Rule | Raised when | Warning | Breach | Raised in 5 days |
|---|---|---|---|---|
| `exposure` | A symbol's house position passes a share of its limit | 80% | 100% | 7 |
| `house_pnl` | House loss since 00:00, checked hourly | 50k USD | 100k USD | 1 |
| `margin` | The server logs a margin call or a stop-out | margin call | stop-out | 33 |
| `toxic_account` | An account is newly flagged at the end of a day | any | | 20 |
| `feed_fault` | Feed faults for one LP and symbol in an hour | 5 | 10 | 21 |
| `spread_wide` | Client spread above 3x its median, away from news | 10 s | 60 s | 0 |
| `lp_rejects` | Share of orders an LP rejected in an hour (20 orders or more) | 10% | 25% | 2 |
| `lp_latency` | An LP's 95th-percentile latency in an hour | 300 ms | 500 ms | 0 |
| `off_market_fill` | A fill on the client's side of the mid, in normal spreads | 4 | 8 | 59 |
| `large_ticket` | One B-book deal as a share of the symbol's limit | 50% | 100% | 13 |

Every `feed_fault` alert falls in an hour where a fault was planted for that LP and symbol (tested). `spread_wide` raised nothing because in this simulation the spread widens only around scheduled news, which the rule excludes.

`desklab report --date D` writes the day's report from the same checks: house P&L by book, positions and their peak, alerts, flagged accounts, client winners and losers, introducing brokers and linked pairs, stop-outs and the accounts nearest one, LP execution, feed faults and reconciliation. A sample is in [docs/report-2026-12-03.md](docs/report-2026-12-03.md).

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
| `02_house_pnl.sql` | House P&L by symbol and book: realised, floating, markup, commission, negative balances written off |
| `03_account_scorecard.sql` | Per account: trades, P&L, win rate, holding time, swap avoided |
| `03b_account_trades.sql` | One account's trades with edge at the fill and markouts |
| `03c_ib.sql` | Per introducing broker: flow, client P&L, markout, flagged accounts, balances written off |
| `03d_concentration.sql` | Share of the winners' profit taken by the top 1, 5, 10 and 20 accounts |
| `04_markout.sql` | Per account and horizon: mean markout and its t-statistic |
| `04b_markout_shape.sql` | Per account: move before the fill, markout at 1 s, 60 s, 300 s, and whether the edge is speed or information |
| `05_stale_quote.sql` | Per account: share of entries on a stale price |
| `06_news_window.sql` | Per account: share of volume opened around news |
| `07_lp_quality.sql` | Per LP: rejects, latency, slippage and its direction |
| `07b_last_look.sql` | Per LP: reject rate by how the price moved while the order was held |
| `07c_depth.sql` | Per LP and symbol: size shown at the best price against the orders sent |
| `08_feed_quality.sql` | LP feed faults: frozen quotes and off-market prices |
| `08b_spread_by_hour.sql` | Client spread by symbol and hour |
| `09_flags.sql` | One flag per account from checks 03 to 06 and 17 |
| `10_margin_level.sql` | Equity, tiered margin and margin level per account at a given time |
| `10b_stop_out_distance.sql` | How far a symbol has to move to stop each account out |
| `10c_stop_outs.sql` | Stop-outs: level before, positions closed, loss, balance written off |
| `11_swap_check.sql` | Swap charges that disagree with the symbol table |
| `11b_swap_by_day.sql` | Swap by rollover and symbol |
| `12_recon.sql` | A-book deals against LP fills: breaks |
| `13_routing_whatif.sql` | Per account on the test days: client P&L (B-book), markup (A-book), and what a wider spread collects |
| `14_hedges.sql` | The house's hedge orders and the hedge position after each |
| `15_deal.sql` | One deal with its order, route, LP fill and the market at that moment |
| `16_gap_scenario.sql` | House P&L and client negative equity if one symbol gaps |
| `17_linked_accounts.sql` | Pairs of accounts that open opposite positions of the same size within seconds |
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

The chart shows one such episode on gold. The market falls 3.3 USD; LP3 keeps its old price for 3.7 seconds. With LP3's bid above the other LPs' ask the book is crossed, and the client feed quotes the midpoint, about 1.6 USD above the market. A client who sells at the client bid in that window is selling above the market. Deal 30667 above is one of them.

![LP3 freezes while the market moves](docs/img/stale_episode.png)

## Clients, bridge and trade records

| Table | Rows (5 days) | Content |
|---|---|---|
| `accounts` | 292 | Login, group, introducing broker, leverage, balance, swap-free flag, hedging or netting |
| `routing_rules` | 30 | A-book or B-book per group and symbol |
| `orders` | 36,340 | Every order request, filled or rejected, with the requested price, both timestamps and the reason (`client`, `sl`, `tp`, `so` for a stop-out) |
| `deals` | 36,276 | One per filled order: entry `in` / `out` / `inout`, position id, price, profit, route |
| `lp_fills` | 4,290 | Every order sent to an LP (client A-book orders and house hedges): latency, status, quoted and filled price |
| `swaps` | 335 | One row per position per 22:00 rollover it was held through: nights, points, swap in USD. Built by `sql/00_views.sql` |
| `margin_events` | 33 | Margin calls and stop-outs as the server logged them: equity, margin, level, positions closed |
| `balance_ops` | 3 | Negative balances reset to zero after a stop-out |
| `margin_tiers` | 14 | Leverage by asset class and position size |
| `truth_accounts`, `truth_deals` | 292 / 18,170 | The archetype behind each account and each opening deal. Used only for scoring |

Orders, deals and positions follow MetaTrader 5: each filled order produces one deal; a deal opens (`in`), closes (`out`) or reverses (`inout`) a position; the position id is the ticket of the opening order. Hedging accounts hold one position per trade. Netting accounts hold one position per symbol, and an order larger than the opposite position reverses it.

Client archetypes (in `config.toml`, never visible to the checks):

| Archetype | Accounts | What it does |
|---|---|---|
| Retail directional | 200 | Random entries, holds of minutes to days, stop-loss and take-profit |
| Retail active | 45 | The same with more trades and shorter holds; half are netting accounts |
| Scalper | 15 | Follows the last few seconds' move, holds seconds to a minute. Has no information |
| Latency arbitrage | 5 | Watches a faster feed and trades when the client feed is behind it; also places ordinary trades. All five came through IB-103 |
| News trader | 5 | Opens seconds before a release, right about the direction 70% of the time |
| Informed | 3 | Right about the next 5 minutes 75% of the time |
| Swap-free carry | 3 | Swap-free accounts holding the side that normally pays swap |
| Linked hedging pair | 6 | Two accounts under one IB open gold both ways minutes before a release, near full margin |
| Institutional | 10 | Larger tickets, routed to the A-book |

Accounts are spread over four introducing brokers and a direct channel (35% direct). No account is given a profit. Each one reads the same client feed and its orders are filled at the price in force when they arrive, so any edge has to show up in the fills.

The bridge:

- B-book orders are filled in house at the client feed price.
- A-book orders go to the LP showing the best price. Each LP has its own response time, last-look tolerance and slippage policy: LP1 fills at the new price either way, LP2 fills at the quoted price or rejects, LP3 passes on only the moves that hurt the client. After a reject the order is tried once at the next LP.
- Stop-loss and take-profit levels are checked on every tick of the client feed and filled at that tick's price, so a level jumped by a release is filled beyond it.
- Margin is checked once a second, as described under "Margin" above.
- After each B-book fill the house compares its net position in the symbol with the limit and hedges the excess at an LP. When the clients' position shrinks, the hedge is cut back.

## Limits

- Nothing here connects to a real platform: no MT5 server or Manager API, no bridge, no FIX session. The tables follow MT5's order, deal and position model; the bridge is a simulation of the steps a real one takes.
- Symbols move independently of each other apart from the shared news times.
- LPs show one price and one size each (top of book only), and order size does not affect the fill: check 07c counts the orders larger than the size shown, but they are filled in full at one price.
- Prices run 24 hours a day for five days with no session breaks.
- Margin is checked once a second, not on every tick, and a stopped-out account (and its linked partner) stops trading for the rest of the week. The server's equity leaves out swaps; the SQL check includes them, so the two can differ by a few dollars.
- Swaps are computed after the simulation (`swaps` table) and are in account equity, but not in the house P&L of check 02 or in `deals.swap`. Margin counts both legs of a hedged pair, and open positions are valued at the mid.
- The linked-account rule needs both accounts at this broker. A pair hedged across two brokers shows only one side here.
- The "wider spread" policy in the routing what-if charges the extra spread on the trades as they happened. Clients quoted a wider spread would trade less.
- Alerts are computed after the fact over stored data. An alert that depends on a level (exposure, house loss) is raised each time the level is passed, so a position hovering at 80% raises several.
- The flag thresholds were set before looking at the results, with one change afterwards: the news rule first required a positive markout and missed two news accounts that had not made money yet. It now looks only at where the volume is.
- Detection is scored against behaviour I generated. The rules would need recalibrating on real flow.
