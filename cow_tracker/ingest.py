"""Copies trades from the chain into the database, one block range at a time."""

import logging
import time

from .chain import Chain, Token, Trade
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


def sync(chain: Chain, db: Database, config: Config, sleep=time.sleep) -> int:
    """Ingest everything up to the safe head. Returns the number of new trades."""
    # Blocks near the head can still be reorganised away, so stay behind it.
    safe_head = chain.head() - config.confirmations
    block = next_block(db, config, safe_head)
    size = config.chunk_size
    failures = total = 0

    while block <= safe_head:
        last = min(block + size - 1, safe_head)
        try:
            trades = chain.trades(block, last)
        except Exception as error:
            # Providers report "range too large" and rate limits in many different
            # ways. A smaller range after a pause handles both.
            failures += 1
            if failures >= MAX_FAILURES:
                raise
            size = max(1, size // 2)
            log.warning("blocks %d-%d failed (%s); retrying with %d", block, last, error, size)
            sleep(min(2**failures, 60))
            continue

        new = db.save(trades, new_tokens(chain, db, trades), last)
        total += new
        log.info("blocks %d-%d: %d trades, %d new", block, last, len(trades), new)
        block = last + 1
        failures = 0
        size = min(size * 2, config.chunk_size)
    return total


def follow(chain: Chain, db: Database, config: Config) -> None:
    while True:
        sync(chain, db, config)
        time.sleep(config.poll_seconds)
