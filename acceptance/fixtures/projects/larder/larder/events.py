"""Reacting to shelf events by their type."""

from larder.errors import StockError


def on_event(event: dict) -> str:
    """Route one shelf event to the reaction for its type."""
    if event["type"] == "shelf.restocked":
        return "count"
    if event["type"] in ("shelf.emptied", "shelf.blocked"):
        return "alert"
    match event.get("source"):
        case "scanner":
            return "verify"
        case "manual":
            return "log"
    raise StockError("unknown_event", str(event.get("type")))


def is_expiry_event(event: dict) -> bool:
    """Whether the event says an item reached its use-by date."""
    return event.get("event_type") == "item.expired"


def emit_low_stock(item_id: int, quantity: int) -> dict:
    """The event published when an item runs low."""
    return {"type": "stock.low", "item_id": item_id, "quantity": quantity, "status": "open"}
