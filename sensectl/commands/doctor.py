"""Setup and authentication self-checks (`sensectl doctor`, `sensectl config doctor`)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import stat
import sys
from typing import Any, Optional
from urllib.parse import quote

from sensectl import EXIT_ERROR, EXIT_OK, SUPPORTED_SENSE_O, SensectlError, version_in_range
from sensectl.cache import tokens_dir
from sensectl.commands import AppContext, make_global_options_parser
from sensectl.commands.target import probe_system_info
from sensectl.config import (
    AccountConfig,
    Config,
    TargetConfig,
    load_config,
    resolve_account_name,
    resolve_target_name,
)
from sensectl.http_client import http_request, url_origin
from sensectl.keycloak import check_keycloak_issuer, inspect_auth_status
from sensectl.version_check import CHECK_TIMEOUT, bundled_cli_url, fetch_orchestrator_version

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one doctor check."""

    id: str
    status: str
    message: str
    hint: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "message": self.message, "hint": self.hint}


def _check_python() -> CheckResult:
    # sensectl cannot start below Python 3.9, so reaching this check means the runtime is supported.
    return CheckResult("python", PASS, f"Python {platform.python_version()}")


def _mode(path: Path) -> Optional[int]:
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None


def _check_config_file(config_file: Path) -> tuple[CheckResult, Optional[Config]]:
    if not config_file.exists():
        return (
            CheckResult(
                "config_file",
                WARN,
                f"no configuration file at {config_file}",
                "run: sensectl init URL",
            ),
            None,
        )
    try:
        config = load_config(config_file)
    except SensectlError as exc:
        return (
            CheckResult(
                "config_file",
                FAIL,
                exc.message,
                f"fix or delete {config_file}, then run: sensectl init URL",
            ),
            None,
        )
    return (
        CheckResult(
            "config_file",
            PASS,
            f"{config_file} is valid ({len(config.targets)} target(s), {len(config.accounts)} account(s))",
        ),
        config,
    )


def _check_config_permissions(config_file: Path) -> Optional[CheckResult]:
    if not config_file.exists():
        return None
    if os.name == "nt":
        return CheckResult("config_permissions", PASS, "file modes do not apply on this platform")
    mode = _mode(config_file)
    if mode is None:
        return CheckResult("config_permissions", FAIL, f"could not stat {config_file}")
    if mode & 0o077:
        return CheckResult(
            "config_permissions",
            FAIL,
            f"{config_file} is mode {mode:04o}, readable beyond its owner, and may hold secrets",
            f"run: chmod 600 {config_file}",
        )
    return CheckResult("config_permissions", PASS, f"{config_file} is mode {mode:04o}")


def _check_cache_permissions(cache_dir: Path) -> CheckResult:
    if not cache_dir.exists():
        return CheckResult("cache_permissions", PASS, f"{cache_dir} does not exist yet")
    if os.name == "nt":
        return CheckResult("cache_permissions", PASS, "file modes do not apply on this platform")

    loose_tokens: list[str] = []
    token_root = tokens_dir(cache_dir)
    if token_root.is_dir():
        try:
            for entry in sorted(token_root.iterdir()):
                mode = _mode(entry)
                if entry.is_file() and mode is not None and mode & 0o077:
                    loose_tokens.append(f"{entry.name} ({mode:04o})")
        except OSError:
            pass
    if loose_tokens:
        return CheckResult(
            "cache_permissions",
            FAIL,
            f"token cache file(s) readable beyond their owner: {', '.join(loose_tokens)}",
            f"run: chmod 600 {token_root}/*; chmod 700 {cache_dir}",
        )

    mode = _mode(cache_dir)
    if mode is None:
        return CheckResult("cache_permissions", FAIL, f"could not stat {cache_dir}")
    if mode & 0o077:
        return CheckResult(
            "cache_permissions",
            WARN,
            f"{cache_dir} is mode {mode:04o}; its token files are private but their names are listable",
            f"run: chmod 700 {cache_dir}",
        )
    return CheckResult("cache_permissions", PASS, f"{cache_dir} is mode {mode:04o}")


