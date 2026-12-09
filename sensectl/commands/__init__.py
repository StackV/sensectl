"""Shared command helpers for sensectl subcommands."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import sys
from typing import Any, Mapping

from sensectl import EXIT_USAGE
from sensectl.config import AppPaths


@dataclass(frozen=True)
class AppContext:
    """Execution context passed from cli.py to every command handler."""

    paths: AppPaths


def missing_subcommand(parser: argparse.ArgumentParser) -> int:
    """Print a command group's help to stderr and return the usage exit code."""
    parser.print_help(sys.stderr)
    return EXIT_USAGE


def make_global_options_parser() -> argparse.ArgumentParser:
    """Return a parent parser that allows global path flags after a subcommand."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--config-dir",
        default=argparse.SUPPRESS,
        help="Override configuration directory (default: $SENSECTL_CONFIG_DIR or XDG config).",
    )
    parent.add_argument(
        "--cache-dir",
        default=argparse.SUPPRESS,
        help="Override cache directory (default: $SENSECTL_CACHE_DIR or XDG cache).",
    )
    return parent


def write_fields(fields: Mapping[str, Any]) -> None:
    """Print one `key: value` line per field to stdout, with booleans in lowercase."""
    for key, value in fields.items():
        text = str(value).lower() if isinstance(value, bool) else value
        sys.stdout.write(f"{key}: {text}\n")
