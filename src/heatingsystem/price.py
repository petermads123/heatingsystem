"""Moves heat to the hours where power is cheap, and keeps account of what was moved."""

from collections.abc import Sequence
from typing import Any

from heatingsystem._validation import between, clamp, finite

MIN_HOURS_AHEAD = 2.0
"""A forecast shorter than this moves nothing, unless the type looks less far ahead."""


def price_ratio(
    prices: Sequence[float],
    slot_hours: float,
    weights: Sequence[float],
    hours_ahead: float,
) -> float | None:
    """Compare what heat costs now with the average of the coming hours.

    Heat that starts now uses power in this slot and the following ones; ``weights`` says how
    much in each. The cost of heat in a slot is the weighted price, and the ratio is the cost
    now divided by the average cost over ``hours_ahead``.

    Args:
        prices: The price of each slot, the current one first.
        slot_hours: The length of a slot in hours.
        weights: The share of the power used in the slot itself and the ones after it.
        hours_ahead: How far to look. A shorter forecast is used as it is.

    Returns:
        1.2 when heat is 20 % dearer now than on average, or None when the forecast is too
        short (under two hours) or the average is not above 0.

    Raises:
        ValueError: If a price is not finite, or a length is not above 0.
    """
    slot = between("slot_hours", slot_hours, 1e-6)
    ahead = between("hours_ahead", hours_ahead, 1e-6)
    known = [finite("price", price) for price in prices]
    slots = min(len(known), round(ahead / slot))
    if slots < 1 or slots * slot < min(MIN_HOURS_AHEAD, ahead) - 1e-9:
        return None
    costs = []
    for start in range(slots):
        used = [
            (weight, known[start + later])
            for later, weight in enumerate(weights)
            if start + later < len(known)
        ]
        total = sum(weight for weight, _ in used)
        cost = sum(weight * price for weight, price in used)
        costs.append(cost / total if total > 0 else known[start])
    average = sum(costs) / slots
    return costs[0] / average if average > 0 else None


class PriceAccount:
    """The heat a room has had moved, in hours of full heat.

    The account is above 0 when heat was taken ahead and below 0 when it was put off. It
    pulls the wish back the other way, so the room ends with about the heat it asked for.

    Attributes:
        balance: The account, in hours of full heat.
    """

    def __init__(self) -> None:
        """Create an account with nothing on it."""
        self.balance = 0.0

    def shift(
        self,
        wish: float,
        ratio: float | None,
        strength: float,
        payback_hours: float,
        error: float,
        band: float,
    ) -> float:
        """Move a wish after the price.

        The move is ``-strength * (ratio - 1) - balance / payback_hours``. It fades as the
        temperature nears the edge of the comfort band it would push the room towards, and is
        gone at the edge.

        Args:
            wish: The wish from the PI controller, from 0 to 1.
            ratio: The price ratio, or None when it is not known.
            strength: How far the wish moves when heat costs twice the average.
            payback_hours: Within how many hours the account is paid back.
            error: The setpoint minus the temperature, in °C.
            band: The comfort band in °C.

        Returns:
            The moved wish, from 0 to 1. It is ``wish`` when the ratio is not known or the
            strength or the band is 0.
        """
        if ratio is None or strength <= 0 or band <= 0:
            return wish
        move = -strength * clamp(ratio - 1, -1.0, 1.0) - self.balance / payback_hours
        room = clamp((band - error) / band if move < 0 else (band + error) / band)
        return clamp(wish + move * room)

    def settle(self, wish: float, shifted: float, hours: float) -> None:
        """Book the time a moved wish has been in force.

        Args:
            wish: The wish from the PI controller.
            shifted: The moved wish.
            hours: How long it has been in force.
        """
        self.balance += (shifted - wish) * hours

    def to_dict(self) -> dict[str, Any]:
        """Return the account as JSON-ready data.

        Returns:
            The data `restore` takes.
        """
        return {"balance": self.balance}

    def restore(self, data: dict[str, Any]) -> None:
        """Take over a stored account.

        Args:
            data: What `to_dict` returned.

        Raises:
            ValueError: If the stored balance is not finite.
        """
        self.balance = finite("balance", data["balance"])


def main() -> None:
    """Showcase a price rise two hours ahead."""
    prices = [1.0] * 8 + [2.0] * 24
    weights = (0.5, 0.5)
    hours_ahead = 8.0
    account = PriceAccount()

    ratio = price_ratio(prices, 0.25, weights, hours_ahead)
    shifted = account.shift(
        0.4, ratio, strength=0.5, payback_hours=8.0, error=0.0, band=0.5
    )
    account.settle(0.4, shifted, hours=2.0)

    print(f"heat costs {ratio:.0%} of the average now" if ratio else "no forecast")
    print(f"a wish of 40% becomes {shifted:.0%}")
    print(f"taken ahead after two hours: {account.balance:.2f} hours of full heat")


if __name__ == "__main__":
    main()
