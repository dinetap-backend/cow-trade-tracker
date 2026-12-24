"""PostgreSQL storage."""

from dataclasses import astuple
from importlib.resources import files

import psycopg

from .chain import Token, Trade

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

    def save(self, trades: list[Trade], tokens: list[Token], last_block: int) -> int:
        """Store a block range and move the checkpoint in one transaction.

        A crash leaves either both or neither, so no range is skipped. Returns
        the number of trades that were new.
        """
        inserted = 0
        with self.conn.transaction(), self.conn.cursor() as cur:
            if tokens:
                cur.executemany(
                    "INSERT INTO tokens VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    [astuple(token) for token in tokens],
                )
            if trades:
                cur.executemany(
                    """
                    INSERT INTO trades
                        (tx_hash, log_index, block_number, block_time, owner, sell_token,
                         buy_token, sell_amount, buy_amount, fee_amount, order_uid)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tx_hash, log_index) DO NOTHING
                    """,
                    [astuple(trade) for trade in trades],
                )
                inserted = cur.rowcount
            cur.execute(
                """
                INSERT INTO checkpoints (name, last_block) VALUES (%s, %s)
                ON CONFLICT (name) DO UPDATE
                SET last_block = excluded.last_block, updated_at = now()
                """,
                (CHECKPOINT, last_block),
            )
        return inserted

    def report(self, name: str, limit: int) -> tuple[list[str], list[tuple]]:
        cur = self.conn.execute(load_sql(name), {"limit": limit})
        return [column.name for column in cur.description], cur.fetchall()
