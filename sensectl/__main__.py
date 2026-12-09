"""Module and zipapp entry point for sensectl."""

from __future__ import annotations

from sensectl.cli import main


def entrypoint() -> None:
    """Invoke the CLI and exit with its integer status code."""
    raise SystemExit(main())


if __name__ == "__main__":
    entrypoint()
