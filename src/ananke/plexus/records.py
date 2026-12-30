"""``record``: a frozen dataclass without the import of :mod:`dataclasses`. Standard library only.

The guard runs before every tool call. ``dataclasses`` brings ``inspect``, ``ast``, ``dis`` and about twelve more
files into each start, and on a machine whose disk is busy every file read is a wait. ``record`` gives the few
classes on the guard's path the same behaviour: fields from the annotations, positional and keyword arguments,
defaults, equality, a hash, a repr, no assignment. ``dataclasses.replace``, ``fields`` and ``asdict`` work on them
too: the field table is built the first time one of those asks for it. A type checker reads it as a frozen dataclass.
"""

from __future__ import annotations

TYPE_CHECKING = (
    False  # a type checker takes this name as true; ``typing`` itself is one more file at start-up
)
if TYPE_CHECKING:
    from typing import Any, TypeVar, dataclass_transform

    T = TypeVar("T")

    def fresh(make: Any) -> Any: ...

    @dataclass_transform(frozen_default=True)
    def record(cls: type[T]) -> type[T]: ...


_MISSING = object()


class _Fresh:
    """A default made anew for each instance: ``raw: Mapping[str, Any] = fresh(dict)``."""

    def __init__(self, make: Any) -> None:
        self.make = make


class _Fields:
    """``__dataclass_fields__``, made on first use from a real dataclass with the same fields."""

    def __get__(self, instance: Any, owner: Any) -> Any:
        import dataclasses

        body: dict[str, Any] = {"__annotations__": dict(owner.__annotations__)}
        for name, value in owner.__record_defaults__.items():
            made = isinstance(value, _Fresh)
            body[name] = dataclasses.field(default_factory=value.make) if made else value
        found: Any = dataclasses.dataclass(frozen=True)(type(owner.__name__, (), body))
        owner.__dataclass_fields__ = found.__dataclass_fields__
        return owner.__dataclass_fields__


def _record(cls: Any) -> Any:
    """Make ``cls`` a frozen record of its annotated fields (no inheritance of fields, no ``__post_init__``)."""
    names = tuple(cls.__annotations__)
    defaults = {n: cls.__dict__[n] for n in names if n in cls.__dict__}

    def __init__(self: Any, *args: Any, **given: Any) -> None:
        if len(args) > len(names):
            raise TypeError(f"{cls.__name__}() takes {len(names)} arguments, {len(args)} given")
        values = dict(zip(names, args, strict=False))
        for name, value in given.items():
            if name not in names or name in values:
                raise TypeError(f"{cls.__name__}() got an unexpected or repeated argument {name!r}")
            values[name] = value
        for name in names:
            value = values.get(name, _MISSING)
            if value is _MISSING:
                value = defaults.get(name, _MISSING)
                if value is _MISSING:
                    raise TypeError(f"{cls.__name__}() needs the argument {name!r}")
                if isinstance(value, _Fresh):
                    value = value.make()
            object.__setattr__(self, name, value)

    def key(self: Any) -> tuple[Any, ...]:
        return tuple(getattr(self, name) for name in names)

    def __eq__(self: Any, other: object) -> Any:
        return key(self) == key(other) if other.__class__ is self.__class__ else NotImplemented

    def __hash__(self: Any) -> int:
        return hash(key(self))

    def __repr__(self: Any) -> str:
        return f"{cls.__qualname__}({', '.join(f'{n}={getattr(self, n)!r}' for n in names)})"

    def __setattr__(self: Any, name: str, value: Any) -> None:
        raise AttributeError(f"cannot assign to field {name!r}")

    def __delattr__(self: Any, name: str) -> None:
        raise AttributeError(f"cannot delete field {name!r}")

    for method in (__init__, __eq__, __hash__, __repr__, __setattr__, __delattr__):
        method.__qualname__ = f"{cls.__qualname__}.{method.__name__}"
        setattr(cls, method.__name__, method)
    setattr(cls, "__match_args__", names)  # noqa: B010 - a type checker holds this name to be set by it alone
    cls.__record_defaults__ = defaults
    cls.__dataclass_fields__ = _Fields()
    return cls


if not TYPE_CHECKING:
    fresh, record = _Fresh, _record
