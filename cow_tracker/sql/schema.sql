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
