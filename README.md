# CoW Trade Tracker

Collects [CoW Protocol](https://cow.fi) trades from Ethereum mainnet, stores them in
PostgreSQL, and reports daily trade counts, top token pairs and most active wallets.

Python, PostgreSQL, web3.py, Docker Compose.

## Quick start

```sh
docker compose up -d --build
docker compose logs -f tracker
```

No configuration is needed. The tracker uses a public RPC endpoint, starts about
1,000 blocks (a few hours) behind the head, catches up, and then follows the chain.

```sh
docker compose exec tracker python -m cow_tracker report daily
docker compose exec tracker python -m cow_tracker report pairs --limit 20
docker compose exec tracker python -m cow_tracker report wallets
```

For your own SQL: `docker compose exec db psql -U cow`.

`docker compose down` stops everything and keeps the data. Adding `-v` deletes it.

## Configuration

Copy `.env.example` to `.env` and run `docker compose up -d` again.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RPC_URL` | public endpoint | Ethereum JSON-RPC URL. Use your own for long backfills. |
| `START_BLOCK` | empty | First block to collect. |
| `LOOKBACK_BLOCKS` | 1000 | Where to start if `START_BLOCK` is empty. |
| `CHUNK_SIZE` | 200 | Largest number of blocks per request. |
| `CONFIRMATIONS` | 64 | How far to stay behind the head. |
| `POLL_SECONDS` | 30 | Pause between checks for new blocks. |

`START_BLOCK` and `LOOKBACK_BLOCKS` only apply to an empty database. After that the
checkpoint decides. To backfill from an earlier block, set `START_BLOCK`, then run:

```sh
docker compose stop tracker
docker compose exec db psql -U cow -c "DELETE FROM checkpoints"
docker compose up -d tracker
```

Blocks that were already collected are read again but not stored twice.

## How it works

Every CoW Protocol trade emits a `Trade` event from the settlement contract
[`0x9008…ab41`](https://etherscan.io/address/0x9008D19f58AAbD9eD0D60971565AA8510560ab41).
The tracker reads these events in block ranges.

- **Resumable.** A range's trades and the new checkpoint are saved in one database
  transaction. After a crash, the tracker continues from the last complete range.
- **No duplicates.** The primary key is `(tx_hash, log_index)`. The hash alone is not
  enough, because one settlement transaction can contain many trades.
- **Reorgs.** The tracker stays 64 blocks behind the head, so blocks that are likely to
  be replaced are never read. It does not detect a deeper reorg.
- **Provider limits.** A failed request is retried after a pause with a smaller range.
  After 8 failures in a row the process exits, and Compose restarts it.

| Table | Contents |
| --- | --- |
| `trades` | One row per trade. Amounts are raw integers, before token decimals. |
| `tokens` | Symbol and decimals of each traded token. |
| `checkpoints` | Last block that was fully stored. |

The schema and report queries are in [`cow_tracker/sql`](cow_tracker/sql).

## Reading the reports

- Days are in UTC. The first and latest day are usually incomplete.
- A "wallet" is the order's owner, which can be a contract. In particular, orders that
  sell native ETH belong to CoW's EthFlow contract
  (`0xba3cb449bd2b4adddbc894d8697f5170800eadec`), not to the person who placed them.
- Token symbols are chosen by whoever deployed the token and are not unique. The pairs
  report includes the addresses for that reason.

## Development

Needs Python 3.11 or newer and a PostgreSQL server.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
docker compose up -d db

export DATABASE_URL=postgresql://cow:cow@localhost:5432/cow
python -m cow_tracker ingest --once

TEST_DATABASE_URL=$DATABASE_URL python -m pytest
```

Tests create and drop their own temporary schema, and do not contact Ethereum.
