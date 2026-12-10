import argparse
import time
from pathlib import Path

import pandas as pd

from . import alerts, build, charts, config, db, detect, investigate, report


def cmd_build(args):
    cfg = config.load(args.config)
    if args.days:
        cfg["sim"]["days"] = args.days
    t0 = time.perf_counter()
    build.build_market(cfg, args.data)
    build.build_flow(cfg, args.data)
    counts = db.load(args.data, args.db)
    counts["alerts"] = alerts.store(cfg, args.db)
    for table, rows in counts.items():
        print(f"{table:<14}{rows:>12,}")
    print(f"built {cfg['sim']['days']} day(s) in {time.perf_counter() - t0:.1f} s -> {args.db}")


def train_window(cfg):
    """The detection period: the first [detect] train_days of the data."""
    start = pd.Timestamp(cfg["sim"]["start"])
    return start, start + pd.Timedelta(days=cfg["detect"]["train_days"])


def cmd_sql(args):
    cfg = config.load(args.config)
    with db.connect(args.db) as con:
        first, last = db.period(con)
        params = {"as_of": args.as_of or last, "from_ts": args.from_ts or first, "to_ts": args.to_ts or last,
                  "symbol": args.symbol, "gap_pct": args.gap_pct, **cfg["margin"], **cfg["flags"], **cfg["routing"]}
        if "flagged" in db.sql_text(args.name):
            # checks 03c and 13 read the flags of the same period
            flagged = detect.flags(con, cfg, params["from_ts"], params["to_ts"])
            out = detect.with_flags(con, flagged, args.name, **params)
        else:
            out = db.run(con, args.name, **params)
        print(out.head(args.rows).to_string(index=False))


def cmd_detect(args):
    cfg = config.load(args.config)
    with db.connect(args.db) as con:
        start, end = train_window(cfg)
        flagged = detect.flags(con, cfg, args.from_ts or start, args.to_ts or end)
        print(f"flags from trades opened {args.from_ts or start} to {args.to_ts or end}\n")
        print(flagged[flagged["flag"] != "none"].to_string(index=False))
        if args.score:
            matrix, summary = detect.score(con, flagged)
            print("\nplanted archetype (rows) against flag (columns)\n")
            print(matrix.to_string())
            print()
            print(summary.to_string(index=False, float_format="%.2f"))
            feed = detect.score_feed(con, args.from_ts or start, args.to_ts or end)
            print(
                f"\nLP feed faults (check 08): found {feed['found']} of {feed['labelled']} labelled, "
                f"precision {feed['precision']:.2f}, recall {feed['recall']:.2f}, by LP {feed['found_by_lp']}"
            )


def cmd_routing(args):
    cfg = config.load(args.config)
    train = train_window(cfg)
    test = (train[1], pd.Timestamp(cfg["sim"]["start"]) + pd.Timedelta(days=cfg["sim"]["days"]))
    with db.connect(args.db) as con:
        accounts, by_flag, policies = detect.routing(con, cfg, train, test)
    print(f"flags from {train[0]:%a %d %b} to {train[1]:%a %d %b}; trades opened from {test[0]:%a %d %b} to {test[1]:%a %d %b}\n")
    print(policies.to_string(index=False, float_format="{:,.0f}".format))
    print()
    print(by_flag.to_string(index=False, float_format="{:,.0f}".format))


def cmd_investigate(args):
    with db.connect(args.db) as con:
        f = investigate.facts(con, args.deal)
        print(investigate.render(f))
        if args.chart:
            fig = charts.deal_window(con, f)
            fig.update_layout(margin=dict(l=80, r=30, b=70))
            fig.write_image(args.chart, scale=2)
            print(f"\nchart written to {args.chart}")


def cmd_alerts(args):
    with db.connect(args.db) as con:
        where = "WHERE ts >= ?::DATE AND ts < ?::DATE + 1" if args.date else ""
        found = con.execute(f"SELECT * FROM alerts {where} ORDER BY ts", [args.date] * 2 if args.date else []).df()
    print(found.groupby(["rule", "severity"]).size().unstack(fill_value=0).to_string())
    print()
    print(found.tail(args.rows).to_string(index=False))


def cmd_report(args):
    cfg = config.load(args.config)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with db.connect(args.db) as con:
        text = report.build(con, cfg, args.date)
    path = out / f"report-{args.date}.md"
    path.write_text(text)
    print(f"report written to {path}")


def cmd_charts(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = config.load(args.config)
    start, end = train_window(cfg)
    with db.connect(args.db) as con:
        flagged = detect.flags(con, cfg, start, end)
        figures = {
            "stale_episode": charts.stale_episode(con, "XAUUSD"),
            "markout_curves": charts.markout_curves(con, flagged, start, end),
        }
    for name, fig in figures.items():
        # a static image needs fixed room for the axis labels
        fig.update_layout(margin=dict(l=80, r=30, b=70))
        fig.write_image(out / f"{name}.png", scale=2)
    print(f"charts written to {out}")


def main():
    parser = argparse.ArgumentParser(
        prog="desklab",
        description="Simulate a broker's LP feeds, client feed, MT5-style deals and "
        "bridge routing, then run the dealing desk's checks as SQL.",
    )
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--data", default="data", help="folder for parquet files")
    parser.add_argument("--db", default="desk.duckdb")
    sub = parser.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("build", help="run the simulation and load it into DuckDB")
    p.add_argument("--days", type=int, help="override sim.days (1 is enough while developing)")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("sql", help="run one check from sql/, e.g. desklab sql 01")
    p.add_argument("name", help="file name without .sql, or just its number")
    p.add_argument("--as-of", help="for snapshot checks; default is the end of the data")
    p.add_argument("--from-ts", help="for period checks; default is the start of the data")
    p.add_argument("--to-ts", help="for period checks; default is the end of the data")
    p.add_argument("--symbol", default="XAUUSD", help="for the gap scenario (check 16)")
    p.add_argument("--gap-pct", type=float, default=3.0, help="for the gap scenario: size of the move in percent")
    p.add_argument("--rows", type=int, default=40, help="rows to print")
    p.set_defaults(func=cmd_sql)

    p = sub.add_parser("detect", help="flag accounts from the first days of trading")
    p.add_argument("--score", action="store_true", help="compare the flags with the planted labels")
    p.add_argument("--from-ts")
    p.add_argument("--to-ts")
    p.set_defaults(func=cmd_detect)

    p = sub.add_parser("routing", help="A/B routing what-if: flag on the first days, measure on the rest")
    p.set_defaults(func=cmd_routing)

    p = sub.add_parser("investigate", help="look into one deal for a dispute or complaint")
    p.add_argument("--deal", type=int, required=True, help="deal ticket")
    p.add_argument("--chart", help="also write the quotes around the deal to this PNG")
    p.set_defaults(func=cmd_investigate)

    p = sub.add_parser("alerts", help="show the alerts stored by build")
    p.add_argument("--date", help="one day, e.g. 2026-12-03; default is every day")
    p.add_argument("--rows", type=int, default=30, help="latest alerts to print")
    p.set_defaults(func=cmd_alerts)

    p = sub.add_parser("report", help="write the daily desk report as Markdown")
    p.add_argument("--date", required=True, help="the day, e.g. 2026-12-03")
    p.add_argument("--out", default="reports")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("charts", help="write the README charts as PNG")
    p.add_argument("--out", default="docs/img")
    p.set_defaults(func=cmd_charts)

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
    else:
        args.func(args)


if __name__ == "__main__":
    main()
