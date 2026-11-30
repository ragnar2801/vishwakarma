"""Allow invoking the CLI via `python -m vishwakarma`."""

from __future__ import annotations

import sys

from vishwakarma.interfaces.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
