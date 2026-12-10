import argparse
import time
from pathlib import Path

from . import build, charts, config, db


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


def cmd_charts(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with db.connect(args.db) as con:
        charts.stale_episode(con).write_image(out / "stale_episode.png", scale=2)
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
