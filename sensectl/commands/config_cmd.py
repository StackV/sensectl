"""Configuration commands (`sensectl config ...`): path, migrate, and doctor."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable, Mapping, Optional
from urllib.parse import unquote, urlsplit

from sensectl import EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.commands import AppContext, make_global_options_parser, missing_subcommand
from sensectl.commands.doctor import configure_doctor_parser
from sensectl.config import (
    DEFAULT_KC_REALM,
    AccountConfig,
    TargetConfig,
    load_config,
    normalize_kc_url,
    normalize_orch_url,
    save_config,
    validate_name,
)

LEGACY_DIR_NAME = ".sense-api"
# The key sets below are exactly TARGET_KEYS and ACCOUNT_KEYS in the retired sense-api Bash script.
LEGACY_TARGET_KEYS = frozenset({"ORCH_URL", "DEFAULT_ACCOUNT", "ALLOW_WRITES", "INSECURE_TLS", "KC_CHECK"})
LEGACY_ACCOUNT_KEYS = frozenset(
    {
        "KC_URL",
        "KC_REALM",
        "KC_CLIENT_ID",
        "KC_CLIENT_SECRET",
        "GRANT",
        "USERNAME",
        "PASSWORD",
        "KC_SCOPE",
        "KC_INSECURE_TLS",
    }
)
_LEGACY_GRANTS = ("password", "client_credentials", "device")
_SHELL_SPACE = " \t\n\v\f\r"

PY_CLIENT_SYSTEM_FILE = Path("/etc/sense-o-auth.yaml")
PY_CLIENT_HOME_FILE_NAME = ".sense-o-auth.yaml"
# YAML 1.1 plain scalars as PyYAML's safe_load, which the py-client uses, resolves them.
_YAML_NULLS = frozenset({"", "~", "null", "Null", "NULL"})
_YAML_FALSE = frozenset({"false", "False", "FALSE", "no", "No", "NO", "off", "Off", "OFF"})
_YAML_LINE_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)[ \t]*:(?:[ \t]+(.*))?\Z")
# A plain value starting with one of these is a flow collection, block scalar, anchor, alias, tag, or reserved.
_YAML_NON_SCALAR_STARTS = tuple("[{|>&*!%@`")
_TOKEN_PATH_RE = re.compile(r"(.*)/realms/([^/]+)/protocol/openid-connect/token/?\Z")


def cmd_config_path(args: argparse.Namespace, ctx: AppContext) -> int:
    if args.json:
        payload = {
            "config_dir": str(ctx.paths.config_dir),
            "config_file": str(ctx.paths.config_file),
            "cache_dir": str(ctx.paths.cache_dir),
        }
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        return EXIT_OK

    sys.stdout.write(f"config: {ctx.paths.config_file}\n")
    sys.stdout.write(f"cache: {ctx.paths.cache_dir}\n")
    return EXIT_OK


def parse_legacy_env(text: str, allowed: frozenset[str], source: str) -> dict[str, str]:
    """Parse legacy KEY=VALUE text literally: no expansion, no inline comments, one quote pair stripped.

    Every key in `allowed` is present in the result, empty when unset, as `load_env` leaves it.
    """
    values = {key: "" for key in allowed}
    for line_number, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        line = line.lstrip(_SHELL_SPACE)
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        if "=" not in line:
            # Name the line, not its text: a malformed line may still hold a password or secret.
            raise SensectlError(f"{source}: line {line_number} is not KEY=VALUE", EXIT_USAGE)
        key, value = line.split("=", 1)
        key = key.rstrip(_SHELL_SPACE)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key not in allowed:
            raise SensectlError(f"{source}: unknown key '{key}' (allowed: {' '.join(sorted(allowed))})", EXIT_USAGE)
        values[key] = value
    return values


def _legacy_true(value: str) -> bool:
    return value.lower() in ("true", "yes", "1")


def target_from_legacy(values: Mapping[str, str], source: str) -> TargetConfig:
    """Convert parsed legacy target values to a TargetConfig, as the legacy script's `load_target` reads them."""
    if not values["ORCH_URL"]:
        raise SensectlError(f"{source}: ORCH_URL is not set", EXIT_USAGE)
    default_account = values["DEFAULT_ACCOUNT"] or None
    if default_account is not None:
        validate_name("account", default_account)
    return TargetConfig(
        orch_url=normalize_orch_url(values["ORCH_URL"]),
        default_account=default_account,
        allow_writes=_legacy_true(values["ALLOW_WRITES"]),
        insecure_tls=_legacy_true(values["INSECURE_TLS"]),
        # The legacy script skips the check only when KC_CHECK is set and not truthy.
        kc_check=values["KC_CHECK"] == "" or _legacy_true(values["KC_CHECK"]),
    )


