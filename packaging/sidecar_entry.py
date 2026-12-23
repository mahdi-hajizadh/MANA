"""PyInstaller entrypoint avoiding relative-import failure in mana_sidecar.__main__."""

from mana_sidecar.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
