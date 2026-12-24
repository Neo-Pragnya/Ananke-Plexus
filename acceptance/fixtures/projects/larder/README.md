# larder

A small, invented pantry-stock service used as a fixture for Ananke's graph-first questions. It is synthetic:
nothing here models a real system.

- `larder.store` keeps items and stock moves in SQL tables.
- `larder.events` reacts to shelf events by their type.
- `larder.handlers` dispatches actions through a table; `larder.registry` registers commands by decorator.
- `larder.kinds` lists the item kinds every module must use; `tests/test_kinds_scan.py` enforces it.
- `larder.settings` reads configuration from the environment.
