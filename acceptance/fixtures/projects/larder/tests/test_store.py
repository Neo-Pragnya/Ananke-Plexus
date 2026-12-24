import sqlite3

import pytest
from larder.errors import StockError
from larder.store import Store


def make_store():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE pantry_items (id INTEGER, name TEXT, kind TEXT, quantity INTEGER)")
    conn.execute("CREATE TABLE stock_moves (item_id INTEGER, delta INTEGER, unit TEXT)")
    conn.execute("INSERT INTO pantry_items VALUES (1, 'milk', 'dairy', 3)")
    return Store(conn)


def test_reserving_more_than_stock_is_refused():
    with pytest.raises(StockError) as caught:
        make_store().reserve_item(1, 5)
    assert caught.value.reason == "out_of_stock"


def test_a_move_updates_the_quantity():
    store = make_store()
    store.record_move(1, 2, "piece")
    assert store.load_item(1)[3] == 5
