"""Module constants and other module-level names."""

FRUITS = {
    "apple": 1,
    "pear": 2,
}
SEASON_NAMES = ("spring", "autumn")
BASKET_FULL = "basket_full"
STORE_FILE = "store.json"
FruitKind = str
fruit_table = {"plum": 3}


def describe(kind: str) -> str:
    if kind == BASKET_FULL:
        return "full"
    return kind