def account_from_legacy(values: Mapping[str, str], source: str) -> AccountConfig:
    """Convert parsed legacy account values to an AccountConfig, as the legacy script's `load_account` reads them."""
    grant = values["GRANT"] or "password"
    if grant not in _LEGACY_GRANTS:
        raise SensectlError(
            f"{source}: GRANT must be password, client_credentials, or device, got '{grant}'",
            EXIT_USAGE,
        )
    if not values["KC_URL"]:
        raise SensectlError(f"{source}: KC_URL is not set", EXIT_USAGE)
    if not values["KC_CLIENT_ID"]:
        raise SensectlError(f"{source}: KC_CLIENT_ID is not set", EXIT_USAGE)
    if grant == "password" and not (values["USERNAME"] and values["PASSWORD"]):
        raise SensectlError(f"{source}: GRANT=password needs USERNAME and PASSWORD", EXIT_USAGE)
    if grant == "client_credentials" and not values["KC_CLIENT_SECRET"]:
        raise SensectlError(f"{source}: GRANT=client_credentials needs KC_CLIENT_SECRET", EXIT_USAGE)
    # The legacy script reads USERNAME and PASSWORD only for GRANT=password.
    keep_login = grant == "password"
    return AccountConfig(
        grant=grant,
        kc_url=normalize_kc_url(values["KC_URL"]),
        kc_realm=values["KC_REALM"] or DEFAULT_KC_REALM,
        kc_client_id=values["KC_CLIENT_ID"],
        kc_client_secret=values["KC_CLIENT_SECRET"] or None,
        username=(values["USERNAME"] or None) if keep_login else None,
        password=(values["PASSWORD"] or None) if keep_login else None,
        kc_scope=values["KC_SCOPE"] or None,
        kc_insecure_tls=_legacy_true(values["KC_INSECURE_TLS"]),
    )


def find_legacy_home(
    explicit: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
) -> Path:
    """Locate a legacy `.sense-api` directory: explicit path, $SENSE_API_HOME, then the git checkout.

    The checkout lookup mirrors the legacy script's `resolve_home`: from a linked worktree, `git rev-parse
    --git-common-dir` leads to the main checkout, which owns the directory.
    """
    environ = os.environ if env is None else env
    here = Path.cwd() if cwd is None else cwd
    if explicit:
        path = Path(explicit).expanduser()
        nested = path / LEGACY_DIR_NAME
        if not (path / "targets").is_dir() and not (path / "accounts").is_dir() and nested.is_dir():
            return nested
        return path
    if environ.get("SENSE_API_HOME"):
        return Path(environ["SENSE_API_HOME"]).expanduser()

    common_text = ""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(here),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=10,
        )
        if completed.returncode == 0:
            common_text = completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    if common_text:
        common = (here / common_text).resolve()
        if common.name == ".git":
            return common.parent / LEGACY_DIR_NAME
    return here / LEGACY_DIR_NAME


def _legacy_files(directory: Path) -> list[Path]:
    """Return the regular `*.env` files in a directory, skipping dotfiles and `.env.example` templates."""
    if not directory.is_dir():
        return []
    return sorted(
        entry
        for entry in directory.iterdir()
        if entry.name.endswith(".env") and not entry.name.startswith(".") and entry.is_file()
    )


def find_py_client_file(
    explicit: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    home: Optional[Path] = None,
    system_file: Optional[Path] = None,
) -> Path:
    """Locate a sense-o-py-client auth file: explicit path, $SENSE_AUTH_OVERRIDE, /etc, then the home directory.

    The order after the explicit path is the py-client's own `getConfig`.
    """
    environ = os.environ if env is None else env
    if explicit:
        return Path(explicit).expanduser()
    override = environ.get("SENSE_AUTH_OVERRIDE")
    if override:
        path = Path(override).expanduser()
        if not path.is_file():
            raise SensectlError(f"SENSE_AUTH_OVERRIDE is set, but {path} is not a file", EXIT_USAGE)
        return path
    candidates = [
        PY_CLIENT_SYSTEM_FILE if system_file is None else system_file,
        (Path.home() if home is None else home) / PY_CLIENT_HOME_FILE_NAME,
    ]
    for path in candidates:
        if path.is_file():
            return path
    tried = " or ".join(str(path) for path in candidates)
    raise SensectlError(
        f"no py-client auth file at {tried}; pass its path as 'sensectl config migrate --py-client FILE'",
        EXIT_USAGE,
    )


