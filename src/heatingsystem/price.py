"""What heat costs in each slot of the plan, compared with the other slots."""

import math
from collections.abc import Sequence

from heatingsystem._validation import between, finite


def heat_costs(
    prices: Sequence[float],
    price_hours: float,
    weights: Sequence[float],
    slots: int,
    slot_hours: float,
) -> tuple[float, ...]:
    """Return what heat costs in each slot of the plan.

    Heat that is started now uses power for a while, so its price is a weighted average of the
    prices now and just after. The cheapest slot costs 0 and the others what they cost more,
    where 1 is the average price of all of them. So the price moves heat, and prices that are
    all the same change nothing.

    Args:
        prices: The price of power in each price slot, the current one first.
        price_hours: The length of a price slot in hours.
        weights: How the power used by heat started in a price slot spreads over it and the
            following ones.
        slots: The number of slots in the plan.
        slot_hours: The length of a slot in the plan in hours.

    Returns:
        The costs, one per slot, at least 0. A slot no price is known for costs the average.

    Raises:
        ValueError: If a price is not finite, or a length is not above 0.
    """
    between("price_hours", price_hours, 1e-6)
    between("slot_hours", slot_hours, 1e-6)
    for price in prices:
        finite("price", price)
    started = [
        sum(
            weight * price
            for weight, price in zip(weights, prices[index:], strict=False)
        )
        for index in range(len(prices) - len(weights) + 1)
    ]
    known = []
    for slot in range(slots):
        first = math.floor(slot * slot_hours / price_hours + 1e-9)
        last = math.ceil((slot + 1) * slot_hours / price_hours - 1e-9)
        if last > len(started):
            break
        known.append(sum(started[first:last]) / (last - first))
    if not known:
        return (0.0,) * slots
    scale = sum(abs(price) for price in known) / len(known)
    if scale <= 0:
        return (0.0,) * slots
    cheapest = min(known)
    costs = [(price - cheapest) / scale for price in known]
    average = sum(costs) / len(costs)
    return (*costs, *[average] * (slots - len(costs)))


def main() -> None:
    """Showcase an evening where the price falls."""
    prices = [3.0, 3.0, 2.0, 1.0, 1.0]
    price_hours = 1.0
    weights = (0.5, 0.5)
    slots, slot_hours = 6, 1.0

    costs = heat_costs(prices, price_hours, weights, slots, slot_hours)

    for hour, cost in enumerate(costs):
        print(f"in {hour} hours: {cost:.2f}")


if __name__ == "__main__":
    main()
