"""Prices: markdowns near the use-by date and bulk order prices."""

from larder.kinds import is_perishable


def apply_markdown(price: float, kind: str, days_left: int) -> float:
    """Halve the price of a perishable item on its last day, and take a quarter off the day before."""
    if not is_perishable(kind):
        return price
    if days_left <= 0:
        return round(price * 0.5, 2)
    if days_left == 1:
        return round(price * 0.75, 2)
    return price


def price_order(lines: list[tuple[float, int]]) -> float:
    """The total of an order's lines (unit price, quantity)."""
    return round(sum(price * quantity for price, quantity in lines), 2)
