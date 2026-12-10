import argparse


def main():
    parser = argparse.ArgumentParser(
        prog="desklab",
        description="Simulate a broker's LP feeds, client feed, MT5-style deals and "
        "bridge routing, then run the dealing desk's checks as SQL.",
    )
    # each milestone registers its command here (build, sql, detect, report, investigate)
    parser.add_subparsers(dest="command", metavar="command")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()


if __name__ == "__main__":
    main()
