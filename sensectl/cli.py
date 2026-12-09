"""Top-level argument parser and command dispatcher for sensectl."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional, Sequence

from sensectl import EXIT_ERROR, EXIT_OK, EXIT_USAGE, SUPPORTED_SENSE_O, SensectlError, __version__
from sensectl.commands import AppContext, make_global_options_parser
from sensectl.commands.account import register_account_parser
from sensectl.commands.api import register_api_parser
from sensectl.commands.auth import register_auth_parsers
from sensectl.commands.config_cmd import register_config_parser
from sensectl.commands.doctor import register_doctor_parser
from sensectl.commands.init_cmd import register_init_parser
from sensectl.commands.target import register_target_parser
from sensectl.config import resolve_paths


def _cmd_version(args: argparse.Namespace, _ctx: AppContext) -> int:
    if getattr(args, "json", False):
        payload = {
            "cli_version": __version__,
            "supported_sense_o": SUPPORTED_SENSE_O,
        }
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK
    sys.stdout.write(f"sensectl {__version__}\nsupported SENSE-O: {SUPPORTED_SENSE_O}\n")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level sensectl argument parser and subcommand tree."""
    parser = argparse.ArgumentParser(
        prog="sensectl",
        description="Command-line client for the SENSE Orchestrator REST API.",
    )
    parser.add_argument(
        "--config-dir",
        default=None,
        help="Override configuration directory (default: $SENSECTL_CONFIG_DIR or XDG config).",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Override cache directory (default: $SENSECTL_CACHE_DIR or XDG cache).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"sensectl {__version__} (supported SENSE-O: {SUPPORTED_SENSE_O})",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    register_api_parser(subparsers)
    register_target_parser(subparsers)
    register_account_parser(subparsers)
    register_auth_parsers(subparsers)
    register_init_parser(subparsers)
    register_doctor_parser(subparsers)
    register_config_parser(subparsers)

    common = make_global_options_parser()
    p_version = subparsers.add_parser(
        "version",
        parents=[common],
        help="Print sensectl version and supported SENSE-O range.",
    )
    p_version.add_argument("--json", action="store_true", help="Output version metadata as JSON.")
    p_version.set_defaults(handler=_cmd_version)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse arguments, dispatch the command handler, and return the exit code."""
    parser = build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list:
        parser.print_help(sys.stderr)
        return EXIT_USAGE

    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        if exc.code is None:
            return EXIT_OK
        if isinstance(exc.code, int):
            return exc.code
        return EXIT_ERROR
    except SensectlError as exc:
        sys.stderr.write(f"sensectl: {exc.message}\n")
        return exc.exit_code

    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE

    paths = resolve_paths(config_dir=args.config_dir, cache_dir=args.cache_dir)
    ctx = AppContext(paths=paths)
    try:
        return int(handler(args, ctx))
    except SensectlError as exc:
        sys.stderr.write(f"sensectl: {exc.message}\n")
        return exc.exit_code
    except KeyboardInterrupt:
        sys.stderr.write("sensectl: interrupted\n")
        return 130