def _looks_like_tls_failure(message: str) -> bool:
    lowered = message.lower()
    return any(token in lowered for token in ("certificate", "ssl", "tls"))


def _check_target(
    target_name: str,
    target: TargetConfig,
) -> tuple[list[CheckResult], Optional[dict[str, Any]]]:
    """Check reachability, TLS, and /system/info.

    Returns the results and the /system/info payload, or None when it is missing or reports no Keycloak URL.
    """
    results: list[CheckResult] = []
    try:
        info, warning = probe_system_info(
            target.orch_url,
            insecure_tls=target.insecure_tls,
            timeout=CHECK_TIMEOUT,
            hint="",
        )
    except SensectlError as exc:
        if _looks_like_tls_failure(exc.message):
            hint = f"for a self-signed certificate, run: sensectl target set {target_name} --insecure-tls"
        else:
            hint = f"check that {target.orch_url} is correct and reachable from this host"
        results.append(CheckResult("target_reachable", FAIL, exc.message, hint))
        return results, None

    if target.insecure_tls:
        results.append(
            CheckResult(
                "target_reachable",
                WARN,
                f"{target.orch_url} is reachable, but TLS certificate verification is disabled for this target",
                f"install a trusted certificate, then run: sensectl target set {target_name} --no-insecure-tls",
            )
        )
    else:
        verified = " over verified TLS" if target.orch_url.lower().startswith("https://") else ""
        results.append(CheckResult("target_reachable", PASS, f"{target.orch_url} is reachable{verified}"))

    if info is None:
        results.append(
            CheckResult(
                "system_info",
                FAIL,
                f"{warning}",
                f"confirm {target.orch_url} is a SENSE orchestrator; check with: sensectl target show {target_name}",
            )
        )
        return results, None

    deployment = info.get("deploymentName") if isinstance(info.get("deploymentName"), str) else None
    kc_url = info.get("keycloakURL")
    if not isinstance(kc_url, str) or not kc_url.strip():
        status = FAIL if target.kc_check else WARN
        results.append(
            CheckResult(
                "system_info",
                status,
                "/system/info reported no Keycloak URL",
                "ask the orchestrator operator to set keycloakURL, or run: "
                f"sensectl target set {target_name} --no-kc-check",
            )
        )
        return results, None

    realm = info.get("keycloakRealm")
    realm_text = f", realm {realm}" if isinstance(realm, str) and realm.strip() else ", realm not reported (older orchestrator)"
    label = f"deployment {deployment}, " if deployment else ""
    results.append(CheckResult("system_info", PASS, f"/system/info answered: {label}Keycloak {kc_url}{realm_text}"))
    return results, info


def _check_orchestrator_version(target: TargetConfig) -> CheckResult:
    """Ask the orchestrator for its version, ignoring the cached answer, and compare it with the supported range."""
    version = fetch_orchestrator_version(target)
    hint = f"use the copy matched to this orchestrator: {bundled_cli_url(target)}"
    if version is None:
        return CheckResult(
            "orchestrator_version",
            WARN,
            f"{target.orch_url} did not report a readable version at /system/version, so it cannot be compared "
            f"with the supported range {SUPPORTED_SENSE_O}",
            hint,
        )
    if version_in_range(version, SUPPORTED_SENSE_O) is False:
        return CheckResult(
            "orchestrator_version",
            WARN,
            f"SENSE-O {version} is outside this sensectl's supported range {SUPPORTED_SENSE_O}",
            hint,
        )
    return CheckResult(
        "orchestrator_version",
        PASS,
        f"SENSE-O {version} is within this sensectl's supported range {SUPPORTED_SENSE_O}",
    )


