"""Keycloak account management commands (`sensectl account ...`)."""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
from typing import Any, Optional

from sensectl import EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.cache import delete_account_caches
from sensectl.commands import AppContext, make_global_options_parser, missing_subcommand, write_fields
from sensectl.commands.target import _non_empty_str, probe_system_info
from sensectl.config import (
    DEFAULT_KC_CLIENT_ID,
    DEFAULT_KC_REALM,
    VALID_GRANTS,
    AccountConfig,
    Config,
    load_config,
    normalize_kc_url,
    resolve_account_name,
    resolve_target_name,
    save_config,
    validate_name,
)

REDACTED = "<redacted>"
_ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")


def _is_tty() -> bool:
    return bool(sys.stdin.isatty())


def _validate_env_var_name(flag_name: str, value: str) -> str:
    stripped = value.strip()
    if not _ENV_VAR_RE.match(stripped):
        raise SensectlError(
            f"{flag_name} must be a valid environment variable name, got '{value}'",
            EXIT_USAGE,
        )
    return stripped


def _parse_redirect_port(raw: str, *, allow_clear: bool = False) -> Optional[int]:
    stripped = raw.strip()
    if allow_clear and stripped in ("", "0"):
        return None
    try:
        port = int(stripped)
    except ValueError as exc:
        raise SensectlError(
            f"--redirect-port must be an integer between 1 and 65535, got '{raw}'",
            EXIT_USAGE,
        ) from exc
    if not (1 <= port <= 65535):
        raise SensectlError(
            f"--redirect-port must be an integer between 1 and 65535, got '{raw}'",
            EXIT_USAGE,
        )
    return port


def _discover_from_target(config: Config, target_name: str) -> dict[str, str]:
    validate_name("target", target_name)
    target = config.targets.get(target_name)
    if target is None:
        raise SensectlError(f"unknown target '{target_name}'", EXIT_USAGE)

    info, warning = probe_system_info(target.orch_url, insecure_tls=target.insecure_tls)
    if warning is not None:
        sys.stderr.write(f"sensectl: warning: could not discover Keycloak from target '{target_name}': {warning}\n")
        return {}
    return keycloak_settings_from_info(info)


def keycloak_settings_from_info(info: dict[str, Any]) -> dict[str, str]:
    """Extract kc_url, kc_realm, and kc_client_id from a /system/info payload, omitting missing fields."""
    discovered: dict[str, str] = {}
    kc_url = _non_empty_str(info, "keycloakURL")
    if kc_url is not None:
        if "://" not in kc_url:
            kc_url = f"https://{kc_url}"
        discovered["kc_url"] = normalize_kc_url(kc_url)
    kc_realm = _non_empty_str(info, "keycloakRealm")
    if kc_realm is not None:
        discovered["kc_realm"] = kc_realm
    kc_client_id = _non_empty_str(info, "keycloakCliClientID")
    if kc_client_id is not None:
        discovered["kc_client_id"] = kc_client_id
    return discovered


def _prompt_text(prompt: str, *, default: Optional[str] = None) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError as exc:
        raise SensectlError("aborted: missing required input", EXIT_USAGE) from exc
    if not answer and default is not None:
        return default
    return answer


def _prompt_secret(prompt: str) -> str:
    try:
        answer = getpass.getpass(f"{prompt}: ")
    except EOFError as exc:
        raise SensectlError("aborted: missing required secret input", EXIT_USAGE) from exc
    return answer


def _read_secret(label: str) -> str:
    """Read a secret from a terminal prompt, or one line of piped stdin, never from argv."""
    if _is_tty():
        value = _prompt_secret(label)
    else:
        value = sys.stdin.readline().rstrip("\r\n")
    if not value:
        raise SensectlError(f"{label} must not be empty", EXIT_USAGE)
    return value


def _check_stdin_secret_flags(args: argparse.Namespace) -> None:
    if args.password_stdin and args.client_secret_stdin and not _is_tty():
        raise SensectlError(
            "piped stdin carries one secret; pass only one of --password-stdin and --client-secret-stdin, "
            "and set the other with 'sensectl account set'",
            EXIT_USAGE,
        )
    if args.password_stdin and args.password_env:
        raise SensectlError("cannot pass both --password-stdin and --password-env", EXIT_USAGE)
    if args.client_secret_stdin and args.client_secret_env:
        raise SensectlError("cannot pass both --client-secret-stdin and --client-secret-env", EXIT_USAGE)


