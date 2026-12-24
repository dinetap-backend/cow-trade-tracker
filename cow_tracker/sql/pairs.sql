-- Most traded token pairs. A->B and B->A count as the same pair.
WITH pairs AS (
    SELECT least(sell_token, buy_token)    AS token_a,
           greatest(sell_token, buy_token) AS token_b,
           count(*)                        AS trades,
           count(DISTINCT owner)           AS wallets
    FROM trades
    GROUP BY token_a, token_b
)
SELECT coalesce(a.symbol, p.token_a) || ' / ' || coalesce(b.symbol, p.token_b) AS pair,
       p.trades,
       p.wallets,
       p.token_a,
       p.token_b
FROM pairs p
LEFT JOIN tokens a ON a.address = p.token_a
LEFT JOIN tokens b ON b.address = p.token_b
ORDER BY p.trades DESC, p.token_a, p.token_b
LIMIT %(limit)s;
