"""PostgreSQL storage."""

from dataclasses import astuple, fields
from importlib.resources import files

import psycopg

from .auctions import Bid, PromisedTrade
from .chain import Events, Settlement, Token, Trade

CHECKPOINT = "trades"
LOCK_ID = 0x436F57  # "CoW"; any constant works, it only has to be the same everywhere


def load_sql(name: str) -> str:
    return (files("cow_tracker") / "sql" / f"{name}.sql").read_text()


class Database:
    def __init__(self, url: str):
        # Autocommit, so that only explicit transaction() blocks hold one open.
        self.conn = psycopg.connect(url, autocommit=True)

    def close(self) -> None:
        self.conn.close()

    def create_schema(self) -> None:
        self.conn.execute(load_sql("schema"))

    def lock_ingest(self) -> bool:
        """Claim the single ingester slot until this connection closes."""
        return self.conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_ID,)).fetchone()[0]

    def checkpoint(self) -> int | None:
        row = self.conn.execute(
            "SELECT last_block FROM checkpoints WHERE name = %s", (CHECKPOINT,)
        ).fetchone()
        return row[0] if row else None

    def missing_tokens(self, addresses: set[str]) -> set[str]:
        rows = self.conn.execute(
            "SELECT address FROM tokens WHERE address = ANY(%s)", (list(addresses),)
        ).fetchall()
        return addresses - {address for (address,) in rows}

    def save(self, events: Events, tokens: list[Token], first_block: int, last_block: int) -> int:
        """Store a block range and move the checkpoint in one transaction.

        A crash leaves either both or neither, so no range is skipped. Returns
        the number of trades that were new.
        """
        with self.conn.transaction():
            inserted = self.add(events, tokens)
            self.conn.execute(
                """
                INSERT INTO checkpoints (name, first_block, last_block) VALUES (%s, %s, %s)
                ON CONFLICT (name) DO UPDATE
                SET last_block = excluded.last_block, updated_at = now()
                """,
                (CHECKPOINT, first_block, last_block),
            )
        return inserted

    def add(self, events: Events, tokens: list[Token]) -> int:
        """Store events that are not there yet. Returns the number of new trades."""
        with self.conn.transaction():
            self._insert("tokens", Token, tokens)
            self._insert("settlements", Settlement, events.settlements)
            return self._insert("trades", Trade, events.trades)

    def _insert(self, table: str, row_type: type, rows: list) -> int:
        if not rows:
            return 0
        names = [field.name for field in fields(row_type)]
        query = f"""
            INSERT INTO {table} ({", ".join(names)})
            VALUES ({", ".join(["%s"] * len(names))})
            ON CONFLICT DO NOTHING
        """
        with self.conn.cursor() as cur:
            cur.executemany(query, [astuple(row) for row in rows])
            return cur.rowcount

    def settlements_without_bid(self, limit: int) -> list[str]:
        """Transactions with no auction data yet, newest first."""
        rows = self.conn.execute(
            """
            SELECT tx_hash FROM settlements
            WHERE tx_hash NOT IN (SELECT tx_hash FROM bids)
            GROUP BY tx_hash ORDER BY max(block_number) DESC, tx_hash LIMIT %s
            """,
            (limit,),
        )
        return [tx_hash for (tx_hash,) in rows]

    def save_bid(self, bid: Bid, promised: list[PromisedTrade]) -> None:
        with self.conn.transaction():
            self._insert("bids", Bid, [bid])
            self._insert("promised_trades", PromisedTrade, promised)

    def bid_count(self) -> int:
        return self.conn.execute("SELECT count(*) FROM bids").fetchone()[0]

    def covered_blocks(self) -> tuple[int, int] | None:
        """First and last collected block."""
        return self.conn.execute(
            """
            SELECT coalesce(first_block, (SELECT min(block_number) FROM trades), last_block),
                   last_block
            FROM checkpoints WHERE name = %s
            """,
            (CHECKPOINT,),
        ).fetchone()

    def events(self, first: int, last: int) -> Events:
        """Stored events in the inclusive block range."""
        return Events(
            self._select("trades", Trade, first, last),
            self._select("settlements", Settlement, first, last),
        )

    def _select(self, table: str, row_type: type, first: int, last: int) -> list:
        names = ", ".join(field.name for field in fields(row_type))
        rows = self.conn.execute(
            f"SELECT {names} FROM {table} WHERE block_number BETWEEN %s AND %s", (first, last)
        )
        return [row_type(*row) for row in rows]

    def report(self, name: str, limit: int) -> tuple[list[str], list[tuple]]:
        cur = self.conn.execute(load_sql(name), {"limit": limit})
        return [column.name for column in cur.description], cur.fetchall()
