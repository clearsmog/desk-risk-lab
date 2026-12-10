# desk-risk-lab

A small simulated FX/CFD broker for practising dealing-desk risk monitoring: three liquidity-provider feeds, an aggregated client feed with markup, MT5-style orders and deals, and a bridge that routes each order to the A-book or the B-book. The desk's checks (exposure, markouts, stale quotes, LP execution quality) are SQL files run on DuckDB.

Personal project. All data is synthetic, and every parameter in `config.toml` is an assumption.

Status: market data is built (LP quotes, client feed, news, labelled feed faults). Clients, the bridge and the checks come next.

## Run

```
uv sync
uv run desklab build      # 5 simulated days, about 10 million rows, a few seconds
uv run desklab charts     # writes docs/img/*.png
uv run pytest -q
```

## Market data

| Table | Rows (5 days) | Content |
|---|---|---|
| `lp_quotes` | 6.5 million | Bid, ask and size from LP1, LP2, LP3 for six symbols |
| `ticks` | 3.9 million | The client feed: best bid and ask across LPs plus markup |
| `news_events` | 2 | Scheduled releases (synthetic calendar) |
| `symbols` | 6 | MT5-style symbol specification |
| `truth_feed` | 2,117 | Where the slow LP froze or sent an off-market price. The checks never read this table; it exists to score them |

How it is generated:

1. One true mid price per symbol moves at random moments, more often in busy hours, with a jump and a burst of volatility at each news release.
2. Each LP quotes around that mid with its own spread and delay (5, 20 and 80 ms). LPs widen around news.
3. LP3 sometimes stops updating for 0.5 to 3 seconds, most often just as the market jumps.
4. The client feed takes the best bid and best ask across the three LPs and does not check how old each quote is. A frozen LP3 quote therefore stays in the feed as long as it is the best price.

The chart shows one such episode at a news release. The market falls 14 pips; LP3 keeps its old price for 2.5 seconds, and the client feed sits about 7 pips above the other two LPs for that time. A client who sells at the client bid in that window is selling above the market.

![LP3 freezes while the market moves](docs/img/stale_episode.png)

## Limits

- Symbols move independently of each other apart from the shared news times.
- LPs show one price and one size each (top of book only).
- Prices run 24 hours a day for five days with no session breaks.
