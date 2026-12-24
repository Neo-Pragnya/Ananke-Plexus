"""Shelves: one more read of the connection outside firing.py."""

from kiln.firing import Kiln


def stack(kiln: Kiln):
    rows = kiln._link.execute("select id from shelves")
    return list(rows)
