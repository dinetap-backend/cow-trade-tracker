"""Reads CoW Protocol events and token metadata from an Ethereum node."""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from web3 import Web3
from web3.exceptions import TransactionNotFound

# GPv2Settlement, the contract every CoW Protocol trade settles through.
SETTLEMENT = Web3.to_checksum_address("0x9008D19f58AAbD9eD0D60971565AA8510560ab41")
# Placeholder address CoW Protocol uses for native ETH.
NATIVE_ETH = "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"

TRADE_ABI = [
    {
        "type": "event",
        "name": "Trade",
        "anonymous": False,
        "inputs": [
            {"name": "owner", "type": "address", "indexed": True},
            {"name": "sellToken", "type": "address", "indexed": False},
            {"name": "buyToken", "type": "address", "indexed": False},
            {"name": "sellAmount", "type": "uint256", "indexed": False},
            {"name": "buyAmount", "type": "uint256", "indexed": False},
            {"name": "feeAmount", "type": "uint256", "indexed": False},
            {"name": "orderUid", "type": "bytes", "indexed": False},
        ],
    }
]
TRADE_TOPIC = Web3.to_hex(
    Web3.keccak(text="Trade(address,address,address,uint256,uint256,uint256,bytes)")
)
# Settlement(address indexed solver), emitted once per settle() call.
SETTLEMENT_TOPIC = Web3.to_hex(Web3.keccak(text="Settlement(address)"))

# Multicall3 bundles many contract reads into one request.
MULTICALL = Web3.to_checksum_address("0xcA11bde05977b3631167028862bE2a173976CA11")
MULTICALL_ABI = [
    {
        "type": "function",
        "name": "aggregate3",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "calls",
                "type": "tuple[]",
                "components": [
                    {"name": "target", "type": "address"},
                    {"name": "allowFailure", "type": "bool"},
                    {"name": "callData", "type": "bytes"},
                ],
            }
        ],
        "outputs": [
            {
                "name": "returnData",
                "type": "tuple[]",
                "components": [
                    {"name": "success", "type": "bool"},
                    {"name": "returnData", "type": "bytes"},
                ],
            }
        ],
    }
]
TOKENS_PER_CALL = 50
SYMBOL = bytes(Web3.keccak(text="symbol()")[:4])
DECIMALS = bytes(Web3.keccak(text="decimals()")[:4])


@dataclass(frozen=True)
class Trade:
    tx_hash: str
    log_index: int
    block_number: int
    block_time: datetime
    owner: str
    sell_token: str
    buy_token: str
    sell_amount: int
    buy_amount: int
    fee_amount: int
    order_uid: str


@dataclass(frozen=True)
class Settlement:
    tx_hash: str
    log_index: int
    block_number: int
    solver: str


@dataclass
class Events:
    trades: list[Trade] = field(default_factory=list)
    settlements: list[Settlement] = field(default_factory=list)


@dataclass(frozen=True)
class Token:
    address: str
    symbol: str | None
    decimals: int | None


def decode_symbol(raw: bytes) -> str | None:
    """Decode symbol(), which a few old tokens (e.g. MKR) return as bytes32."""
    if len(raw) == 32:
        data = raw.rstrip(b"\0")
    elif len(raw) >= 64:
        length = int.from_bytes(raw[32:64], "big")
        data = raw[64 : 64 + length]
    else:
        return None
    # Postgres text cannot hold NUL, and token contracts can return anything.
    return data.decode("utf-8", "replace").replace("\0", "")[:64] or None


def decode_decimals(raw: bytes) -> int | None:
    value = int.from_bytes(raw[:32], "big") if len(raw) >= 32 else None
    return value if value is not None and value <= 255 else None


class Chain:
    def __init__(self, rpc_url: str):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
        self._event = self.w3.eth.contract(address=SETTLEMENT, abi=TRADE_ABI).events.Trade()
        self._multicall = self.w3.eth.contract(
            address=MULTICALL, abi=MULTICALL_ABI
        ).functions.aggregate3

    def head(self) -> int:
        return self.w3.eth.block_number

    def events(self, first: int, last: int) -> Events:
        """All trades and settlements in the inclusive block range."""
        logs = self.w3.eth.get_logs(
            {
                "address": SETTLEMENT,
                "topics": [[TRADE_TOPIC, SETTLEMENT_TOPIC]],
                "fromBlock": first,
                "toBlock": last,
            }
        )
        return self._decode(logs)

    def transaction(self, tx_hash: str) -> Events | None:
        """Trades and settlements of one transaction, or None if it does not exist."""
        try:
            receipt = self.w3.eth.get_transaction_receipt(tx_hash)
        except TransactionNotFound:
            return None
        topics = (TRADE_TOPIC, SETTLEMENT_TOPIC)
        return self._decode(
            log
            for log in receipt["logs"]
            if log["address"] == SETTLEMENT and Web3.to_hex(log["topics"][0]) in topics
        )

    def _decode(self, logs) -> Events:
        times: dict[int, datetime] = {}
        result = Events()
        for log in logs:
            block = log["blockNumber"]
            if Web3.to_hex(log["topics"][0]) == SETTLEMENT_TOPIC:
                result.settlements.append(
                    Settlement(
                        tx_hash=Web3.to_hex(log["transactionHash"]),
                        log_index=log["logIndex"],
                        block_number=block,
                        solver=Web3.to_hex(log["topics"][1][-20:]),
                    )
                )
                continue
            if block not in times:
                times[block] = self._block_time(log)
            args = self._event.process_log(log)["args"]
            result.trades.append(
                Trade(
                    tx_hash=Web3.to_hex(log["transactionHash"]),
                    log_index=log["logIndex"],
                    block_number=block,
                    block_time=times[block],
                    owner=args["owner"].lower(),
                    sell_token=args["sellToken"].lower(),
                    buy_token=args["buyToken"].lower(),
                    sell_amount=args["sellAmount"],
                    buy_amount=args["buyAmount"],
                    fee_amount=args["feeAmount"],
                    order_uid=Web3.to_hex(args["orderUid"]),
                )
            )
        return result

    def _block_time(self, log) -> datetime:
        # Many nodes include blockTimestamp in logs, which saves a request per block.
        stamp = log.get("blockTimestamp")
        if stamp is None:
            stamp = self.w3.eth.get_block(log["blockNumber"])["timestamp"]
        elif isinstance(stamp, str):
            stamp = int(stamp, 16)
        return datetime.fromtimestamp(stamp, timezone.utc)

    def tokens(self, addresses: list[str]) -> list[Token]:
        """Symbol and decimals of each token, with None where a token has none."""
        result = [Token(NATIVE_ETH, "ETH", 18)] if NATIVE_ETH in addresses else []
        contracts = [address for address in addresses if address != NATIVE_ETH]
        for i in range(0, len(contracts), TOKENS_PER_CALL):
            group = contracts[i : i + TOKENS_PER_CALL]
            calls = [
                (Web3.to_checksum_address(address), True, selector)
                for address in group
                for selector in (SYMBOL, DECIMALS)
            ]
            answers = [data if ok else b"" for ok, data in self._multicall(calls).call()]
            for address, symbol, decimals in zip(group, answers[::2], answers[1::2]):
                result.append(Token(address, decode_symbol(symbol), decode_decimals(decimals)))
        return result
