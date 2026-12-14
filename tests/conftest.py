"""Settings every test shares."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator

import pytest

# deepeval 2.5.5 (the eval-deepeval extra, as locked) registers a pytest plugin under the entry-point name "plugins"
# that cannot be imported next to the locked langchain 1.x (`langchain.schema` is gone), and a plugin that fails to
# import stops pytest before it collects anything. `addopts` in pyproject.toml keeps it out of this session; tests
# that start pytest in a child process (gates, the test runner, API tests) get the same switch through
# PYTEST_ADDOPTS. Without deepeval installed the switch does nothing.
_NO_DEEPEVAL_PLUGIN = "-p no:plugins"
if _NO_DEEPEVAL_PLUGIN not in os.environ.get("PYTEST_ADDOPTS", ""):
    os.environ["PYTEST_ADDOPTS"] = (
        f"{os.environ.get('PYTEST_ADDOPTS', '')} {_NO_DEEPEVAL_PLUGIN}".strip()
    )


@pytest.fixture(autouse=True)
def _wall_clock_without_a_tracer(request: pytest.FixtureRequest) -> Iterator[None]:
    """A test marked ``wallclock`` asserts that hostile input is handled within a time budget.

    Coverage on Python 3.11 measures with a line tracer (3.12+ uses sys.monitoring), which slows pure-Python
    parsing about threefold and made these budgets fail at random on a slow machine. The budget is about the
    code, not the tracer, so the tracer is taken off for the length of such a test and put back afterwards.
    The lines those tests run are covered by the ordinary tests of the same functions.
    """
    if request.node.get_closest_marker("wallclock") is None:
        yield
        return
    tracer = sys.gettrace()
    sys.settrace(None)
    try:
        yield
    finally:
        sys.settrace(tracer)
