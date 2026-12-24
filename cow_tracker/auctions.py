"""Fetches the solver competition behind each settlement from CoW Protocol's API."""

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass

import requests

log = logging.getLogger(__name__)

API_URL = "https://api.cow.fi/mainnet/api/v2/solver_competition/by_tx_hash/"
ATTEMPTS = 4


@dataclass(frozen=True)
class Bid:
    """The winning bid that a settlement was meant to carry out."""

    tx_hash: str
    auction_id: int
    deadline_block: int
    solver: str
    score: int
    bids: int  # all bids in the auction, including losing ones


@dataclass(frozen=True)
class PromisedTrade:
    tx_hash: str
    order_uid: str
    sell_amount: int
    buy_amount: int


def parse(tx_hash: str, data: dict) -> tuple[Bid, list[PromisedTrade]] | None:
    """The bid settled by this transaction, or None if the API does not link one.

    An auction can have several winners, each settling in its own transaction.
    """
    for bid in data["solutions"]:
        if (bid.get("txHash") or "").lower() == tx_hash:
            return (
                Bid(
                    tx_hash=tx_hash,
                    auction_id=data["auctionId"],
                    deadline_block=data["auctionDeadlineBlock"],
                    solver=bid["solverAddress"].lower(),
                    score=int(bid["score"]),
                    bids=len(data["solutions"]),
                ),
                [
                    PromisedTrade(
                        tx_hash,
                        order["id"].lower(),
                        int(order["sellAmount"]),
                        int(order["buyAmount"]),
                    )
                    for order in bid["orders"]
                ],
            )
    return None


def fetch(tx_hash: str, sleep=time.sleep) -> tuple[Bid, list[PromisedTrade]] | None:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = requests.get(API_URL + tx_hash, timeout=20)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            return parse(tx_hash, response.json())
        except requests.RequestException as error:
            if attempt == ATTEMPTS:
                raise
            wait = 5 * 2 ** (attempt - 1)
            log.warning("CoW API: %s; waiting %d seconds", error, wait)
            sleep(wait)


def fetch_all(
    tx_hashes: list[str], sleep=time.sleep
) -> Iterator[tuple[Bid, list[PromisedTrade]]]:
    """Winning bids, one request at a time because the public API limits its callers.

    Settlements without auction data are left out. If the API keeps failing, this
    stops early; the next run continues with what is still missing.
    """
    for tx_hash in tx_hashes:
        try:
            result = fetch(tx_hash, sleep)
        except requests.RequestException as error:
            log.warning("stopped downloading auctions: %s", error)
            return
        if result:
            yield result
