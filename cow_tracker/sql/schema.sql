-- Applied at every start, so every statement must be safe to repeat.

CREATE TABLE IF NOT EXISTS trades (
    tx_hash      text        NOT NULL,
    log_index    integer     NOT NULL,
    block_number bigint      NOT NULL,
    block_time   timestamptz NOT NULL,
    owner        text        NOT NULL,
    sell_token   text        NOT NULL,
    buy_token    text        NOT NULL,
    sell_amount  numeric(78) NOT NULL,  -- raw uint256, before decimals
    buy_amount   numeric(78) NOT NULL,
    fee_amount   numeric(78) NOT NULL,
    order_uid    text        NOT NULL,
    -- One transaction settles many trades, so the hash alone is not unique.
    PRIMARY KEY (tx_hash, log_index)
);

CREATE INDEX IF NOT EXISTS trades_block_time_idx ON trades (block_time);
CREATE INDEX IF NOT EXISTS trades_owner_idx ON trades (owner);

-- One row per settle() call: which solver executed it.
CREATE TABLE IF NOT EXISTS settlements (
    tx_hash      text    NOT NULL,
    log_index    integer NOT NULL,
    block_number bigint  NOT NULL,
    solver       text    NOT NULL,
    PRIMARY KEY (tx_hash, log_index)
);

-- The winning auction bid behind a settlement, from CoW Protocol's API.
CREATE TABLE IF NOT EXISTS bids (
    tx_hash        text PRIMARY KEY,
    auction_id     bigint      NOT NULL,
    deadline_block bigint      NOT NULL,
    solver         text        NOT NULL,
    score          numeric(78) NOT NULL,
    bids           integer     NOT NULL
);

CREATE TABLE IF NOT EXISTS promised_trades (
    tx_hash     text        NOT NULL REFERENCES bids,
    order_uid   text        NOT NULL,
    sell_amount numeric(78) NOT NULL,
    buy_amount  numeric(78) NOT NULL,
    PRIMARY KEY (tx_hash, order_uid)
);

CREATE INDEX IF NOT EXISTS trades_block_number_idx ON trades (block_number);
CREATE INDEX IF NOT EXISTS settlements_block_number_idx ON settlements (block_number);

CREATE TABLE IF NOT EXISTS tokens (
    address  text PRIMARY KEY,
    symbol   text,
    decimals integer
);

CREATE TABLE IF NOT EXISTS checkpoints (
    name       text PRIMARY KEY,
    last_block bigint      NOT NULL,  -- every block up to here is stored
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Where collection began. NULL in databases created before this column existed.
ALTER TABLE checkpoints ADD COLUMN IF NOT EXISTS first_block bigint;
