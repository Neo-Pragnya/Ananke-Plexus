from kiln import firing
from kiln.firing import level


def _fire(batch):
    return level(batch)


def test_level_direct(warm_kiln):
    assert level(warm_kiln)


def test_through_fixture(warm_kiln):
    assert warm_kiln


def test_through_helper():
    assert _fire(None)


def test_module_call():
    assert firing.read_log("{}")
