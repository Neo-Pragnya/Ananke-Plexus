from orchard.basket import Basket
from orchard.catalog import fetch


def test_add_counts() -> None:
    bag = Basket(2)
    bag.add("apple")
    assert bag._count() == 1


def test_catalog_fetch() -> None:
    assert fetch("x") == "x"
