"""Module entrypoint for `python -m ananke`."""

import sys

from ananke.plexus.calls import counted
from ananke.plexus.cli.app import app


def main() -> None:
    with counted(sys.argv[1:]):
        app()


if __name__ == "__main__":
    main()
