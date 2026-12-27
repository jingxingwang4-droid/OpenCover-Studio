"""PyInstaller entry for the same dispatcher used by source builds."""

from opencover.workers.runner import main

if __name__ == "__main__":
    raise SystemExit(main())
