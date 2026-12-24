"""Command line: `python -m cow_tracker ingest|report|verify`."""

import argparse
import logging
import sys

from .chain import Chain
from .config import Config
from .db import Database
from .ingest import follow, sync
from .verify import verify


def format_table(headers: list[str], rows: list[tuple]) -> str:
    cells = [headers] + [["" if v is None else str(v) for v in row] for row in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in cells]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="cow_tracker")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="copy trades into PostgreSQL")
    ingest.add_argument("--once", action="store_true", help="stop after catching up")
    report = commands.add_parser("report", help="print a report")
    report.add_argument("name", choices=["daily", "pairs", "wallets", "solvers"])
    report.add_argument("--limit", type=int, default=10)
    check = commands.add_parser("verify", help="compare stored events with the chain")
    check.add_argument("--repair", action="store_true", help="add missing events")
    check.add_argument("--rpc-url", help="check against a different node than RPC_URL")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Config.from_env()
    db = Database(config.database_url)
    try:
        db.create_schema()
        if args.command == "report":
            print(format_table(*db.report(args.name, args.limit)))
            return
        if args.command == "verify":
            result = verify(Chain(args.rpc_url or config.rpc_url), db, config, args.repair)
            print(
                f"{result.checked} events on chain: {result.missing} missing"
                f" ({result.repaired} repaired), {result.unexpected} not on chain,"
                f" {result.different} different"
            )
            sys.exit(0 if result.ok else 1)
        if not db.lock_ingest():
            sys.exit("Another ingester is already running against this database.")
        chain = Chain(config.rpc_url)
        if args.once:
            print(f"{sync(chain, db, config)} new trades")
        else:
            follow(chain, db, config)
    except KeyboardInterrupt:
        pass
    finally:
        db.close()