def _reject_secret_in_argv(flag: str, replacement: str) -> Any:
    """Build an argparse action that refuses a secret passed as a command-line value."""

    class _RejectSecretAction(argparse.Action):
        def __call__(self, parser: Any, namespace: Any, values: Any, option_string: Optional[str] = None) -> None:
            raise SensectlError(
                f"{option_string or flag} would expose the secret in process listings and shell history; "
                f"use {replacement} instead",
                EXIT_USAGE,
            )

    return _RejectSecretAction


def _add_secret_flags(parser: argparse.ArgumentParser, *, for_set: bool) -> None:
    """Register secret input flags; secrets come from a prompt, stdin, or an environment variable."""
    clear_hint = " (pass empty string to clear)." if for_set else "."
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password for grant 'password' from stdin (prompts on a terminal); "
        "stored in mode 0600 config.json.",
    )
    parser.add_argument(
        "--password-env",
        default=None,
        help="Environment variable holding the password for grant 'password'" + clear_hint,
    )
    parser.add_argument(
        "--client-secret-stdin",
        "--kc-client-secret-stdin",
        dest="client_secret_stdin",
        action="store_true",
        help="Read the Keycloak client secret from stdin (prompts on a terminal); stored in mode 0600 config.json.",
    )
    parser.add_argument(
        "--client-secret-env",
        "--kc-client-secret-env",
        dest="client_secret_env",
        default=None,
        help="Environment variable holding the Keycloak client secret" + clear_hint,
    )
    parser.add_argument(
        "--password",
        action=_reject_secret_in_argv("--password", "--password-stdin or --password-env"),
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--client-secret",
        "--kc-client-secret",
        action=_reject_secret_in_argv("--client-secret", "--client-secret-stdin or --client-secret-env"),
        help=argparse.SUPPRESS,
    )
    if for_set:
        parser.add_argument("--clear-password", action="store_true", help="Remove the stored password.")
        parser.add_argument(
            "--clear-client-secret",
            action="store_true",
            help="Remove the stored Keycloak client secret.",
        )


def _redacted_account_dict(account: AccountConfig) -> dict[str, Any]:
    data = account.to_dict()
    if "password" in data:
        data["password"] = REDACTED
    if "kc_client_secret" in data:
        data["kc_client_secret"] = REDACTED
    return data


def _validate_account_completeness(name: str, account: AccountConfig) -> None:
    if account.password is not None and account.password_env is not None:
        raise SensectlError("cannot store a password and also set --password-env", EXIT_USAGE)
    if account.kc_client_secret is not None and account.kc_client_secret_env is not None:
        raise SensectlError("cannot store a client secret and also set --client-secret-env", EXIT_USAGE)
    if account.redirect_port is not None and account.grant != "pkce":
        raise SensectlError("--redirect-port is only supported for grant 'pkce'", EXIT_USAGE)
    if account.grant == "password":
        if not account.username:
            raise SensectlError(f"account '{name}': grant 'password' requires --username", EXIT_USAGE)
        if not account.password and not account.password_env:
            raise SensectlError(
                f"account '{name}': grant 'password' requires --password-stdin or --password-env",
                EXIT_USAGE,
            )
    elif account.grant == "client_credentials":
        if not account.kc_client_secret and not account.kc_client_secret_env:
            raise SensectlError(
                f"account '{name}': grant 'client_credentials' requires --client-secret-stdin or --client-secret-env",
                EXIT_USAGE,
            )