def parse_py_client_yaml(text: str, source: str) -> tuple[dict[str, tuple[str, bool]], frozenset[str]]:
    """Read the flat `KEY: value` YAML a py-client auth file holds, without a YAML library.

    Return each top-level key's (text, quoted) pair and the set of keys whose value is not a one-line scalar. Indented
    lines belong to the key above them whose value was empty or a block scalar, so a nested value under a key sensectl
    ignores does not stop the import. Errors name the line number, never its text, since the file holds a password.
    """
    values: dict[str, tuple[str, bool]] = {}
    complex_keys: set[str] = set()
    open_key: Optional[str] = None
    for line_number, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        stripped = line.strip(" \t")
        if not stripped or stripped.startswith("#"):
            continue
        if line[0] in " \t":
            if open_key is None:
                raise SensectlError(f"{source}: line {line_number} is indented under no key", EXIT_USAGE)
            complex_keys.add(open_key)
            continue
        if stripped in ("---", "..."):
            open_key = None
            continue
        match = _YAML_LINE_RE.match(line.rstrip(" \t"))
        if match is None:
            raise SensectlError(f"{source}: line {line_number} is not KEY: value", EXIT_USAGE)
        key, value = match.group(1), match.group(2) or ""
        complex_keys.discard(key)
        open_key = None
        if value[:1] in ("'", '"'):
            values[key] = (_unquote_yaml(value, source, line_number), True)
            continue
        comment = re.search(r"[ \t]#", value)
        if comment:
            value = value[: comment.start()]
        value = value.rstrip(" \t")
        if value == "" or value.startswith(("|", ">")):
            open_key = key
        if value.startswith(_YAML_NON_SCALAR_STARTS):
            complex_keys.add(key)
        values[key] = (value, False)
    return values, frozenset(complex_keys)


def _unquote_yaml(value: str, source: str, line_number: int) -> str:
    quote = value[0]
    if quote == "'":
        match = re.match(r"'((?:[^']|'')*)'[ \t]*(?:#.*)?\Z", value)
        if match:
            return match.group(1).replace("''", "'")
    else:
        match = re.match(r'"([^"\\]*)"[ \t]*(?:#.*)?\Z', value)
        if match:
            return match.group(1)
        if "\\" in value:
            raise SensectlError(
                f"{source}: line {line_number} uses a backslash escape; write the value single-quoted instead",
                EXIT_USAGE,
            )
    raise SensectlError(f"{source}: line {line_number} has an unterminated or malformed quoted value", EXIT_USAGE)


def _py_client_value(
    values: Mapping[str, tuple[str, bool]],
    complex_keys: frozenset[str],
    key: str,
    source: str,
) -> Optional[str]:
    """Return a key's string value, or None when it is missing, null, or a plain `None`."""
    if key in complex_keys:
        raise SensectlError(f"{source}: {key} must be a one-line value", EXIT_USAGE)
    if key not in values:
        return None
    text, quoted = values[key]
    # YAML reads `None` as a string, so the py-client sends a literal "None" as the secret; it means no value.
    if not quoted and (text in _YAML_NULLS or text == "None"):
        return None
    return text


