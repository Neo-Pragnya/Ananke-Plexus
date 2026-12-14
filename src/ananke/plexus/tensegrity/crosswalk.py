"""The crosswalk: who owns each decision of the integration and how far its evidence goes.

``crosswalk.yaml`` (next to this file, shipped in the wheel) is a ``models.Crosswalk``. :func:`check` resolves
each row's ``test_id`` against the repository's tests and reports:

- ``ownership_ambiguity`` when two different owners claim one ``decision`` (the check fails rather than listing a
  verified capability twice);
- ``unresolved_test`` when a row above ``specified`` names no resolvable ``test_id``: its effective maturity
  becomes ``specified`` and the reason is added to ``missing_evidence``;
- ``missing_fixture`` when ``fixture_sha256`` does not match the vendored fixture digest file.

Needs neither package. Owner: **WP-C** (this file, ``crosswalk.yaml``, ``scripts/tensegrity_traceability.py``).
Bodies raise ``NotImplementedError("WP-C")`` until WP-C lands; signatures are frozen.
"""

from __future__ import annotations

from pathlib import Path

from ananke.plexus.tensegrity.models import Crosswalk, CrosswalkReport

CROSSWALK_FILE = Path(__file__).with_name("crosswalk.yaml")


def load_crosswalk(path: Path | None = None) -> Crosswalk:
    """Read and validate a crosswalk file (default: the shipped ``crosswalk.yaml``). Raises ``InvalidInputError``."""
    raise NotImplementedError("WP-C: crosswalk.load_crosswalk")


def check(crosswalk: Crosswalk | None = None, *, repo_root: Path | None = None) -> CrosswalkReport:
    """Check a crosswalk (default: the shipped one). ``repo_root`` is where ``tests/`` is looked up for
    ``test_id``; when None (an installed wheel without tests) every ``test_id`` is unresolvable and is reported."""
    raise NotImplementedError("WP-C: crosswalk.check")


__all__ = ["CROSSWALK_FILE", "check", "load_crosswalk"]
