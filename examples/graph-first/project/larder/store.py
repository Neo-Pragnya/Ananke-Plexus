"""Items, stock moves and suppliers, kept in SQL tables."""

from larder.errors import StockError
from larder.kinds import SUPPORTED_UNITS

FIND_ITEM = "SELECT id, name, kind, quantity FROM pantry_items WHERE id = ?"


class Store:
    """A thin layer over a DB-API connection."""

    def __init__(self, conn) -> None:
        self.conn = conn

    def load_item(self, item_id: int) -> tuple:
        """One pantry item by id."""
        row = self.conn.execute(FIND_ITEM, (item_id,)).fetchone()
        if row is None:
            raise StockError("unknown_item", str(item_id))
        return row

    def record_move(self, item_id: int, delta: int, unit: str) -> None:
        """Write one stock move and adjust the item's quantity."""
        if unit not in SUPPORTED_UNITS:
            raise StockError("bad_unit", unit)
        self.conn.execute(
            "INSERT INTO stock_moves (item_id, delta, unit) VALUES (?, ?, ?)",
            (item_id, delta, unit),
        )
        self.conn.execute(
            "UPDATE pantry_items SET quantity = quantity + ? WHERE id = ?", (delta, item_id)
        )

    def reserve_item(self, item_id: int, wanted: int) -> None:
        """Hold stock for an order, refusing when there is not enough."""
        _, _, _, quantity = self.load_item(item_id)
        if quantity < wanted:
            raise StockError("out_of_stock", f"{item_id} has {quantity}")
        self.record_move(item_id, -wanted, "piece")

    def retire_supplier(self, supplier_id: int) -> None:
        """Mark a supplier inactive and drop its open purchase orders."""
        self.conn.execute("UPDATE suppliers SET active = 0 WHERE id = ?", (supplier_id,))
        self.conn.execute(
            "DELETE FROM purchase_orders WHERE supplier_id = ? AND state = 'open'", (supplier_id,)
        )

    def supplier_names(self) -> list[str]:
        """Names of the active suppliers."""
        return [r[0] for r in self.conn.execute("SELECT name FROM suppliers WHERE active = 1")]
