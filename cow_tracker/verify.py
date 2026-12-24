"""Compares stored events with the chain."""

import logging
import time
from dataclasses import dataclass

from .chain import Chain, Events
from .config import Config
from .db import Database
from .ingest import new_tokens, read_ranges

log = logging.getLogger(__name__)


@dataclass
class Result:
    checked: int = 0  # events on the chain
    missing: int = 0  # on the chain but not stored
    unexpected: int = 0  # stored but not on the chain, e.g. after a deep reorg
    different: int = 0  # stored with other values
    repaired: int = 0

    @property
    def ok(self) -> bool:
        return self.missing == self.repaired and not self.unexpected and not self.different


def verify(
    chain: Chain, db: Database, config: Config, repair: bool = False, sleep=time.sleep
) -> Result:
    """Check every collected block. Repair only adds missing rows.

    Rows are never changed or deleted: a node that wrongly returns nothing would
    otherwise wipe good data.
    """
    result = Result()
    covered = db.covered_blocks()
    if covered is None:
        return result
    for first, last, events in read_ranges(chain, *covered, config.chunk_size, sleep):
        stored = db.events(first, last)
        missing = Events()
        for kind in ("trades", "settlements"):
            on_chain = {(e.tx_hash, e.log_index): e for e in getattr(events, kind)}
            in_db = {(e.tx_hash, e.log_index): e for e in getattr(stored, kind)}
            absent = [event for key, event in on_chain.items() if key not in in_db]
            unexpected = in_db.keys() - on_chain.keys()
            different = {k for k in on_chain.keys() & in_db.keys() if on_chain[k] != in_db[k]}
            setattr(missing, kind, absent)
            result.checked += len(on_chain)
            result.missing += len(absent)
            result.unexpected += len(unexpected)
            result.different += len(different)
            if absent:
                log.warning("blocks %d-%d: %d %s missing", first, last, len(absent), kind)
            for problem, keys in (("not on chain", unexpected), ("differs", different)):
                for tx_hash, log_index in sorted(keys):
                    log.warning("%s %s log %d: %s", kind, tx_hash, log_index, problem)
        if repair and (missing.trades or missing.settlements):
            db.add(missing, new_tokens(chain, db, missing.trades))
            result.repaired += len(missing.trades) + len(missing.settlements)
    return result
