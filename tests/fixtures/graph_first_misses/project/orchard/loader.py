"""A module object looked up at call time, so a patched module is honoured."""

from types import ModuleType


def _catalog() -> ModuleType:
    import orchard.catalog as catalog

    return catalog


def load() -> str:
    cat = _catalog()
    return cat.fetch("load")