def _check_keycloak_metadata(account_name: str, account: AccountConfig) -> CheckResult:
    url = f"{account.kc_url.rstrip('/')}/realms/{quote(account.kc_realm, safe='')}/.well-known/openid-configuration"
    try:
        response = http_request(
            "GET",
            url,
            headers={"Accept": "application/json"},
            insecure_tls=account.kc_insecure_tls,
            timeout=CHECK_TIMEOUT,
        )
    except SensectlError as exc:
        if _looks_like_tls_failure(exc.message):
            hint = f"for a self-signed certificate, run: sensectl account set {account_name} --kc-insecure-tls"
        else:
            hint = f"check kc_url with: sensectl account show {account_name}"
        return CheckResult("keycloak_metadata", FAIL, exc.message, hint)

    if response.status == 404:
        return CheckResult(
            "keycloak_metadata",
            FAIL,
            f"Keycloak has no realm '{account.kc_realm}' (HTTP 404 from {url})",
            f"fix the realm with: sensectl account set {account_name} --kc-realm NAME",
        )
    if response.status != 200:
        return CheckResult(
            "keycloak_metadata",
            FAIL,
            f"OIDC metadata request returned HTTP {response.status} from {url}",
            f"check kc_url and kc_realm with: sensectl account show {account_name}",
        )
    try:
        payload = response.json()
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    issuer = payload.get("issuer") if isinstance(payload, dict) else None
    if not isinstance(issuer, str) or not issuer:
        return CheckResult(
            "keycloak_metadata",
            FAIL,
            f"{url} did not return OIDC metadata with an issuer",
            f"check kc_url with: sensectl account show {account_name}",
        )
    try:
        issuer_matches = url_origin(issuer) == url_origin(account.kc_url)
    except SensectlError:
        issuer_matches = False
    if not issuer_matches:
        return CheckResult(
            "keycloak_metadata",
            WARN,
            f"Keycloak at {account.kc_url} reports issuer {issuer}",
            "tokens carry the reported issuer; make kc_url use that host if sign-in or verification fails",
        )
    return CheckResult("keycloak_metadata", PASS, f"OIDC metadata is reachable; issuer {issuer}")


def _check_issuer_match(
    target_name: str,
    target: TargetConfig,
    account_name: str,
    account: AccountConfig,
    info: dict[str, Any],
) -> CheckResult:
    if not target.kc_check:
        return CheckResult(
            "issuer_match",
            WARN,
            f"Keycloak verification is disabled for target '{target_name}'",
            f"re-enable it with: sensectl target set {target_name} --kc-check",
        )
    try:
        check_keycloak_issuer(account_name, account, target_name, info)
    except SensectlError as exc:
        fix = f"run: sensectl account set {account_name} --target {target_name}"
        return CheckResult("issuer_match", FAIL, exc.message, fix)
    return CheckResult(
        "issuer_match",
        PASS,
        f"account '{account_name}' and target '{target_name}' agree on Keycloak {account.kc_url}",
    )


def _check_session(
    ctx: AppContext,
    target_name: Optional[str],
    account_name: str,
    account: AccountConfig,
) -> CheckResult:
    status = inspect_auth_status(ctx.paths.cache_dir, account_name, account, target_name=target_name)
    state = status["state"]
    if status["valid"]:
        return CheckResult("session", PASS, str(status["message"]))
    if state == "misconfigured":
        return CheckResult(
            "session",
            FAIL,
            str(status["message"]),
            f"fix the account with: sensectl account set {account_name} ...",
        )
    return CheckResult("session", FAIL, str(status["message"]), f"run: sensectl login -a {account_name}")


