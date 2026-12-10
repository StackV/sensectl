"""Authentication session commands (`sensectl auth ...` and top-level login/logout/whoami)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Optional

from sensectl import EXIT_AUTH, EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.commands import AppContext, make_global_options_parser, missing_subcommand
from sensectl.commands.account import _parse_redirect_port
from sensectl.config import (
    AccountConfig,
    Config,
    TargetConfig,
    load_config,
    resolve_account_name,
    resolve_target_name,
    validate_name,
)
from sensectl.keycloak import (
    INTERACTIVE_GRANTS,
    build_whoami_claims,
    decode_jwt_payload,
    get_access_token,
    get_token_entry,
    inspect_auth_status,
    login_device,
    login_pkce,
    logout_account,
    verify_target_keycloak,
)
from sensectl.version_check import check_orchestrator_version


def _resolve_target_and_account(
    config: Config,
    *,
    target_flag: Optional[str],
    account_flag: Optional[str],
) -> tuple[Optional[str], Optional[TargetConfig], str, AccountConfig]:
    target_name = resolve_target_name(config, flag_value=target_flag)
    target: Optional[TargetConfig] = None
    if target_name is not None:
        validate_name("target", target_name)
        target = config.targets.get(target_name)
        if target is None:
            raise SensectlError(f"unknown target '{target_name}'", EXIT_USAGE)

    account_name = resolve_account_name(config, flag_value=account_flag, target_name=target_name)
    if not account_name:
        raise SensectlError(
            "no account specified; pass -a NAME, set SENSECTL_ACCOUNT, or configure a default account",
            EXIT_USAGE,
        )
    validate_name("account", account_name)
    account = config.accounts.get(account_name)
    if account is None:
        raise SensectlError(f"unknown account '{account_name}'", EXIT_USAGE)

    if not target_flag and not os.environ.get("SENSECTL_TARGET"):
        target = None
    return target_name, target, account_name, account


def cmd_auth_login(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    target_name, target, account_name, account = _resolve_target_and_account(
        config,
        target_flag=args.target,
        account_flag=args.account,
    )

    if account.grant not in INTERACTIVE_GRANTS:
        raise SensectlError(
            f"account '{account_name}' uses grant '{account.grant}', which mints its own tokens; "
            "login is only for pkce and device accounts",
            EXIT_USAGE,
        )

    redirect_port = _parse_redirect_port(args.redirect_port) if args.redirect_port is not None else None
    if redirect_port is not None and account.grant != "pkce":
        raise SensectlError("--redirect-port is only supported for grant 'pkce'", EXIT_USAGE)

    if target_name is not None and target is not None:
        check_orchestrator_version(ctx.paths.cache_dir, target_name, target)
        verify_target_keycloak(ctx.paths.cache_dir, account_name, account, target_name, target)

    if account.grant == "pkce":
        entry = login_pkce(
            ctx.paths.cache_dir,
            account_name,
            account,
            no_browser=args.no_browser,
            redirect_port=redirect_port,
        )
    else:
        entry = login_device(ctx.paths.cache_dir, account_name, account)

    username = "an unnamed user"
    try:
        claims = decode_jwt_payload(entry.access_token)
        if isinstance(claims.get("preferred_username"), str) and claims["preferred_username"]:
            username = claims["preferred_username"]
    except SensectlError:
        pass

    sys.stderr.write(f"Logged in as {username} (account '{account_name}').\n")
    return EXIT_OK


def cmd_auth_logout(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    _, _, account_name, account = _resolve_target_and_account(
        config,
        target_flag=args.target,
        account_flag=args.account,
    )
    message = logout_account(ctx.paths.cache_dir, account_name, account)
    sys.stderr.write(f"{message}\n")
    return EXIT_OK


def cmd_auth_whoami(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    target_name, target, account_name, account = _resolve_target_and_account(
        config,
        target_flag=args.target,
        account_flag=args.account,
    )
    if target_name is not None and target is not None:
        check_orchestrator_version(ctx.paths.cache_dir, target_name, target)
        verify_target_keycloak(ctx.paths.cache_dir, account_name, account, target_name, target)

    token = get_access_token(ctx.paths.cache_dir, account_name, account)
    claims = build_whoami_claims(token, target_name=target_name, account_name=account_name)
    sys.stdout.write(json.dumps(claims, indent=2) + "\n")
    return EXIT_OK


def cmd_auth_token(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    target_name, target, account_name, account = _resolve_target_and_account(
        config,
        target_flag=args.target,
        account_flag=args.account,
    )
    if target_name is not None and target is not None:
        check_orchestrator_version(ctx.paths.cache_dir, target_name, target)
        verify_target_keycloak(ctx.paths.cache_dir, account_name, account, target_name, target)

    entry = get_token_entry(ctx.paths.cache_dir, account_name, account)
    if args.json:
        # Only these fields: the cache entry also holds the refresh token, which never leaves the cache.
        payload = {"access_token": entry.access_token, "token_type": "Bearer", "expires_at": int(entry.expires_at)}
        sys.stdout.write(json.dumps(payload) + "\n")
    else:
        sys.stdout.write(f"{entry.access_token}\n")
    return EXIT_OK


def cmd_auth_status(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    target_name, _, account_name, account = _resolve_target_and_account(
        config,
        target_flag=args.target,
        account_flag=args.account,
    )
    status = inspect_auth_status(
        ctx.paths.cache_dir,
        account_name,
        account,
        target_name=target_name,
    )
    if args.json:
        sys.stdout.write(json.dumps(status, indent=2) + "\n")
    else:
        sys.stdout.write(f"account: {status['account']}\n")
        if status["target"]:
            sys.stdout.write(f"target: {status['target']}\n")
        sys.stdout.write(f"grant: {status['grant']}\n")
        sys.stdout.write(f"state: {status['state']}\n")
        sys.stdout.write(f"valid: {str(status['valid']).lower()}\n")
        sys.stdout.write(f"kc_url: {status['kc_url']}\n")
        sys.stdout.write(f"kc_realm: {status['kc_realm']}\n")
        sys.stdout.write(f"kc_client_id: {status['kc_client_id']}\n")
        if status["username"]:
            sys.stdout.write(f"username: {status['username']}\n")
        if status["access_expires_at"]:
            sys.stdout.write(f"access_expires_at: {status['access_expires_at']}\n")
        if status["grant"] in INTERACTIVE_GRANTS:
            rt_state = "present" if status["refresh_token_present"] else "absent"
            sys.stdout.write(f"refresh_token: {rt_state}\n")
            if status["refresh_token_present"]:
                rt_exp = status["refresh_expires_at"] or "offline"
                sys.stdout.write(f"refresh_expires_at: {rt_exp}\n")
        sys.stdout.write(f"message: {status['message']}\n")
    return EXIT_OK if status["valid"] else EXIT_AUTH


def _add_selection_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-t", "--target", default=None, help="Target name (overrides SENSECTL_TARGET and default).")
    parser.add_argument("-a", "--account", default=None, help="Account name (overrides SENSECTL_ACCOUNT and default).")


def _configure_login_parser(parser: argparse.ArgumentParser) -> None:
    _add_selection_flags(parser)
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the PKCE authorization URL instead of launching a browser.",
    )
    parser.add_argument(
        "--redirect-port",
        default=None,
        help="Override the 127.0.0.1 loopback port for PKCE login (1-65535).",
    )
    parser.set_defaults(handler=cmd_auth_login)


def _configure_logout_parser(parser: argparse.ArgumentParser) -> None:
    _add_selection_flags(parser)
    parser.set_defaults(handler=cmd_auth_logout)


def _configure_whoami_parser(parser: argparse.ArgumentParser) -> None:
    _add_selection_flags(parser)
    parser.set_defaults(handler=cmd_auth_whoami)


def register_auth_parsers(subparsers: Any) -> None:
    """Register the `auth` command group and top-level `login`, `logout`, and `whoami` aliases."""
    common = make_global_options_parser()

    auth_parser = subparsers.add_parser(
        "auth",
        parents=[common],
        help="Manage authentication sessions and tokens.",
    )
    auth_sub = auth_parser.add_subparsers(dest="auth_command", metavar="SUBCOMMAND")

    p_login = auth_sub.add_parser("login", parents=[common], help="Sign a pkce or device account in through Keycloak.")
    _configure_login_parser(p_login)

    p_logout = auth_sub.add_parser("logout", parents=[common], help="End an account session and clear cached tokens.")
    _configure_logout_parser(p_logout)

    p_whoami = auth_sub.add_parser("whoami", parents=[common], help="Print active token claims as JSON.")
    _configure_whoami_parser(p_whoami)

    p_token = auth_sub.add_parser("token", parents=[common], help="Print the raw access token to stdout.")
    _add_selection_flags(p_token)
    p_token.add_argument(
        "--json",
        action="store_true",
        help="Print the token, its type, and its expiry in epoch seconds as one JSON object.",
    )
    p_token.set_defaults(handler=cmd_auth_token)

    p_status = auth_sub.add_parser("status", parents=[common], help="Report local session validity without network calls.")
    _add_selection_flags(p_status)
    p_status.add_argument("--json", action="store_true", help="Output session status as JSON.")
    p_status.set_defaults(handler=cmd_auth_status)

    auth_parser.set_defaults(handler=lambda _args, _ctx: missing_subcommand(auth_parser))

    # Top-level shortcuts for the three most common session commands.
    top_login = subparsers.add_parser("login", parents=[common], help="Sign a pkce or device account in through Keycloak.")
    _configure_login_parser(top_login)

    top_logout = subparsers.add_parser("logout", parents=[common], help="End an account session and clear cached tokens.")
    _configure_logout_parser(top_logout)

    top_whoami = subparsers.add_parser("whoami", parents=[common], help="Print active token claims as JSON.")
    _configure_whoami_parser(top_whoami)
