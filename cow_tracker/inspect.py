"""Explains a single settlement transaction."""

from collections import defaultdict
from decimal import Decimal

from .chain import NATIVE_ETH, WETH, Events, Token
from .table import format_table


def _amount(raw: int, token: Token) -> Decimal:
    return Decimal(raw).scaleb(-(token.decimals or 0))


def _show(value: Decimal) -> str:
    # Eight significant digits, but never fewer than six decimals.
    places = max(6, 7 - value.adjusted()) if value else 6
    return f"{value:,.{places}f}"


def _same(address: str) -> str:
    """Treat native ETH as WETH: the settlement contract unwraps one to pay the other."""
    return WETH if address == NATIVE_ETH else address


def count_opposite(events: Events) -> int:
    """Trades for which another trade goes the other way between the same tokens."""
    directions = [(_same(t.sell_token), _same(t.buy_token)) for t in events.trades]
    return sum(1 for sell, buy in directions if sell != buy and (buy, sell) in directions)


def net_flows(events: Events) -> dict[str, tuple[int, int]]:
    """Per token: total sold by traders and total received by traders."""
    flows = defaultdict(lambda: (0, 0))
    for t in events.trades:
        sold, bought = flows[_same(t.sell_token)]
        flows[_same(t.sell_token)] = (sold + t.sell_amount, bought)
        sold, bought = flows[_same(t.buy_token)]
        flows[_same(t.buy_token)] = (sold, bought + t.buy_amount)
    return dict(flows)


def describe(events: Events, tokens: dict[str, Token]) -> str:
    def name(address: str) -> str:
        return tokens[address].symbol or address

    trades = []
    for t in events.trades:
        sold = _amount(t.sell_amount, tokens[t.sell_token])
        bought = _amount(t.buy_amount, tokens[t.buy_token])
        trades.append(
            (
                t.owner,
                f"{_show(sold)} {name(t.sell_token)}",
                f"{_show(bought)} {name(t.buy_token)}",
                _show(bought / sold) if sold else "",
                _show(sold / bought) if bought else "",
            )
        )
    flows = []
    for address, (sold, bought) in net_flows(events).items():
        token = tokens[address]
        flows.append(
            (
                name(address),
                _show(_amount(sold, token)),
                _show(_amount(bought, token)),
                _show(_amount(sold - bought, token)),
            )
        )
    solvers = ", ".join(s.solver for s in events.settlements)
    first = events.trades[0] if events.trades else None
    when = f"{first.block_time:%Y-%m-%d %H:%M:%S} UTC" if first else "unknown"
    return "\n".join(
        [
            f"block   {events.settlements[0].block_number} ({when})",
            f"solver  {solvers}",
            "",
            format_table(["owner", "sold", "received", "received/sold", "sold/received"], trades),
            "",
            f"{count_opposite(events)} of {len(events.trades)} trades have an opposite trade",
            "",
            format_table(["token", "sold by traders", "received by traders", "difference"], flows),
            "",
            "A negative difference came from outside these trades. A positive one was",
            "used to pay for that, or for fees, or stayed in the settlement contract.",
        ]
    )
