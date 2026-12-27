"""Module entrypoint for `python -m py_coverlet`."""

from __future__ import annotations

import sys

from py_coverlet.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
