from larder.commands import audit_shelves
from larder.handlers import dispatch
from larder.registry import run_command


def test_audit_finds_overfull_zones():
    assert audit_shelves({"cold": 50, "ambient": 10}) == ["cold"]


def test_audit_runs_by_name():
    assert run_command("audit", {"freezer": 30}) == ["freezer"]


def test_dispatch_rejects_unknown_actions():
    try:
        dispatch(None, "teleport", 1, 1)
    except KeyError:
        return
    raise AssertionError("expected KeyError")
