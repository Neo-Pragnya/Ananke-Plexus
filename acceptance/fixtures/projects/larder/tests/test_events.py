from larder.events import emit_low_stock, on_event


def test_restocked_shelves_are_counted():
    assert on_event({"type": "shelf.restocked"}) == "count"


def test_low_stock_event_is_open():
    assert emit_low_stock(1, 2)["status"] == "open"
