-- Differences between what the winning bid promised and what happened on-chain.
WITH settled AS (
    SELECT b.*, s.block_number, s.solver AS chain_solver
    FROM bids b
    JOIN settlements s USING (tx_hash)
), executed AS (
    SELECT tx_hash, order_uid, sum(sell_amount) AS sell_amount, sum(buy_amount) AS buy_amount
    FROM trades
    WHERE tx_hash IN (SELECT tx_hash FROM bids)
    GROUP BY tx_hash, order_uid
), problems AS (
    SELECT tx_hash, 'solver differs' AS problem,
           'bid by ' || solver || ', settled by ' || chain_solver AS detail
    FROM settled
    WHERE solver <> chain_solver
    UNION ALL
    SELECT tx_hash, 'after deadline',
           'block ' || block_number || ', deadline ' || deadline_block
    FROM settled
    WHERE block_number > deadline_block
    UNION ALL
    SELECT tx_hash,
           CASE WHEN e.order_uid IS NULL THEN 'order not settled'
                WHEN p.order_uid IS NULL THEN 'order not in bid'
                ELSE 'amounts differ' END,
           'order ' || order_uid
               || coalesce(', sell ' || (e.sell_amount - p.sell_amount)
                           || ', buy ' || (e.buy_amount - p.buy_amount), '')
    FROM executed e
    FULL JOIN promised_trades p USING (tx_hash, order_uid)
    WHERE (e.sell_amount, e.buy_amount) IS DISTINCT FROM (p.sell_amount, p.buy_amount)
)
SELECT problem, tx_hash, detail
FROM problems
ORDER BY problem, tx_hash, detail
LIMIT %(limit)s;
