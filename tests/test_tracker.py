"""Database tests need TEST_DATABASE_URL; each run uses its own temporary schema."""

import os
import uuid
from dataclasses import replace
from datetime import datetime, timezone

import psycopg
import pytest

from cow_tracker.chain import Token, Trade, decode_symbol
from cow_tracker.config import Config
from cow_tracker.db import Database
from cow_tracker.ingest import MAX_FAILURES, sync

CONFIG = Config("", "", 1, 1000, 10, 5, 1)


def trade(block, index=0, owner="0xa", sell="0x1", buy="0x2", when=None):
    when = when or datetime(2026, 1, 1, tzinfo=timezone.utc)
    return Trade(f"0x{block}", index, block, when, owner, sell, buy, 2**256 - 1, 1, 0, "0x")


class FakeChain:
    def __init__(self, trades, head, max_range=1000):
        self.all, self._head, self.max_range = trades, head, max_range
        self.calls = []
        self.tokens_fail = False

    def head(self):
        return self._head

    def trades(self, first, last):
        self.calls.append((first, last))
        if last - first + 1 > self.max_range:
            raise ValueError("range too large")
        return [t for t in self.all if first <= t.block_number <= last]

    def tokens(self, addresses):
        if self.tokens_fail:
            raise ValueError("rate limited")
        return [Token(address, f"T{address[-1]}", 18) for address in addresses]


@pytest.fixture
def db():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    schema = f"test_{uuid.uuid4().hex}"
    database = Database(url)
    database.conn.execute(f"CREATE SCHEMA {schema}")
    database.conn.execute(f"SET search_path TO {schema}")
    database.create_schema()
    yield database
    database.conn.execute(f"DROP SCHEMA {schema} CASCADE")
    database.close()


def count(db):
    return db.conn.execute("SELECT count(*) FROM trades").fetchone()[0]


def test_decode_symbol():
    dynamic = (32).to_bytes(32, "big") + (4).to_bytes(32, "big") + b"USDC".ljust(32, b"\0")
    assert decode_symbol(dynamic) == "USDC"
    assert decode_symbol(b"MKR".ljust(32, b"\0")) == "MKR"
    assert decode_symbol(b"") is None


def test_sync_stops_at_safe_head_and_resumes(db):
    trades = [trade(b, i) for b in range(1, 41) for i in range(2)]
    assert sync(FakeChain(trades, head=30), db, CONFIG) == 50
    assert db.checkpoint() == 25
    chain = FakeChain(trades, head=45)
    assert sync(chain, db, CONFIG) == 30
    assert chain.calls[0][0] == 26
    assert db.checkpoint() == 40


def test_replaying_blocks_adds_nothing(db):
    chain = FakeChain([trade(b) for b in range(1, 21)], head=25)
    assert sync(chain, db, CONFIG) == 20
    db.conn.execute("DELETE FROM checkpoints")
    assert sync(chain, db, CONFIG) == 0
    assert count(db) == 20


def test_failed_save_keeps_trades_and_checkpoint_together(db):
    db.save([trade(1)], [], 1)
    with pytest.raises(psycopg.Error):
        db.save([trade(2), replace(trade(3), owner=None)], [], 3)
    assert (count(db), db.checkpoint()) == (1, 1)


def test_range_shrinks_when_provider_refuses(db):
    chain = FakeChain([trade(b) for b in range(1, 21)], head=25, max_range=3)
    assert sync(chain, db, CONFIG, sleep=lambda _: None) == 20
    assert db.checkpoint() == 20


def test_persistent_failure_is_raised(db):
    chain = FakeChain([], head=25, max_range=0)
    with pytest.raises(ValueError):
        sync(chain, db, CONFIG, sleep=lambda _: None)
    assert len(chain.calls) == MAX_FAILURES
    assert db.checkpoint() is None


def test_failed_token_lookup_does_not_block_trades(db):
    chain = FakeChain([trade(1), trade(11)], head=16)
    chain.tokens_fail = True
    assert sync(chain, db, CONFIG) == 2
    assert db.missing_tokens({"0x1", "0x2"}) == {"0x1", "0x2"}
    chain.tokens_fail = False
    chain.all.append(trade(12))
    chain._head = 17
    assert sync(chain, db, CONFIG) == 1
    assert db.missing_tokens({"0x1", "0x2"}) == set()


def test_reports(db):
    late = datetime(2026, 1, 1, 23, 59, tzinfo=timezone.utc)
    early = datetime(2026, 1, 2, 0, 1, tzinfo=timezone.utc)
    db.conn.execute("SET timezone TO 'Asia/Kolkata'")  # Days must stay UTC.
    db.save(
        [
            trade(1, 0, "0xa", "0x1", "0x2", late),
            trade(1, 1, "0xa", "0x2", "0x1", late),
            trade(2, 0, "0xb", "0x1", "0x3", early),
        ],
        [Token("0x1", "WETH", 18), Token("0x2", "USDC", 6)],
        2,
    )
    daily = db.report("daily", 10)[1]
    assert [(str(r[0]), *r[1:]) for r in daily] == [("2026-01-02", 1, 1, 1), ("2026-01-01", 2, 1, 1)]
    pairs = db.report("pairs", 10)[1]
    assert [r[:3] for r in pairs] == [("WETH / USDC", 2, 1), ("WETH / 0x3", 1, 1)]
    wallets = db.report("wallets", 1)[1]
    assert wallets == [("0xa", 2, 1, "2026-01-01 23:59")]
