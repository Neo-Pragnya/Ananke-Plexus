"""A nested function used only inside its enclosing function."""

from orchard.kinds import FRUITS, STORE_FILE


def sort_all(items: list[str]) -> list[str]:
    def rank(item: str) -> int:
        return FRUITS.get(item, 0)

    ranked = sorted(items, key=rank)
    if rank(ranked[0]) > 1:
        return ranked
    return [STORE_FILE, *ranked]
