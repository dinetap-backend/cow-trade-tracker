"""Command line: `python -m cow_tracker ingest|report|verify|audit|settlement`."""

import argparse
import logging
import re
import sys

from .auctions import fetch_all
from .chain import NATIVE_ETH, WETH, Chain
from .config import Config
from .db import Database
from .ingest import follow, sync
from .inspect import describe
from .table import format_table
from .verify import verify


def show_settlement(chain: Chain, tx_hash: str) -> str:
    if not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash):
        sys.exit("Expected a transaction hash: 0x followed by 64 hex digits.")
    events = chain.transaction(tx_hash)
    if events is None:
        sys.exit("The node does not know this transaction.")
    if not events.settlements:
        sys.exit("This transaction is not a CoW Protocol settlement.")
    used = {t.sell_token for t in events.trades} | {t.buy_token for t in events.trades}
    if NATIVE_ETH in used:
        used.add(WETH)
    return describe(events, {token.address: token for token in chain.tokens(sorted(used))})


def audit(db: Database, fetch_limit: int) -> str:
    wanted = db.settlements_without_bid(fetch_limit)
    found = 0
    for bid, promised in fetch_all(wanted):
        db.save_bid(bid, promised)
        found += 1
    headers, rows = db.report("audit", 1000)
    summary = (
        f"fetched {found} of {len(wanted)} auctions; {db.bid_count()} settlements"
        f" compared, {len(rows)} differences"
    )
    return f"{format_table(headers, rows)}\n\n{summary}" if rows else summary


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
    auctions = commands.add_parser("audit", help="compare settlements with winning bids")
    auctions.add_argument("--fetch", type=int, default=200, help="most auctions to download")
    settlement = commands.add_parser("settlement", help="explain one settlement")
    settlement.add_argument("tx_hash")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = Config.from_env()
    if args.command == "settlement":  # Reads the chain only, so it needs no database.
        print(show_settlement(Chain(config.rpc_url), args.tx_hash))
        return
    db = Database(config.database_url)
    try:
        db.create_schema()
        if args.command == "report":
            print(format_table(*db.report(args.name, args.limit)))
            return
        if args.command == "audit":
            print(audit(db, args.fetch))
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
