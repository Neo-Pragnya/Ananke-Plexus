"""Public package surface for the Ananke project.

``Ananke`` is resolved on first use (see :mod:`ananke.plexus`), so light modules start without the API layer.
"""

from __future__ import annotations

from ananke.plexus.version import __version__

TYPE_CHECKING = (
    False  # true for a type checker; typing itself is one more file at every start of the guard
)
if TYPE_CHECKING:
    from typing import Any

    from ananke.plexus import Ananke

__all__ = ["Ananke", "__version__"]


def __getattr__(name: str) -> Any:
    if name == "Ananke":
        from ananke.plexus.api import Ananke

        return Ananke
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
