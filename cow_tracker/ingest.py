"""Copies trades from the chain into the database, one block range at a time."""

import logging
import time
from collections.abc import Iterator

from .chain import Chain, Events, Token, Trade
from .config import Config
from .db import Database

log = logging.getLogger(__name__)

MAX_FAILURES = 8


def next_block(db: Database, config: Config, safe_head: int) -> int:
    """Where to continue: after the checkpoint, or at the configured start."""
    checkpoint = db.checkpoint()
    if checkpoint is not None:
        return checkpoint + 1
    if config.start_block is not None:
        return config.start_block
    return max(0, safe_head - config.lookback_blocks + 1)


def new_tokens(chain: Chain, db: Database, trades: list[Trade]) -> list[Token]:
    """Look up tokens seen for the first time.

    Symbols are only labels, so a failed lookup does not hold back the trades. It
    is tried again the next time one of the tokens is traded.
    """
    used = {t.sell_token for t in trades} | {t.buy_token for t in trades}
    missing = sorted(db.missing_tokens(used))
    if not missing:
        return []
    try:
        return chain.tokens(missing)
    except Exception as error:
        log.warning("could not read metadata of %d tokens: %s", len(missing), error)
        return []


def read_ranges(
    chain: Chain, first: int, last: int, max_size: int, sleep=time.sleep
) -> Iterator[tuple[int, int, Events]]:
    """Read a block span in ranges, yielding (first, last, events) for each."""
    size = max_size
    failures = 0
    while first <= last:
        end = min(first + size - 1, last)
        try:
            events = chain.events(first, end)
        except Exception as error:
            # Providers report "range too large" and rate limits in many different
            # ways. A smaller range after a pause handles both.
            failures += 1
            if failures >= MAX_FAILURES:
                raise
            size = max(1, size // 2)
            log.warning("blocks %d-%d failed (%s); retrying with %d", first, end, error, size)
            sleep(min(2**failures, 60))
            continue
        yield first, end, events
        first = end + 1
        failures = 0
        size = min(size * 2, max_size)


def sync(chain: Chain, db: Database, config: Config, sleep=time.sleep) -> int:
    """Ingest everything up to the safe head. Returns the number of new trades."""
    # Blocks near the head can still be reorganised away, so stay behind it.
    safe_head = chain.head() - config.confirmations
    start = next_block(db, config, safe_head)
    total = 0
    for first, last, events in read_ranges(chain, start, safe_head, config.chunk_size, sleep):
        new = db.save(events, new_tokens(chain, db, events.trades), first, last)
        total += new
        log.info("blocks %d-%d: %d trades, %d new", first, last, len(events.trades), new)
    return total


def follow(chain: Chain, db: Database, config: Config) -> None:
    while True:
        sync(chain, db, config)
        time.sleep(config.poll_seconds)
