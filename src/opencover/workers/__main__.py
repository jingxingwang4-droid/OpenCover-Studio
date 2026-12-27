"""Source entry: python -m opencover.workers <request.json>."""

from .runner import main

if __name__ == "__main__":
    raise SystemExit(main())
