"""Orchestrator target management commands (`sensectl target ...`)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from sensectl import EXIT_NETWORK, EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.cache import delete_target_caches
from sensectl.commands import AppContext, make_global_options_parser, missing_subcommand, write_fields
from sensectl.config import (
    TargetConfig,
    load_config,
    normalize_orch_url,
    resolve_target_name,
    save_config,
    validate_name,
)
from sensectl.http_client import http_request, resolve_api_url
from sensectl.version_check import check_orchestrator_version

DISCOVERY_TIMEOUT = 10.0
DEFAULT_PROBE_HINT = "pass --insecure-tls for self-signed certs or --no-discover to skip probing"


def _non_empty_str(mapping: dict[str, Any], key: str) -> Optional[str]:
    value = mapping.get(key)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def probe_system_info(
    orch_url: str,
    *,
    insecure_tls: bool = False,
    timeout: float = DISCOVERY_TIMEOUT,
    hint: Optional[str] = DEFAULT_PROBE_HINT,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Probe /StackV-web/restapi/system/info on an orchestrator target.

    Returns (payload, None) on HTTP 200 with a JSON object, or (None, warning)
    when the server answers with a non-200 status or non-JSON body. Transport
    errors raise SensectlError with EXIT_NETWORK; a non-empty hint is appended
    to that error's message.
    """
    info_url, _ = resolve_api_url(orch_url, "/system/info")
    try:
        response = http_request(
            "GET",
            info_url,
            headers={"Accept": "application/json"},
            insecure_tls=insecure_tls,
            timeout=timeout,
        )
    except SensectlError as exc:
        if exc.exit_code == EXIT_NETWORK:
            message = f"{exc.message} ({hint})" if hint else exc.message
            raise SensectlError(message, EXIT_NETWORK) from exc
        raise

    if response.status != 200:
        return None, f"/StackV-web/restapi/system/info returned HTTP {response.status}"

    try:
        payload = response.json()
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "/StackV-web/restapi/system/info did not return valid JSON"

    if not isinstance(payload, dict):
        return None, "/StackV-web/restapi/system/info did not return a JSON object"
    return payload, None


