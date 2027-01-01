"""Allow `python -m portal` to start the portal."""

from .run import main

if __name__ == "__main__":
    raise SystemExit(main())
