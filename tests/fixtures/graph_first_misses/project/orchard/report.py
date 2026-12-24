"""Calls through the re-exported names."""

from orchard import facade


def summary() -> str:
    facade.put("summary", "ok")
    return facade.fetch("summary")
