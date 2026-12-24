import pytest


@pytest.fixture(autouse=True)
def fresh_shelf():
    yield