def run_checks(
    ctx: AppContext,
    *,
    target_flag: Optional[str] = None,
    account_flag: Optional[str] = None,
) -> tuple[list[CheckResult], Optional[str], Optional[str]]:
    """Run every doctor check; return the results plus the resolved target and account names."""
    results: list[CheckResult] = [_check_python()]
    config_result, config = _check_config_file(ctx.paths.config_file)
    results.append(config_result)
    permissions = _check_config_permissions(ctx.paths.config_file)
    if permissions is not None:
        results.append(permissions)
    results.append(_check_cache_permissions(ctx.paths.cache_dir))
    if config is None:
        return results, None, None

    target_name = resolve_target_name(config, flag_value=target_flag)
    target: Optional[TargetConfig] = None
    info: Optional[dict[str, Any]] = None
    if target_name is None:
        results.append(CheckResult("target", WARN, "no target selected", "run: sensectl init URL"))
    elif target_name not in config.targets:
        results.append(
            CheckResult(
                "target",
                FAIL,
                f"unknown target '{target_name}'",
                "list targets with: sensectl target list",
            )
        )
        target_name = None
    else:
        target = config.targets[target_name]
        target_results, info = _check_target(target_name, target)
        results.extend(target_results)
        if target_results[0].status != FAIL:
            results.append(_check_orchestrator_version(target))

    account_name = resolve_account_name(config, flag_value=account_flag, target_name=target_name)
    account: Optional[AccountConfig] = None
    if account_name is None:
        results.append(CheckResult("account", WARN, "no account selected", "run: sensectl init URL"))
    elif account_name not in config.accounts:
        results.append(
            CheckResult(
                "account",
                FAIL,
                f"unknown account '{account_name}'",
                "list accounts with: sensectl account list",
            )
        )
        account_name = None
    else:
        account = config.accounts[account_name]

    if account is not None and account_name is not None:
        results.append(_check_keycloak_metadata(account_name, account))
        if target is not None and target_name is not None and info is not None:
            results.append(_check_issuer_match(target_name, target, account_name, account, info))
        results.append(_check_session(ctx, target_name, account_name, account))
    return results, target_name, account_name


def cmd_doctor(args: argparse.Namespace, ctx: AppContext) -> int:
    results, target_name, account_name = run_checks(ctx, target_flag=args.target, account_flag=args.account)
    counts = {PASS: 0, WARN: 0, FAIL: 0}
    for result in results:
        counts[result.status] += 1
    failed = counts[FAIL] > 0

    if args.json:
        payload = {
            "ok": not failed,
            "target": target_name,
            "account": account_name,
            "summary": {"pass": counts[PASS], "warn": counts[WARN], "fail": counts[FAIL]},
            "checks": [result.to_dict() for result in results],
        }
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        for result in results:
            sys.stdout.write(f"{result.status}  {result.id}: {result.message}\n")
            if result.hint and result.status != PASS:
                sys.stdout.write(f"      hint: {result.hint}\n")
        sys.stdout.write(f"{counts[PASS]} passed, {counts[WARN]} warning(s), {counts[FAIL]} failed\n")
    return EXIT_ERROR if failed else EXIT_OK


def configure_doctor_parser(parser: argparse.ArgumentParser) -> None:
    """Add the doctor flags and handler to a parser (shared by `doctor` and `config doctor`)."""
    parser.add_argument("-t", "--target", default=None, help="Target name (overrides SENSECTL_TARGET and default).")
    parser.add_argument("-a", "--account", default=None, help="Account name (overrides SENSECTL_ACCOUNT and default).")
    parser.add_argument("--json", action="store_true", help="Output the check results as JSON.")
    parser.set_defaults(handler=cmd_doctor)


def register_doctor_parser(subparsers: Any) -> None:
    """Register the top-level `doctor` command."""
    common = make_global_options_parser()
    parser = subparsers.add_parser(
        "doctor",
        parents=[common],
        help="Run configuration, TLS, and auth self-checks.",
        description="Check the runtime, config and cache permissions, target, Keycloak, and cached session. "
        "Exits 1 when any check fails; never opens a browser or prints a token.",
    )
    configure_doctor_parser(parser)
