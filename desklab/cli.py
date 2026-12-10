import argparse
import time
from pathlib import Path

import pandas as pd

from . import build, charts, config, db, detect


def cmd_build(args):
    cfg = config.load(args.config)
    if args.days:
        cfg["sim"]["days"] = args.days
    t0 = time.perf_counter()
    build.build_market(cfg, args.data)
    build.build_flow(cfg, args.data)
    counts = db.load(args.data, args.db)
    for table, rows in counts.items():
        print(f"{table:<14}{rows:>12,}")
    print(f"built {cfg['sim']['days']} day(s) in {time.perf_counter() - t0:.1f} s -> {args.db}")


def train_window(cfg):
    """The detection period: the first [detect] train_days of the data."""
    start = pd.Timestamp(cfg["sim"]["start"])
    return start, start + pd.Timedelta(days=cfg["detect"]["train_days"])


def cmd_sql(args):
    with db.connect(args.db) as con:
        first, last = db.period(con)
        params = {"as_of": args.as_of or last, "from_ts": args.from_ts or first, "to_ts": args.to_ts or last}
        print(db.run(con, args.name, **params).head(args.rows).to_string(index=False))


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


def cmd_charts(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = config.load(args.config)
    start, end = train_window(cfg)
    with db.connect(args.db) as con:
        flagged = detect.flags(con, cfg, start, end)
        figures = {
            "stale_episode": charts.stale_episode(con),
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
    p.add_argument("--rows", type=int, default=40, help="rows to print")
    p.set_defaults(func=cmd_sql)

    p = sub.add_parser("detect", help="flag accounts from the first days of trading")
    p.add_argument("--score", action="store_true", help="compare the flags with the planted labels")
    p.add_argument("--from-ts")
    p.add_argument("--to-ts")
    p.set_defaults(func=cmd_detect)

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