def py_client_to_config(
    values: Mapping[str, tuple[str, bool]],
    complex_keys: frozenset[str],
    source: str,
) -> tuple[TargetConfig, AccountConfig]:
    """Convert a py-client auth file to a target and the password-grant account its token request uses.

    TLS checks are off only for an explicit false `verify`, although the py-client also turns them off when the key is
    missing. The account is not linked to the target here; the caller names both.
    """

    def required(key: str) -> str:
        value = _py_client_value(values, complex_keys, key, source)
        if not value:
            raise SensectlError(f"{source}: {key} is not set", EXIT_USAGE)
        return value

    api_endpoint = required("API_ENDPOINT").strip().rstrip("/")
    if api_endpoint.endswith("/restapi"):
        api_endpoint = api_endpoint[: -len("/restapi")]
    orch_url = normalize_orch_url(api_endpoint)

    auth_endpoint = required("AUTH_ENDPOINT").strip()
    parsed = urlsplit(auth_endpoint)
    token_path = _TOKEN_PATH_RE.match(parsed.path)
    if token_path is None or parsed.query or parsed.fragment:
        raise SensectlError(
            f"{source}: AUTH_ENDPOINT is not a Keycloak token URL (.../realms/REALM/protocol/openid-connect/token)",
            EXIT_USAGE,
        )
    kc_url = normalize_kc_url(f"{parsed.scheme}://{parsed.netloc}{token_path.group(1)}")

    client_id = required("CLIENT_ID")
    username = _py_client_value(values, complex_keys, "USERNAME", source)
    password = _py_client_value(values, complex_keys, "PASSWORD", source)
    if not (username and password):
        raise SensectlError(f"{source}: USERNAME and PASSWORD must both be set", EXIT_USAGE)
    secret = _py_client_value(values, complex_keys, "SECRET", source)

    if "verify" in complex_keys:
        raise SensectlError(f"{source}: verify must be a one-line value", EXIT_USAGE)
    verify = values.get("verify")
    insecure = verify is not None and not verify[1] and verify[0] in _YAML_FALSE

    target = TargetConfig(orch_url=orch_url, insecure_tls=insecure)
    account = AccountConfig(
        grant="password",
        kc_url=kc_url,
        kc_realm=unquote(token_path.group(2)),
        kc_client_id=client_id,
        kc_client_secret=secret or None,
        username=username,
        password=password,
        kc_insecure_tls=insecure,
    )
    return target, account


def _cmd_config_migrate_py_client(args: argparse.Namespace, ctx: AppContext) -> int:
    path = find_py_client_file(args.py_client)
    if not path.is_file():
        raise SensectlError(f"no py-client auth file at {path}", EXIT_USAGE)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise SensectlError(f"{path}: could not read: {exc}", EXIT_USAGE) from exc
    values, complex_keys = parse_py_client_yaml(text, str(path))
    target, account = py_client_to_config(values, complex_keys, str(path))
    name = args.name or urlsplit(target.orch_url).hostname or ""
    validate_name("target", name)
    target.default_account = name

    config = load_config(ctx.paths.config_file)
    sys.stdout.write(f"Py-client file: {path}\n")
    existing = [f"{kind} '{name}'" for kind, store in (("target", config.targets), ("account", config.accounts))
                if name in store]
    if existing and not args.overwrite:
        sys.stdout.write(
            f"  skipped target '{name}' and account '{name}' ({' and '.join(existing)} already exists; "
            "pass --overwrite to replace, or --name to choose another name)\n"
        )
        sys.stdout.write("Imported 0, skipped 2, failed 0.\n")
        return EXIT_OK

    config.targets[name] = target
    config.accounts[name] = account
    save_config(ctx.paths.config_file, config)
    sys.stdout.write(f"  imported target '{name}'\n  imported account '{name}'\n")
    sys.stdout.write("Imported 2, skipped 0, failed 0.\n")
    sys.stdout.write(f"Config written to {ctx.paths.config_file}; the py-client file was left untouched.\n")
    if config.default_target is None:
        sys.stdout.write(f"Choose a default target with: sensectl target use {name}\n")
    return EXIT_OK


