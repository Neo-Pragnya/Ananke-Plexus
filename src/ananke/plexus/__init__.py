"""Public package surface for Ananke Plexus.

``Ananke`` is resolved on first use, so importing a light module such as ``ananke.plexus.guard`` (a hook that must
start in milliseconds) does not load the API layer and pydantic.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ananke.plexus.version import __version__

if TYPE_CHECKING:
    from ananke.plexus.api import Ananke

__all__ = ["Ananke", "__version__"]


def __getattr__(name: str) -> Any:
    if name == "Ananke":
        from ananke.plexus.api import Ananke

        return Ananke
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
