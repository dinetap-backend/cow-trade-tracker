"""Database tests need TEST_DATABASE_URL; each run uses its own temporary schema."""

import os
import uuid
from dataclasses import replace
from datetime import datetime, timezone

import psycopg
import pytest
import requests

from cow_tracker.auctions import ATTEMPTS, Bid, PromisedTrade, fetch_all, parse
from cow_tracker.chain import NATIVE_ETH, WETH, Events, Settlement, Token, Trade, decode_symbol
from cow_tracker.config import Config
from cow_tracker.db import Database
from cow_tracker.ingest import MAX_FAILURES, sync
from cow_tracker.inspect import count_opposite, describe, net_flows
from cow_tracker.verify import verify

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

    def events(self, first, last):
        self.calls.append((first, last))
        if last - first + 1 > self.max_range:
            raise ValueError("range too large")
        trades = [t for t in self.all if first <= t.block_number <= last]
        settled = {t.tx_hash: t.block_number for t in trades}
        return Events(trades, [Settlement(tx, 99, b, "0xs") for tx, b in settled.items()])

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
    db.save(Events([trade(1)]), [], 1, 1)
    with pytest.raises(psycopg.Error):
        db.save(Events([trade(2), replace(trade(3), owner=None)]), [], 2, 3)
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
        Events(
            [
                trade(1, 0, "0xa", "0x1", "0x2", late),
                trade(1, 2, "0xa", "0x2", "0x1", late),
                trade(2, 0, "0xb", "0x1", "0x3", early),
            ],
            # Block 1 holds one transaction with two settlements.
            [
                Settlement("0x1", 1, 1, "0xs1"),
                Settlement("0x1", 3, 1, "0xs2"),
                Settlement("0x2", 1, 2, "0xs2"),
            ],
        ),
        [Token("0x1", "WETH", 18), Token("0x2", "USDC", 6)],
        1,
        2,
    )
    daily = db.report("daily", 10)[1]
    assert [(str(r[0]), *r[1:]) for r in daily] == [("2026-01-02", 1, 1, 1), ("2026-01-01", 2, 1, 1)]
    pairs = db.report("pairs", 10)[1]
    assert [r[:3] for r in pairs] == [("WETH / USDC", 2, 1), ("WETH / 0x3", 1, 1)]
    wallets = db.report("wallets", 1)[1]
    assert wallets == [("0xa", 2, 1, "2026-01-01 23:59")]
    solvers = db.report("solvers", 10)[1]
    assert [(s, n, t, float(p)) for s, n, t, p in solvers] == [("0xs2", 2, 2, 66.7), ("0xs1", 1, 1, 33.3)]


def test_verify_finds_every_kind_of_problem_and_repairs_missing(db):
    chain = FakeChain([trade(b) for b in range(1, 21)], head=25)
    sync(chain, db, CONFIG)
    assert verify(chain, db, CONFIG).ok

    db.conn.execute("DELETE FROM trades WHERE block_number IN (1, 20)")
    result = verify(chain, db, CONFIG)
    assert (result.checked, result.missing, result.ok) == (40, 2, False)
    assert count(db) == 18
    assert verify(chain, db, CONFIG, repair=True).ok
    assert count(db) == 20

    db.conn.execute("UPDATE trades SET buy_amount = 2 WHERE block_number = 5")
    db.add(Events([trade(7, 50)]), [])
    result = verify(chain, db, CONFIG, repair=True)
    assert (result.missing, result.unexpected, result.different, result.ok) == (0, 1, 1, False)


