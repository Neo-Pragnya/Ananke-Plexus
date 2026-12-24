import pytest
from kiln.firing import Kiln, level


@pytest.fixture(autouse=True)
def quiet_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def warm_kiln():
    kiln = Kiln(link=None)
    level(kiln)
    return kiln
