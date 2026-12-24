"""Actions dispatched through a table: the action name picks the handler."""

from larder.store import Store


def handle_restock(store: Store, item_id: int, amount: int) -> None:
    """Add delivered stock for an item."""
    store.record_move(item_id, amount, "piece")


def handle_spoilage(store: Store, item_id: int, amount: int) -> None:
    """Write off stock that spoiled."""
    store.record_move(item_id, -amount, "piece")


def handle_recount(store: Store, item_id: int, amount: int) -> None:
    """Replace the recorded quantity with a counted one."""
    _, _, _, quantity = store.load_item(item_id)
    store.record_move(item_id, amount - quantity, "piece")


HANDLERS = {
    "restock": handle_restock,
    "spoilage": handle_spoilage,
    "recount": handle_recount,
}


def dispatch(store: Store, action: str, item_id: int, amount: int) -> None:
    """Run the handler registered for an action."""
    HANDLERS[action](store, item_id, amount)