def cmd_target_list(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    if args.json:
        payload = {
            "default_target": config.default_target,
            "targets": {name: target.to_dict() for name, target in sorted(config.targets.items())},
        }
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK

    if not config.targets:
        sys.stderr.write("No targets configured. Add one with: sensectl target add <name> <url>\n")
        return EXIT_OK

    for name in sorted(config.targets):
        target = config.targets[name]
        marker = "*" if config.default_target == name else " "
        writes = "yes" if target.allow_writes else "no"
        default_account = target.default_account or "-"
        line = f"{marker} {name:<20} {target.orch_url}  writes={writes}  default_account={default_account}"
        if target.deployment_name:
            line += f"  deployment={target.deployment_name}"
        sys.stdout.write(line + "\n")
    return EXIT_OK


def cmd_target_show(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    name = args.name or resolve_target_name(config)
    if not name:
        raise SensectlError("no target specified and no default target is set", EXIT_USAGE)
    validate_name("target", name)
    target = config.targets.get(name)
    if target is None:
        raise SensectlError(f"unknown target '{name}'", EXIT_USAGE)

    if args.json:
        payload = target.to_dict()
        payload["name"] = name
        payload["is_default"] = config.default_target == name
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK

    write_fields({"name": name, "default": config.default_target == name, **target.to_dict()})
    return EXIT_OK


def cmd_target_add(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("target", args.name)
    orch_url = normalize_orch_url(args.url)
    default_account = validate_name("account", args.default_account) if args.default_account else None

    config = load_config(ctx.paths.config_file)
    if name in config.targets:
        raise SensectlError(
            f"target '{name}' already exists (use 'sensectl target set {name} ...' to modify it)",
            EXIT_USAGE,
        )

    deployment_name: Optional[str] = None
    discovered: dict[str, str] = {}
    if not args.no_discover:
        info, warning = probe_system_info(orch_url, insecure_tls=args.insecure_tls)
        if warning is not None:
            sys.stderr.write(f"sensectl: warning: {warning}; saving target without discovery metadata\n")
        else:
            deployment_name = _non_empty_str(info, "deploymentName")
            for field_name in ("keycloakURL", "keycloakRealm", "keycloakCliClientID"):
                value = _non_empty_str(info, field_name)
                if value is not None:
                    discovered[field_name] = value

    config.targets[name] = TargetConfig(
        orch_url=orch_url,
        default_account=default_account,
        allow_writes=args.allow_writes,
        insecure_tls=args.insecure_tls,
        kc_check=args.kc_check,
        deployment_name=deployment_name,
    )
    if args.use:
        config.default_target = name

    save_config(ctx.paths.config_file, config)

    sys.stdout.write(f"Added target '{name}' ({orch_url}).\n")
    if deployment_name:
        sys.stdout.write(f"  deployment_name: {deployment_name}\n")
    for field_name in ("keycloakURL", "keycloakRealm", "keycloakCliClientID"):
        if field_name in discovered:
            sys.stdout.write(f"  {field_name}: {discovered[field_name]}\n")
    # --no-discover sends the orchestrator nothing, and the version check keeps it that way.
    if not args.no_discover:
        check_orchestrator_version(ctx.paths.cache_dir, name, config.targets[name], fresh=True)
    return EXIT_OK


def cmd_target_set(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("target", args.name)
    config = load_config(ctx.paths.config_file)
    target = config.targets.get(name)
    if target is None:
        raise SensectlError(f"unknown target '{name}'", EXIT_USAGE)

    changed = False
    if args.url is not None:
        target.orch_url = normalize_orch_url(args.url)
        changed = True
    if args.default_account is not None:
        if args.default_account == "":
            target.default_account = None
        else:
            target.default_account = validate_name("account", args.default_account)
        changed = True
    if args.allow_writes is not None:
        target.allow_writes = args.allow_writes
        changed = True
    if args.insecure_tls is not None:
        target.insecure_tls = args.insecure_tls
        changed = True
    if args.kc_check is not None:
        target.kc_check = args.kc_check
        changed = True
    if args.deployment_name is not None:
        target.deployment_name = args.deployment_name.strip() or None
        changed = True

    if not changed:
        raise SensectlError("no target settings specified to update", EXIT_USAGE)

    save_config(ctx.paths.config_file, config)
    sys.stdout.write(f"Updated target '{name}'.\n")
    return EXIT_OK


def cmd_target_remove(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("target", args.name)
    config = load_config(ctx.paths.config_file)
    if name not in config.targets:
        raise SensectlError(f"unknown target '{name}'", EXIT_USAGE)

    del config.targets[name]
    if config.default_target == name:
        config.default_target = None

    save_config(ctx.paths.config_file, config)
    delete_target_caches(ctx.paths.cache_dir, name)
    sys.stdout.write(f"Removed target '{name}'.\n")
    return EXIT_OK


def cmd_target_use(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("target", args.name)
    config = load_config(ctx.paths.config_file)
    if name not in config.targets:
        raise SensectlError(f"unknown target '{name}'", EXIT_USAGE)

    config.default_target = name
    save_config(ctx.paths.config_file, config)
    sys.stdout.write(f"Default target set to '{name}'.\n")
    return EXIT_OK


def register_target_parser(subparsers: Any) -> None:
    """Register the `target` command group and its subcommands."""
    common = make_global_options_parser()
    target_parser = subparsers.add_parser(
        "target",
        parents=[common],
        help="Manage orchestrator targets.",
    )
    target_sub = target_parser.add_subparsers(dest="target_command", metavar="SUBCOMMAND")

    p_list = target_sub.add_parser("list", parents=[common], help="List configured targets.")
    p_list.add_argument("--json", action="store_true", help="Output targets as JSON.")
    p_list.set_defaults(handler=cmd_target_list)

    p_show = target_sub.add_parser("show", parents=[common], help="Show settings for one target.")
    p_show.add_argument("name", nargs="?", help="Target name (defaults to active target).")
    p_show.add_argument("--json", action="store_true", help="Output target as JSON.")
    p_show.set_defaults(handler=cmd_target_show)

    p_add = target_sub.add_parser("add", parents=[common], help="Add a new orchestrator target.")
    p_add.add_argument("name", help="Target name.")
    p_add.add_argument("url", help="Orchestrator URL (trailing /StackV-web is stripped).")
    p_add.add_argument("--default-account", default=None, help="Default account name for this target.")
    p_add.add_argument(
        "--allow-writes",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Permit non-GET/HEAD/OPTIONS calls without --allow-write (default: false).",
    )
    p_add.add_argument(
        "--insecure-tls",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Disable TLS certificate verification for this target (default: false).",
    )
    p_add.add_argument(
        "--kc-check",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Verify target Keycloak issuer before sending tokens (default: true).",
    )
    p_add.add_argument(
        "--no-discover",
        action="store_true",
        help="Skip probing /StackV-web/restapi/system/info.",
    )
    p_add.add_argument(
        "--use",
        action="store_true",
        help="Set the added target as the default target.",
    )
    p_add.set_defaults(handler=cmd_target_add)

    p_set = target_sub.add_parser("set", parents=[common], help="Update settings on an existing target.")
    p_set.add_argument("name", help="Target name.")
    p_set.add_argument("--url", default=None, help="New orchestrator URL.")
    p_set.add_argument(
        "--default-account",
        default=None,
        help="Default account name (pass empty string to clear).",
    )
    p_set.add_argument(
        "--allow-writes",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable writes without --allow-write.",
    )
    p_set.add_argument(
        "--insecure-tls",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable TLS certificate verification skip.",
    )
    p_set.add_argument(
        "--kc-check",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable Keycloak issuer verification.",
    )
    p_set.add_argument(
        "--deployment-name",
        default=None,
        help="Override stored deployment name (pass empty string to clear).",
    )
    p_set.set_defaults(handler=cmd_target_set)

    p_remove = target_sub.add_parser("remove", parents=[common], help="Remove a configured target.")
    p_remove.add_argument("name", help="Target name.")
    p_remove.set_defaults(handler=cmd_target_remove)

    p_use = target_sub.add_parser("use", parents=[common], help="Set the default target.")
    p_use.add_argument("name", help="Target name.")
    p_use.set_defaults(handler=cmd_target_use)

    target_parser.set_defaults(
        handler=lambda _args, _ctx: missing_subcommand(target_parser),
    )
