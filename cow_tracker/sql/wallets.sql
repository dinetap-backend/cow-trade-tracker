-- Most active order owners. An owner can be a contract: see the README.
SELECT owner                                               AS wallet,
       count(*)                                            AS trades,
       count(DISTINCT (least(sell_token, buy_token),
                       greatest(sell_token, buy_token)))   AS pairs,
       to_char(max(block_time) AT TIME ZONE 'UTC',
               'YYYY-MM-DD HH24:MI')                       AS last_trade_utc
FROM trades
GROUP BY owner
ORDER BY trades DESC, owner
LIMIT %(limit)s;
