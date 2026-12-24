"""Calls through objects: an attribute built in the class, a local, an annotated parameter, an untyped one."""

from orchard import catalog as C
from orchard.basket import Basket


class Picker:
    def __init__(self) -> None:
        self.basket = Basket(3)

    def pick(self, item: str) -> None:
        self.basket.add(item)


def harvest(items: list[str]) -> str:
    bag = Basket(len(items))
    for item in items:
        bag.add(item)
    return C.fetch("harvest")


def weigh(basket: Basket) -> int:
    return basket._count()


def tally(thing):
    return thing.add("pear")
