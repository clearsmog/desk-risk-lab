# desk-risk-lab

A small simulated FX/CFD broker for practising dealing-desk risk monitoring: three liquidity-provider feeds, an aggregated client feed with markup, MT5-style orders and deals, and a bridge that routes each order to the A-book or the B-book. The desk's checks (exposure, markouts, stale quotes, LP execution quality) are SQL files run on DuckDB.

Personal project. All data is synthetic.

Status: scaffold only. Findings, charts and limits are added as each part is built.

## Run

```
uv sync
uv run desklab --help
uv run pytest -q
```
