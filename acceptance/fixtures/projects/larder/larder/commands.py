"""Maintenance commands, registered by name with the ``command`` decorator."""

from larder.kinds import PERISHABLE_KINDS, SHELF_LIMITS
from larder.registry import command


@command("audit")
def audit_shelves(counts: dict[str, int]) -> list[str]:
    """Shelf zones holding more than their limit."""
    return [zone for zone, n in counts.items() if n > SHELF_LIMITS.get(zone, 0)]


@command("purge-expired")
def purge_expired(items: list[dict]) -> list[dict]:
    """Items to keep after dropping perishable ones past their use-by date."""
    return [i for i in items if not (i["kind"] in PERISHABLE_KINDS and i["days_left"] < 0)]


@command("rotate")
def rotate_stock(items: list[dict]) -> list[dict]:
    """Order items so the oldest are used first."""
    return sorted(items, key=lambda i: i["days_left"])
