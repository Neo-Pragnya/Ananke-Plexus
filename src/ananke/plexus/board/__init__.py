"""The board: one SQLite database in the repository's common git folder, shared by every worktree.

It holds plans, tasks, file claims with leases, watches, the usage ledger, misses, unlocks and the files outlined
per session (docs/reference/graph-first.md §1.2). :mod:`ananke.plexus.board.store` imports only the standard
library, so the guard hook can use it without loading the rest of Ananke.
"""
