"""Shelf reports for the morning check."""

from larder.kinds import shelf_for
from larder.settings import reorder_threshold


def summarise_shelf(items: list[dict]) -> dict[str, int]:
    """Count items per shelf zone, so the morning check sees how full each zone is."""
    totals: dict[str, int] = {}
    for item in items:
        zone = shelf_for(item["kind"])
        totals[zone] = totals.get(zone, 0) + item["quantity"]
    return totals


def items_to_reorder(items: list[dict]) -> list[str]:
    """Names of items whose quantity fell to the reorder threshold."""
    limit = reorder_threshold()
    return [item["name"] for item in items if item["quantity"] <= limit]