def test_settlement_flows_treat_eth_as_weth():
    usdc = "0xusdc"
    events = Events(
        [
            replace(trade(1, 0, "0xa", WETH, usdc), sell_amount=10**18, buy_amount=3000 * 10**6),
            replace(
                trade(1, 1, "0xb", usdc, NATIVE_ETH), sell_amount=2900 * 10**6, buy_amount=9 * 10**17
            ),
            replace(trade(1, 2, "0xc", usdc, "0xdai"), sell_amount=5 * 10**6, buy_amount=5 * 10**18),
        ],
        [Settlement("0x1", 3, 1, "0xs")],
    )
    assert count_opposite(events) == 2
    assert net_flows(events)[WETH] == (10**18, 9 * 10**17)
    assert net_flows(events)[usdc] == (2905 * 10**6, 3000 * 10**6)
    tokens = [Token(WETH, "WETH", 18), Token(NATIVE_ETH, "ETH", 18), Token(usdc, "USDC", 6)]
    tokens.append(Token("0xdai", None, 18))
    text = describe(events, {token.address: token for token in tokens})
    assert "2 of 3 trades have an opposite trade" in text
    assert "-95.000000" in text and "0.100000" in text


def test_parse_picks_the_bid_settled_by_the_transaction():
    order = {"id": "0xAB", "sellAmount": "5", "buyAmount": "7"}
    data = {
        "auctionId": 9,
        "auctionDeadlineBlock": 100,
        "solutions": [
            {"solverAddress": "0xL", "score": "1", "txHash": None, "orders": []},
            {"solverAddress": "0xW1", "score": "3", "txHash": "0x1", "orders": []},
            {"solverAddress": "0xW2", "score": "2", "txHash": "0x2", "orders": [order]},
        ],
    }
    assert parse("0x2", data) == (
        Bid("0x2", 9, 100, "0xw2", 2, 3),
        [PromisedTrade("0x2", "0xab", 5, 7)],
    )
    assert parse("0x3", data) is None


def test_audit_reports_each_difference(db):
    def settle(block, uid, solver="0xs"):
        t = replace(trade(block), order_uid=uid, sell_amount=10, buy_amount=20)
        db.add(Events([t], [Settlement(t.tx_hash, 1, block, solver)]), [])

    def promise(block, uid, solver="0xs", deadline=99, buy=20):
        tx = f"0x{block}"
        db.save_bid(Bid(tx, 1, deadline, solver, 5, 2), [PromisedTrade(tx, uid, 10, buy)])

    settle(1, "0xok")
    promise(1, "0xok")
    settle(2, "0xsolver", solver="0xother")
    promise(2, "0xsolver")
    settle(3, "0xlate")
    promise(3, "0xlate", deadline=2)
    settle(4, "0xless")
    promise(4, "0xless", buy=21)
    settle(5, "0xextra")
    promise(5, "0xabsent")
    settle(6, "0xnobid")  # No auction data yet, so nothing to compare.
    assert db.settlements_without_bid(10) == ["0x6"]
    found = [(problem, tx) for problem, tx, _ in db.report("audit", 10)[1]]
    assert found == [
        ("after deadline", "0x3"),
        ("amounts differ", "0x4"),
        ("order not in bid", "0x5"),
        ("order not settled", "0x5"),
        ("solver differs", "0x2"),
    ]


def test_rate_limit_waits_then_stops_without_losing_results(monkeypatch):
    answers = {"0x1": [200], "0x2": [429, 200], "0x3": [404], "0x4": [429] * ATTEMPTS}
    asked, waits = [], []

    def get(url, timeout):
        tx = url.rsplit("/", 1)[1]
        asked.append(tx)
        response = requests.Response()
        response.status_code = answers[tx].pop(0)
        bid = {"solverAddress": "0xs", "score": "1", "txHash": tx, "orders": []}
        response.json = lambda: {"auctionId": 1, "auctionDeadlineBlock": 1, "solutions": [bid]}
        return response

    monkeypatch.setattr(requests, "get", get)
    results = list(fetch_all(["0x1", "0x2", "0x3", "0x4", "0x5"], sleep=waits.append))
    assert [bid.tx_hash for bid, _ in results] == ["0x1", "0x2"]
    assert "0x5" not in asked
    assert waits == [5, 5, 10, 20]
