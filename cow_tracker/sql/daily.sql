-- Trades per UTC day, newest first.
SELECT (block_time AT TIME ZONE 'UTC')::date AS day,
       count(*)                              AS trades,
       count(DISTINCT owner)                 AS wallets,
       count(DISTINCT tx_hash)               AS settlements
FROM trades
GROUP BY day
ORDER BY day DESC
LIMIT %(limit)s;
