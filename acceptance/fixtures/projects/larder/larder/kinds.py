"""Item kinds and units. Every kind used anywhere must be listed in PERISHABLE_KINDS or DRY_KINDS."""

PERISHABLE_KINDS = ["dairy", "produce", "bakery", "seafood"]
DRY_KINDS = ("grain", "tinned", "spice")
SUPPORTED_UNITS = frozenset({"kg", "litre", "piece"})
SHELF_LIMITS = {"cold": 40, "ambient": 120, "freezer": 25}


def is_perishable(kind: str) -> bool:
    """Whether an item kind spoils and needs a use-by date."""
    return kind in PERISHABLE_KINDS


def shelf_for(kind: str) -> str:
    """The shelf zone an item kind is stored in."""
    if kind == "seafood":
        return "freezer"
    return "cold" if is_perishable(kind) else "ambient"
