"""Settings every test shares."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# deepeval (the eval-deepeval extra) registers a pytest plugin under the entry-point name "deepeval" that loads into
# every pytest session: it imports deepeval and its telemetry, creates a `.deepeval/` folder in the working directory
# and prints its own teardown and skip lines. No test here uses it. `addopts` in pyproject.toml keeps it out of this
# session; tests that start pytest in a child process (gates, the test runner, API tests) get the same switch through
# PYTEST_ADDOPTS. Without deepeval installed the switch does nothing. (deepeval 2.x named the plugin "plugins".)
_NO_DEEPEVAL_PLUGIN = "-p no:deepeval"
if _NO_DEEPEVAL_PLUGIN not in os.environ.get("PYTEST_ADDOPTS", ""):
    os.environ["PYTEST_ADDOPTS"] = (
        f"{os.environ.get('PYTEST_ADDOPTS', '')} {_NO_DEEPEVAL_PLUGIN}".strip()
    )


for _name in ("ANANKE_AGENT", "ANANKE_SESSION", "CLAUDE_CODE_SESSION_ID"):
    os.environ.pop(
        _name, None
    )  # a suite started by an agent is not counted, or read, as that agent


@pytest.fixture(autouse=True)
def _wall_clock_without_coverage(request: pytest.FixtureRequest) -> Iterator[None]:
    """A test marked ``wallclock`` asserts that hostile input is handled within a time budget.

    Measuring coverage slows pure-Python parsing: about threefold with the line tracer of Python 3.11, less with
    sys.monitoring on 3.12+, but enough on a slow machine to push a 1.0 s budget over at random. The budget is
    about the code, not the measurement, so coverage is paused for the length of such a test and resumed
    afterwards. The lines those tests run are covered by the ordinary tests of the same functions.
    """
    if request.node.get_closest_marker("wallclock") is None:
        yield
        return
    try:
        import coverage
    except ImportError:  # no coverage installed: nothing to pause
        yield
        return
    measuring = coverage.Coverage.current()
    if measuring is None:
        yield
        return
    measuring.stop()
    try:
        yield
    finally:
        measuring.start()
