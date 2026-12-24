"""Settings, read from environment variables."""

import os
from dataclasses import dataclass


def _int(name: str, default: int, minimum: int) -> int:
    value = int(os.environ.get(name) or default)
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Config:
    rpc_url: str
    database_url: str
    start_block: int | None  # None: begin LOOKBACK_BLOCKS behind the safe head
    lookback_blocks: int
    chunk_size: int
    confirmations: int
    poll_seconds: int

    @classmethod
    def from_env(cls) -> "Config":
        start = os.environ.get("START_BLOCK")
        return cls(
            rpc_url=os.environ.get("RPC_URL") or "https://ethereum-rpc.publicnode.com",
            database_url=os.environ.get("DATABASE_URL")
            or "postgresql://cow:cow@localhost:5432/cow",
            start_block=int(start) if start else None,
            lookback_blocks=_int("LOOKBACK_BLOCKS", 1000, 1),
            chunk_size=_int("CHUNK_SIZE", 200, 1),
            confirmations=_int("CONFIRMATIONS", 64, 0),
            poll_seconds=_int("POLL_SECONDS", 30, 1),
        )
