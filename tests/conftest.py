"""Settings every test shares."""

from __future__ import annotations

import os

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
