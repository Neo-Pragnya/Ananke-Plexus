from kiln.shelf import stack


def test_stack(warm_kiln):
    assert stack(warm_kiln) == []
