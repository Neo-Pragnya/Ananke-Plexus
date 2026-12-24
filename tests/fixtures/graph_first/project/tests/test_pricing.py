from larder.pricing import apply_markdown, price_order


def test_markdown_halves_price_on_last_day():
    assert apply_markdown(4.0, "dairy", 0) == 2.0


def test_dry_goods_are_never_marked_down():
    assert apply_markdown(4.0, "grain", 0) == 4.0


def test_order_total_sums_lines():
    assert price_order([(1.5, 2), (2.0, 1)]) == 5.0
