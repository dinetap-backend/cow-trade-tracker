-- Solvers by trades settled. Within a transaction, the settlement contract emits
-- a settlement's trades first and its Settlement event after them.
WITH settled AS (
    SELECT s.solver, count(*) AS trades
    FROM trades t
    CROSS JOIN LATERAL (
        SELECT solver
        FROM settlements
        WHERE tx_hash = t.tx_hash AND log_index > t.log_index
        ORDER BY log_index
        LIMIT 1
    ) s
    GROUP BY s.solver
), counts AS (
    SELECT solver, count(*) AS settlements FROM settlements GROUP BY solver
)
SELECT c.solver,
       c.settlements,
       coalesce(s.trades, 0) AS trades,
       round(100 * coalesce(s.trades, 0) / nullif(sum(s.trades) OVER (), 0), 1) AS trade_share_pct
FROM counts c
LEFT JOIN settled s USING (solver)
ORDER BY trades DESC, c.solver
LIMIT %(limit)s;