def cmd_account_list(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    if args.json:
        payload = {
            "default_account": config.default_account,
            "accounts": {
                name: _redacted_account_dict(account)
                for name, account in sorted(config.accounts.items())
            },
        }
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK

    if not config.accounts:
        sys.stderr.write("No accounts configured. Add one with: sensectl account add <name> --grant <grant> ...\n")
        return EXIT_OK

    for name in sorted(config.accounts):
        account = config.accounts[name]
        marker = "*" if config.default_account == name else " "
        user = account.username or "-"
        line = (
            f"{marker} {name:<20} {account.grant:<18} {account.kc_url}  "
            f"realm={account.kc_realm}  client={account.kc_client_id}  user={user}"
        )
        sys.stdout.write(line + "\n")
    return EXIT_OK


def cmd_account_show(args: argparse.Namespace, ctx: AppContext) -> int:
    config = load_config(ctx.paths.config_file)
    target_name = resolve_target_name(config, flag_value=args.target)
    name = args.name or resolve_account_name(config, target_name=target_name)
    if not name:
        raise SensectlError("no account specified and no default account is set", EXIT_USAGE)
    validate_name("account", name)
    account = config.accounts.get(name)
    if account is None:
        raise SensectlError(f"unknown account '{name}'", EXIT_USAGE)

    if args.json:
        payload = _redacted_account_dict(account)
        payload["name"] = name
        payload["is_default"] = config.default_account == name
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK

    write_fields({"name": name, "default": config.default_account == name, **_redacted_account_dict(account)})
    return EXIT_OK


def cmd_account_add(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("account", args.name)
    config = load_config(ctx.paths.config_file)
    if name in config.accounts:
        raise SensectlError(
            f"account '{name}' already exists (use 'sensectl account set {name} ...' to modify it)",
            EXIT_USAGE,
        )

    _check_stdin_secret_flags(args)

    discovered: dict[str, str] = {}
    if args.target is not None:
        discovered = _discover_from_target(config, args.target)

    interactive = _is_tty()

    grant = args.grant
    if not grant:
        if interactive:
            grant = _prompt_text(f"Grant ({', '.join(VALID_GRANTS)})", default="pkce")
        else:
            raise SensectlError("missing required flag --grant (pkce, device, password, or client_credentials)", EXIT_USAGE)
    if grant not in VALID_GRANTS:
        allowed = ", ".join(VALID_GRANTS)
        raise SensectlError(f"invalid grant '{grant}' (expected one of {allowed})", EXIT_USAGE)

    kc_url_raw = args.kc_url or discovered.get("kc_url")
    if not kc_url_raw:
        if interactive:
            kc_url_raw = _prompt_text("Keycloak URL")
        else:
            raise SensectlError("missing required flag --kc-url (or pass --target to discover it)", EXIT_USAGE)
    if not kc_url_raw:
        raise SensectlError("Keycloak URL must not be empty", EXIT_USAGE)
    kc_url = normalize_kc_url(kc_url_raw)

    kc_realm = (args.kc_realm or discovered.get("kc_realm") or DEFAULT_KC_REALM).strip()
    if not kc_realm:
        raise SensectlError("Keycloak realm must not be empty", EXIT_USAGE)

    kc_client_id = (args.kc_client_id or discovered.get("kc_client_id") or DEFAULT_KC_CLIENT_ID).strip()
    if not kc_client_id:
        raise SensectlError("Keycloak client ID must not be empty", EXIT_USAGE)

    client_secret: Optional[str] = None
    client_secret_env: Optional[str] = (
        _validate_env_var_name("--client-secret-env", args.client_secret_env)
        if args.client_secret_env is not None
        else None
    )
    username: Optional[str] = args.username.strip() if args.username else None
    password: Optional[str] = None
    password_env: Optional[str] = (
        _validate_env_var_name("--password-env", args.password_env)
        if args.password_env is not None
        else None
    )
    kc_scope: Optional[str] = args.kc_scope.strip() if args.kc_scope and args.kc_scope.strip() else None
    redirect_port: Optional[int] = (
        _parse_redirect_port(args.redirect_port, allow_clear=False)
        if args.redirect_port is not None
        else None
    )

    if args.password_stdin:
        password = _read_secret("Password")
    if args.client_secret_stdin:
        client_secret = _read_secret("Keycloak client secret")

    if interactive and grant == "password":
        if not username:
            username = _prompt_text("Username")
        if not password and not password_env:
            password = _prompt_secret("Password")
    if interactive and grant == "client_credentials" and not client_secret and not client_secret_env:
        client_secret = _prompt_secret("Keycloak client secret")

    account = AccountConfig(
        grant=grant,
        kc_url=kc_url,
        kc_realm=kc_realm,
        kc_client_id=kc_client_id,
        kc_client_secret=client_secret,
        kc_client_secret_env=client_secret_env,
        username=username,
        password=password,
        password_env=password_env,
        kc_scope=kc_scope,
        kc_insecure_tls=args.kc_insecure_tls,
        redirect_port=redirect_port,
    )
    _validate_account_completeness(name, account)

    config.accounts[name] = account
    if args.use:
        config.default_account = name
    save_config(ctx.paths.config_file, config)

    sys.stdout.write(f"Added account '{name}' ({grant}, {kc_url}, realm={kc_realm}, client={kc_client_id}).\n")
    return EXIT_OK


def cmd_account_set(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("account", args.name)
    config = load_config(ctx.paths.config_file)
    account = config.accounts.get(name)
    if account is None:
        raise SensectlError(f"unknown account '{name}'", EXIT_USAGE)

    _check_stdin_secret_flags(args)
    if args.password_stdin and args.clear_password:
        raise SensectlError("cannot pass both --password-stdin and --clear-password", EXIT_USAGE)
    if args.client_secret_stdin and args.clear_client_secret:
        raise SensectlError("cannot pass both --client-secret-stdin and --clear-client-secret", EXIT_USAGE)

    changed = False
    if args.target is not None:
        discovered = _discover_from_target(config, args.target)
        if "kc_url" in discovered and args.kc_url is None:
            account.kc_url = discovered["kc_url"]
            changed = True
        if "kc_realm" in discovered and args.kc_realm is None:
            account.kc_realm = discovered["kc_realm"]
            changed = True
        if "kc_client_id" in discovered and args.kc_client_id is None:
            account.kc_client_id = discovered["kc_client_id"]
            changed = True

    if args.grant is not None:
        account.grant = args.grant
        if account.grant != "pkce" and args.redirect_port is None:
            account.redirect_port = None
        changed = True

    if args.kc_url is not None:
        account.kc_url = normalize_kc_url(args.kc_url)
        changed = True
    if args.kc_realm is not None:
        realm = args.kc_realm.strip()
        if not realm:
            raise SensectlError("--kc-realm must not be empty", EXIT_USAGE)
        account.kc_realm = realm
        changed = True
    if args.kc_client_id is not None:
        client_id = args.kc_client_id.strip()
        if not client_id:
            raise SensectlError("--kc-client-id must not be empty", EXIT_USAGE)
        account.kc_client_id = client_id
        changed = True

    if args.client_secret_stdin:
        account.kc_client_secret = _read_secret("Keycloak client secret")
        account.kc_client_secret_env = None
        changed = True
    if args.clear_client_secret:
        account.kc_client_secret = None
        changed = True
    if args.client_secret_env is not None:
        if args.client_secret_env == "":
            account.kc_client_secret_env = None
        else:
            account.kc_client_secret_env = _validate_env_var_name("--client-secret-env", args.client_secret_env)
            account.kc_client_secret = None
        changed = True

    if args.username is not None:
        account.username = args.username.strip() or None
        changed = True
    if args.password_stdin:
        account.password = _read_secret("Password")
        account.password_env = None
        changed = True
    if args.clear_password:
        account.password = None
        changed = True
    if args.password_env is not None:
        if args.password_env == "":
            account.password_env = None
        else:
            account.password_env = _validate_env_var_name("--password-env", args.password_env)
            account.password = None
        changed = True

    if args.kc_scope is not None:
        account.kc_scope = args.kc_scope.strip() or None
        changed = True
    if args.kc_insecure_tls is not None:
        account.kc_insecure_tls = args.kc_insecure_tls
        changed = True
    if args.redirect_port is not None:
        account.redirect_port = _parse_redirect_port(args.redirect_port, allow_clear=True)
        changed = True

    if not changed:
        raise SensectlError("no account settings specified to update", EXIT_USAGE)

    _validate_account_completeness(name, account)
    save_config(ctx.paths.config_file, config)
    sys.stdout.write(f"Updated account '{name}'.\n")
    return EXIT_OK


def cmd_account_remove(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("account", args.name)
    config = load_config(ctx.paths.config_file)
    if name not in config.accounts:
        raise SensectlError(f"unknown account '{name}'", EXIT_USAGE)

    del config.accounts[name]
    if config.default_account == name:
        config.default_account = None
    cleared_targets = sorted(t for t, target in config.targets.items() if target.default_account == name)
    for target_name in cleared_targets:
        config.targets[target_name].default_account = None

    save_config(ctx.paths.config_file, config)
    delete_account_caches(ctx.paths.cache_dir, name)
    sys.stdout.write(f"Removed account '{name}'.\n")
    if cleared_targets:
        sys.stdout.write(f"Cleared it as the default account on target(s): {', '.join(cleared_targets)}.\n")
    return EXIT_OK


def cmd_account_use(args: argparse.Namespace, ctx: AppContext) -> int:
    name = validate_name("account", args.name)
    config = load_config(ctx.paths.config_file)
    if name not in config.accounts:
        raise SensectlError(f"unknown account '{name}'", EXIT_USAGE)

    config.default_account = name
    save_config(ctx.paths.config_file, config)
    sys.stdout.write(f"Default account set to '{name}'.\n")
    return EXIT_OK


def register_account_parser(subparsers: Any) -> None:
    """Register the `account` command group and its subcommands."""
    common = make_global_options_parser()
    account_parser = subparsers.add_parser(
        "account",
        parents=[common],
        help="Manage Keycloak accounts.",
    )
    account_sub = account_parser.add_subparsers(dest="account_command", metavar="SUBCOMMAND")

    p_list = account_sub.add_parser("list", parents=[common], help="List configured accounts.")
    p_list.add_argument("--json", action="store_true", help="Output accounts as JSON (secrets redacted).")
    p_list.set_defaults(handler=cmd_account_list)

    p_show = account_sub.add_parser("show", parents=[common], help="Show settings for one account.")
    p_show.add_argument("name", nargs="?", help="Account name (defaults to active account).")
    p_show.add_argument("-t", "--target", default=None, help="Target used to resolve default account.")
    p_show.add_argument("--json", action="store_true", help="Output account as JSON (secrets redacted).")
    p_show.set_defaults(handler=cmd_account_show)

    p_add = account_sub.add_parser("add", parents=[common], help="Add a new Keycloak account.")
    p_add.add_argument("name", help="Account name.")
    p_add.add_argument(
        "--grant",
        default=None,
        choices=VALID_GRANTS,
        help="OAuth/OIDC grant type (pkce, device, password, client_credentials).",
    )
    p_add.add_argument(
        "-t",
        "--target",
        default=None,
        help="Seed Keycloak URL, realm, and client ID by probing a configured target.",
    )
    p_add.add_argument("--kc-url", default=None, help="Keycloak base URL.")
    p_add.add_argument(
        "--kc-realm",
        default=None,
        help=f"Keycloak realm (default: discovered from --target or '{DEFAULT_KC_REALM}').",
    )
    p_add.add_argument(
        "--kc-client-id",
        default=None,
        help=f"Keycloak client ID (default: discovered from --target or '{DEFAULT_KC_CLIENT_ID}').",
    )
    p_add.add_argument("--username", default=None, help="Username for grant 'password'.")
    _add_secret_flags(p_add, for_set=False)
    p_add.add_argument(
        "--kc-scope",
        "--scope",
        dest="kc_scope",
        default=None,
        help="Optional OIDC scope (for example 'offline_access').",
    )
    p_add.add_argument(
        "--kc-insecure-tls",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Disable TLS certificate verification for Keycloak (default: false).",
    )
    p_add.add_argument(
        "--redirect-port",
        default=None,
        help="Fixed 127.0.0.1 loopback port for grant 'pkce' (default: ephemeral).",
    )
    p_add.add_argument("--use", action="store_true", help="Set the added account as the default account.")
    p_add.set_defaults(handler=cmd_account_add)

    p_set = account_sub.add_parser("set", parents=[common], help="Update settings on an existing account.")
    p_set.add_argument("name", help="Account name.")
    p_set.add_argument("--grant", default=None, choices=VALID_GRANTS, help="New grant type.")
    p_set.add_argument("-t", "--target", default=None, help="Re-seed Keycloak settings from a configured target.")
    p_set.add_argument("--kc-url", default=None, help="New Keycloak base URL.")
    p_set.add_argument("--kc-realm", default=None, help="New Keycloak realm.")
    p_set.add_argument("--kc-client-id", default=None, help="New Keycloak client ID.")
    p_set.add_argument("--username", default=None, help="New username (pass empty string to clear).")
    _add_secret_flags(p_set, for_set=True)
    p_set.add_argument(
        "--kc-scope",
        "--scope",
        dest="kc_scope",
        default=None,
        help="New OIDC scope (pass empty string to clear).",
    )
    p_set.add_argument(
        "--kc-insecure-tls",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable or disable TLS certificate verification skip for Keycloak.",
    )
    p_set.add_argument(
        "--redirect-port",
        default=None,
        help="Fixed loopback port for 'pkce' (pass '' or '0' to reset to ephemeral).",
    )
    p_set.set_defaults(handler=cmd_account_set)

    p_remove = account_sub.add_parser("remove", parents=[common], help="Remove a configured account.")
    p_remove.add_argument("name", help="Account name.")
    p_remove.set_defaults(handler=cmd_account_remove)

    p_use = account_sub.add_parser("use", parents=[common], help="Set the default account.")
    p_use.add_argument("name", help="Account name.")
    p_use.set_defaults(handler=cmd_account_use)

    account_parser.set_defaults(handler=lambda _args, _ctx: missing_subcommand(account_parser))
