"""Guided onboarding command (`sensectl init [url]`)."""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

from sensectl import EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.commands import AppContext, make_global_options_parser
from sensectl.commands.account import _is_tty, _prompt_text, keycloak_settings_from_info
from sensectl.commands.auth import cmd_auth_login
from sensectl.commands.target import _non_empty_str, probe_system_info
from sensectl.config import (
    DEFAULT_KC_CLIENT_ID,
    DEFAULT_KC_REALM,
    AccountConfig,
    Config,
    TargetConfig,
    load_config,
    normalize_orch_url,
    save_config,
    validate_name,
)
from sensectl.cache import delete_version_check
from sensectl.keycloak import INTERACTIVE_GRANTS
from sensectl.version_check import check_orchestrator_version

_INIT_PROBE_HINT = "pass --insecure-tls for self-signed certs"


def _has_desktop(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> bool:
    """Return True when a local browser is plausible: not over SSH, and a display on Linux/BSD."""
    environ = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    if environ.get("SSH_CONNECTION") or environ.get("SSH_TTY") or environ.get("SSH_CLIENT"):
        return False
    if plat == "darwin" or plat.startswith("win"):
        return True
    return bool(environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY"))


def select_grant(args: argparse.Namespace, *, interactive: bool, env: Optional[Mapping[str, str]] = None) -> str:
    """Pick pkce or device from explicit flags, else pkce on an interactive desktop and device otherwise."""
    if args.device:
        return "device"
    if args.pkce:
        return "pkce"
    return "pkce" if interactive and _has_desktop(env) else "device"


def _slug(raw: str) -> Optional[str]:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw.strip()).strip("-.").lower()
    return slug or None


def _derive_target_name(orch_url: str, deployment_name: Optional[str]) -> str:
    for candidate in (deployment_name, urlsplit(orch_url).hostname):
        if candidate:
            slug = _slug(candidate)
            if slug:
                return slug
    return "orchestrator"


def _find_target_by_url(config: Config, orch_url: str) -> Optional[str]:
    for name in sorted(config.targets):
        if config.targets[name].orch_url == orch_url:
            return name
    return None


def _with_scheme(raw: str) -> str:
    stripped = raw.strip()
    return stripped if "://" in stripped else f"https://{stripped}"


def cmd_init(args: argparse.Namespace, ctx: AppContext) -> int:
    interactive = _is_tty()

    url_raw = args.url
    if not url_raw:
        if not interactive:
            raise SensectlError("missing orchestrator URL; pass it as 'sensectl init URL'", EXIT_USAGE)
        url_raw = _prompt_text("Orchestrator URL")
    if not url_raw or not url_raw.strip():
        raise SensectlError("orchestrator URL must not be empty", EXIT_USAGE)
    orch_url = normalize_orch_url(_with_scheme(url_raw))

    target_flag = validate_name("target", args.target) if args.target else None
    account_flag = validate_name("account", args.account) if args.account else None
    grant = select_grant(args, interactive=interactive)

    config = load_config(ctx.paths.config_file)
    existing_target_name = target_flag or _find_target_by_url(config, orch_url)
    existing_target = config.targets.get(existing_target_name) if existing_target_name else None
    insecure_tls = args.insecure_tls or (existing_target.insecure_tls if existing_target else False)

    info, warning = probe_system_info(orch_url, insecure_tls=insecure_tls, hint=_INIT_PROBE_HINT)
    if info is None:
        raise SensectlError(
            f"could not discover Keycloak settings: {warning}; add the target and account by hand with "
            "'sensectl target add --no-discover' and 'sensectl account add --kc-url'",
            EXIT_USAGE,
        )
    discovered = keycloak_settings_from_info(info)
    if "kc_url" not in discovered:
        raise SensectlError(
            f"{orch_url} reported no Keycloak URL at /system/info; add the account by hand with "
            "'sensectl account add --kc-url'",
            EXIT_USAGE,
        )
    deployment_name = _non_empty_str(info, "deploymentName")

    target_name = target_flag or existing_target_name or _derive_target_name(orch_url, deployment_name)
    existing_target = config.targets.get(target_name)
    account_name = account_flag or (existing_target.default_account if existing_target else None) or f"{target_name}-user"
    validate_name("account", account_name)

    existing_account = config.accounts.get(account_name)
    if existing_account is not None and existing_account.grant not in INTERACTIVE_GRANTS:
        raise SensectlError(
            f"account '{account_name}' uses grant '{existing_account.grant}', which init does not manage; "
            "pass --account with another name",
            EXIT_USAGE,
        )

    scope = args.scope.strip() if args.scope and args.scope.strip() else None
    if existing_account is None:
        account = AccountConfig(
            grant=grant,
            kc_url=discovered["kc_url"],
            kc_realm=discovered.get("kc_realm", DEFAULT_KC_REALM),
            kc_client_id=discovered.get("kc_client_id", DEFAULT_KC_CLIENT_ID),
            kc_scope=scope,
            kc_insecure_tls=args.insecure_tls,
        )
        config.accounts[account_name] = account
    else:
        account = existing_account
        account.grant = grant
        account.kc_url = discovered["kc_url"]
        account.kc_realm = discovered.get("kc_realm", account.kc_realm)
        account.kc_client_id = discovered.get("kc_client_id", account.kc_client_id)
        if scope is not None:
            account.kc_scope = scope
        if args.insecure_tls:
            account.kc_insecure_tls = True
        if grant != "pkce":
            account.redirect_port = None

    if existing_target is None:
        config.targets[target_name] = TargetConfig(
            orch_url=orch_url,
            default_account=account_name,
            allow_writes=False,
            insecure_tls=args.insecure_tls,
            deployment_name=deployment_name,
        )
    else:
        existing_target.allow_writes = False
        existing_target.orch_url = orch_url
        existing_target.default_account = account_name
        existing_target.insecure_tls = insecure_tls
        if deployment_name is not None:
            existing_target.deployment_name = deployment_name

    config.default_target = target_name
    config.default_account = account_name
    save_config(ctx.paths.config_file, config)

    sys.stdout.write(f"Configured target '{target_name}' ({orch_url}).\n")
    if deployment_name:
        sys.stdout.write(f"  deployment_name: {deployment_name}\n")
    sys.stdout.write(
        f"Configured account '{account_name}' ({grant}, {account.kc_url}, "
        f"realm={account.kc_realm}, client={account.kc_client_id}).\n"
    )
    sys.stdout.write(f"Defaults set: target '{target_name}', account '{account_name}'.\n")

    if args.no_login:
        check_orchestrator_version(ctx.paths.cache_dir, target_name, config.targets[target_name], fresh=True)
        sys.stderr.write(f"Skipped login; sign in later with: sensectl login -a {account_name}\n")
        return EXIT_OK

    # Login runs the version check for the target; without a marker it asks the orchestrator, once.
    delete_version_check(ctx.paths.cache_dir, target_name)
    login_args = argparse.Namespace(
        target=target_name,
        account=account_name,
        no_browser=False,
        redirect_port=None,
    )
    try:
        return int(cmd_auth_login(login_args, ctx))
    except SensectlError as exc:
        sys.stderr.write(
            f"sensectl: configuration saved, but login failed; retry with: sensectl login -a {account_name}\n"
        )
        raise exc


def register_init_parser(subparsers: Any) -> None:
    """Register the `init` command."""
    common = make_global_options_parser()
    parser = subparsers.add_parser(
        "init",
        parents=[common],
        help="Configure a target and account in one step.",
        description=(
            "Probe an orchestrator, save it as a read-only target with a matching Keycloak account, make both "
            "defaults, and sign in. Re-running updates the target and account and resets the target to read-only."
        ),
    )
    parser.add_argument("url", nargs="?", default=None, help="Orchestrator URL (prompts on a terminal when omitted).")
    parser.add_argument("--target", default=None, help="Target name (default: derived from the deployment name).")
    parser.add_argument("--account", default=None, help="Account name (default: '<target>-user').")
    grant_group = parser.add_mutually_exclusive_group()
    grant_group.add_argument(
        "--pkce",
        action="store_true",
        help="Sign in with a browser (default on an interactive desktop).",
    )
    grant_group.add_argument(
        "--device",
        action="store_true",
        help="Sign in with the device code flow (default when headless or not on a terminal).",
    )
    parser.add_argument(
        "--insecure-tls",
        action="store_true",
        help="Skip TLS certificate verification for the orchestrator and its Keycloak (self-signed certs only).",
    )
    parser.add_argument("--no-login", action="store_true", help="Save the configuration without signing in.")
    parser.add_argument("--scope", default=None, help="OAuth scope for the account, such as offline_access.")
    parser.set_defaults(handler=cmd_init)
