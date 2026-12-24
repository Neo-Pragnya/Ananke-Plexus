"""Errors the service raises, each with a short reason word."""


class StockError(Exception):
    """A stock operation was refused; ``reason`` is a stable word for scripts."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


class ShelfFull(StockError):
    """No room left on a shelf."""

    def __init__(self, shelf: str) -> None:
        super().__init__("shelf_full", shelf)
