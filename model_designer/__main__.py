"""Allow invoking the CLI via `python -m model_designer`."""

from __future__ import annotations

import sys

from model_designer.interfaces.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