def cmd_config_migrate(args: argparse.Namespace, ctx: AppContext) -> int:
    if args.py_client is not None:
        if args.dir is not None:
            raise SensectlError("pass either a legacy DIR or --py-client, not both", EXIT_USAGE)
        return _cmd_config_migrate_py_client(args, ctx)
    if args.name is not None:
        raise SensectlError("--name applies only with --py-client", EXIT_USAGE)
    home = find_legacy_home(args.dir)
    if not home.is_dir():
        raise SensectlError(
            f"no legacy directory at {home}; pass its path as 'sensectl config migrate DIR' or set SENSE_API_HOME",
            EXIT_USAGE,
        )
    target_files = _legacy_files(home / "targets")
    account_files = _legacy_files(home / "accounts")
    if not target_files and not account_files:
        raise SensectlError(f"no targets/*.env or accounts/*.env files under {home}", EXIT_USAGE)

    config = load_config(ctx.paths.config_file)
    imported: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []
    device_accounts: list[str] = []

    def _import(
        kind: str,
        path: Path,
        allowed: frozenset[str],
        store: dict[str, Any],
        build: Callable[[Mapping[str, str], str], Any],
    ) -> None:
        name = path.name[: -len(".env")]
        label = f"{kind} '{name}'"
        try:
            validate_name(kind, name)
            if name in store and not args.overwrite:
                skipped.append(f"{label} (already exists; pass --overwrite to replace it)")
                return
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise SensectlError(f"{path}: could not read: {exc}", EXIT_USAGE) from exc
            store[name] = build(parse_legacy_env(text, allowed, str(path)), str(path))
        except SensectlError as exc:
            failed.append(f"{label}: {exc.message}")
            return
        imported.append(label)
        if kind == "account" and store[name].grant == "device":
            device_accounts.append(name)

    for path in target_files:
        _import("target", path, LEGACY_TARGET_KEYS, config.targets, target_from_legacy)
    for path in account_files:
        _import("account", path, LEGACY_ACCOUNT_KEYS, config.accounts, account_from_legacy)

    if imported:
        save_config(ctx.paths.config_file, config)

    sys.stdout.write(f"Legacy directory: {home}\n")
    for item in imported:
        sys.stdout.write(f"  imported {item}\n")
    for item in skipped:
        sys.stdout.write(f"  skipped {item}\n")
    for item in failed:
        sys.stderr.write(f"sensectl: could not import {item}\n")
    sys.stdout.write(f"Imported {len(imported)}, skipped {len(skipped)}, failed {len(failed)}.\n")
    if imported:
        sys.stdout.write(f"Config written to {ctx.paths.config_file}; the legacy files were left untouched.\n")
        if config.default_target is None:
            sys.stdout.write("Choose a default target with: sensectl target use NAME\n")
        for name in device_accounts:
            sys.stdout.write(f"Sign in again with: sensectl login -a {name}\n")
    return EXIT_USAGE if failed else EXIT_OK


def register_config_parser(subparsers: Any) -> None:
    """Register the `config` command group."""
    common = make_global_options_parser()
    config_parser = subparsers.add_parser(
        "config",
        parents=[common],
        help="Inspect and manage sensectl configuration.",
    )
    config_sub = config_parser.add_subparsers(dest="config_command", metavar="SUBCOMMAND")

    p_path = config_sub.add_parser(
        "path",
        parents=[common],
        help="Print resolved config file and cache directory paths.",
    )
    p_path.add_argument("--json", action="store_true", help="Output paths as JSON.")
    p_path.set_defaults(handler=cmd_config_path)

    p_migrate = config_sub.add_parser(
        "migrate",
        parents=[common],
        help="Import legacy .sense-api or sense-o-py-client settings into the sensectl config.",
        description=(
            "Read targets/*.env and accounts/*.env from a legacy .sense-api directory and add them to the sensectl "
            "config. Without DIR, uses $SENSE_API_HOME, then the current git checkout's .sense-api (the main "
            "checkout, from a linked worktree). With --py-client, read a sense-o-py-client sense-o-auth.yaml instead "
            "and add one target and one account. The source files are never modified."
        ),
    )
    p_migrate.add_argument("dir", nargs="?", default=None, help="Legacy .sense-api directory.")
    p_migrate.add_argument(
        "--py-client",
        nargs="?",
        const="",
        default=None,
        metavar="FILE",
        help=(
            "Import a sense-o-py-client auth file; without FILE, uses $SENSE_AUTH_OVERRIDE, then "
            "/etc/sense-o-auth.yaml, then ~/.sense-o-auth.yaml."
        ),
    )
    p_migrate.add_argument(
        "--name",
        default=None,
        help="Name for the target and account imported with --py-client (default: the orchestrator's host name).",
    )
    p_migrate.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace targets and accounts that already exist in the sensectl config.",
    )
    p_migrate.set_defaults(handler=cmd_config_migrate)

    p_doctor = config_sub.add_parser(
        "doctor",
        parents=[common],
        help="Run configuration, TLS, and auth self-checks (same as 'sensectl doctor').",
    )
    configure_doctor_parser(p_doctor)

    config_parser.set_defaults(
        handler=lambda _args, _ctx: missing_subcommand(config_parser),
    )
