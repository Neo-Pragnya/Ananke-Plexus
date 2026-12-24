"""A decorator registry of named maintenance commands."""

from collections.abc import Callable

COMMANDS: dict[str, Callable[..., object]] = {}


def command(name: str) -> Callable[[Callable[..., object]], Callable[..., object]]:
    """Register a function as the maintenance command ``name``."""

    def register(fn: Callable[..., object]) -> Callable[..., object]:
        COMMANDS[name] = fn
        return fn

    return register


def run_command(name: str, *args: object) -> object:
    """Run a registered maintenance command by name."""
    return COMMANDS[name](*args)
