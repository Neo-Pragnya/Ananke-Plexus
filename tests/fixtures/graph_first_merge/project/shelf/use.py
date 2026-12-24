from shelf import stock
from shelf.stock import is_rooted as rooted


def check(paths):
    first = stock.is_rooted(paths[0])
    second = stock.is_rooted(paths[1])
    return first and second and rooted(paths[2])


def peek(store):
    return store._memo


def patch(monkeypatch):
    monkeypatch.setattr(stock, "is_rooted", lambda p: True)
