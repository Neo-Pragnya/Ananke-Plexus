"""Baskets of fruit: methods reached through self, super() and subclasses."""


class Basket:
    def __init__(self, size: int) -> None:
        self.size = size
        self.items: list[str] = []

    def add(self, item: str) -> None:
        self.items.append(item)
        self._count()

    def _count(self) -> int:
        return len(self.items)


class Crate(Basket):
    def fill(self, item: str) -> int:
        self.add(item)
        return super()._count()


class Tray:
    """Has an add of its own: a call on an untyped object may mean either."""

    def add(self, item: str) -> None:
        self.last = item
