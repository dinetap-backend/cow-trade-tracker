# CoW Trade Tracker

Collects [CoW Protocol](https://cow.fi) trades from Ethereum mainnet, stores them in
PostgreSQL, and reports daily trade counts, top
token pairs, most active wallets and solver activity. It can also check its own data
against the chain.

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
docker compose exec tracker python -m cow_tracker report solvers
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

## Checking the data

```sh
docker compose exec tracker python -m cow_tracker verify
```

This reads every collected block again and compares each event with the stored row. It
reports events that are missing, stored but not on the chain, or stored with different
values, and exits with status 1 if a problem remains.

- `--repair` adds missing events. It never changes or deletes rows, because a faulty
  node could otherwise wipe good data.
- `--rpc-url URL` checks against a second provider. Without it, a mistake made by the
  provider itself can go unnoticed.

Databases created before solver tracking was added have no settlements for their older
blocks. `verify --repair` fills them in.

## Comparing settlements with the auction

```sh
docker compose exec tracker python -m cow_tracker audit
```

Solvers win the right to settle orders by bidding in an auction. This command downloads
the winning bid behind each settlement from CoW Protocol's public API and compares it
with what happened on-chain. It reports settlements where:

- a different solver address settled than the one that won
- an order was left out, or was not part of the bid
- a trader's amounts differ from the bid
- the transaction landed after the auction's deadline

A difference is a lead to investigate, not proof that a rule was broken. Each run
downloads up to 100 auctions that are still missing, newest first; `--fetch` changes that.
The API limits how often it can be called. If it refuses, the command waits, then reports
on what it has, and the next run continues from there.

## Explaining one settlement

```sh
docker compose exec tracker python -m cow_tracker settlement 0xa14869b7aface5eaeee1fca3ed63716b26513c4b5d2325c4c5113fa2053c2955
```

This shows the solver, every trade with its prices, how many trades go in opposite
directions, and how much of each token the traders put in and took out. It reads the
chain directly, so it works for any mainnet settlement, collected or not. Native ETH
and WETH count as the same token here.

## How it works

Every CoW Protocol trade emits a `Trade` event from the settlement contract
[`0x9008…ab41`](https://etherscan.io/address/0x9008D19f58AAbD9eD0D60971565AA8510560ab41).
Each settlement also emits a `Settlement` event that names the solver. The tracker reads
both in block ranges.

- **Resumable.** A range's trades and the new checkpoint are saved in one database
  transaction. After a crash, the tracker continues from the last complete range.
- **No duplicates.** The primary key is `(tx_hash, log_index)`. The hash alone is not
  enough, because one settlement transaction can contain many trades.
- **Reorgs.** The tracker stays 64 blocks behind the head, so blocks that are likely to
  be replaced are never read. A deeper reorg is not
  handled automatically, but `verify` reports the rows it left behind.
- **Provider limits.** A failed request is retried after a pause with a smaller range.
  After 8 failures in a row the process exits, and Compose restarts it.

| Table | Contents |
| --- | --- |
| `trades` | One row per trade. Amounts are raw integers, before token decimals. |
| `settlements` | One row per settlement, with the solver's address. |
| `bids`, `promised_trades` | The winning bid behind each settlement, filled by `audit`. |
| `tokens` | Symbol and decimals of each traded token. |
| `checkpoints` | Last block that was fully stored. |

The schema and report queries are in [`cow_tracker/sql`](cow_tracker/sql).

## Reading the reports

- Days are in UTC. The first and latest day are usually incomplete.
- A "wallet" is the order's owner, which can be a contract. In particular, orders that
  sell native ETH belong to CoW's EthFlow contract
  (`0xba3cb449bd2b4adddbc894d8697f5170800eadec`), not to the person who placed them.
- The solver in the `solvers` report is the address that settled on-chain. It is not
  always the address that won the auction: run `audit` to see where they differ.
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
