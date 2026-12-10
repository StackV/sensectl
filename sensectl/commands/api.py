"""Direct REST API request command (`sensectl api`) with read-only write guard."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Optional, Sequence
from urllib.parse import urlsplit

from sensectl import EXIT_AUTH, EXIT_ERROR, EXIT_OK, EXIT_USAGE, EXIT_WRITE_REFUSED, SensectlError
from sensectl.commands import AppContext, make_global_options_parser
from sensectl.config import (
    TargetConfig,
    load_config,
    resolve_account_name,
    resolve_target_name,
    validate_name,
)
from sensectl.http_client import BodyInput, HttpResponse, http_request, resolve_api_url
from sensectl.keycloak import get_access_token, verify_target_keycloak
from sensectl.version_check import check_orchestrator_version

READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# 304 Not Modified is absent: it answers a conditional request and carries no Location.
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
# WildFly sends an unauthenticated REST request here instead of answering 401.
_OIDC_LOGIN_PATH = "/protocol/openid-connect/auth"
_METHOD_RE = re.compile(r"^[A-Z][A-Z0-9_-]*\Z")


def _normalize_method(raw_method: str) -> str:
    method = raw_method.strip().upper()
    if not method or not _METHOD_RE.match(method):
        raise SensectlError(f"invalid HTTP method '{raw_method}'", EXIT_USAGE)
    return method


def guard_write(
    method: str,
    target_name: str,
    target: TargetConfig,
    *,
    allow_write: bool,
) -> None:
    """Refuse non-read-only HTTP methods unless the target or CLI flag permits writes."""
    if method in READ_ONLY_METHODS:
        return
    if target.allow_writes or allow_write:
        return
    raise SensectlError(
        f"target '{target_name}' is read-only (allow_writes is false); {method} refused. "
        f"Pass --allow-write only with explicit approval, or enable writes with "
        f"'sensectl target set {target_name} --allow-writes'.",
        EXIT_WRITE_REFUSED,
    )


def _positive_seconds(raw: str) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected a number of seconds, got '{raw}'") from exc
    if not value > 0:
        raise argparse.ArgumentTypeError(f"expected a positive number of seconds, got '{raw}'")
    return value


def _parse_headers(raw_headers: Sequence[str]) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for raw in raw_headers:
        if any(ch in raw for ch in ("\r", "\n", "\x00")):
            raise SensectlError(f"header contains control characters: {raw!r}", EXIT_USAGE)
        if ":" not in raw:
            raise SensectlError(f"invalid header '{raw}' (expected 'Name: Value')", EXIT_USAGE)
        name, value = raw.split(":", 1)
        clean_name = name.strip()
        clean_value = value.strip()
        if not clean_name or any(ch.isspace() for ch in clean_name):
            raise SensectlError(f"invalid header name in '{raw}'", EXIT_USAGE)
        parsed.append((clean_name, clean_value))
    return parsed


def _parse_query_params(raw_queries: Sequence[str]) -> list[tuple[str, str]]:
    parsed: list[tuple[str, str]] = []
    for raw in raw_queries:
        if "=" not in raw:
            raise SensectlError(f"invalid query parameter '{raw}' (expected 'KEY=VALUE')", EXIT_USAGE)
        key, value = raw.split("=", 1)
        if not key:
            raise SensectlError(f"invalid query parameter '{raw}' (key must not be empty)", EXIT_USAGE)
        parsed.append((key, value))
    return parsed


def _validate_data_file(raw_data: Optional[str]) -> Optional[Path]:
    if raw_data is None or raw_data == "@-" or not raw_data.startswith("@"):
        return None
    file_arg = raw_data[1:]
    if not file_arg:
        raise SensectlError("data file path must not be empty after '@'", EXIT_USAGE)
    file_path = Path(file_arg)
    if not file_path.is_file():
        raise SensectlError(f"no such data file: {file_arg}", EXIT_USAGE)
    return file_path


def _load_request_body(raw_data: Optional[str], data_file: Optional[Path]) -> Optional[BodyInput]:
    if raw_data is None:
        return None
    if raw_data == "@-":
        return getattr(sys.stdin, "buffer", sys.stdin)
    if data_file is not None:
        try:
            return data_file.read_bytes()
        except OSError as exc:
            raise SensectlError(f"could not read data file '{data_file}': {exc}", EXIT_USAGE) from exc
    return raw_data.encode("utf-8")


def _build_request_headers(
    user_headers: Sequence[tuple[str, str]],
    *,
    has_data: bool,
    token: Optional[str],
) -> list[tuple[str, str]]:
    lower_names = {name.lower() for name, _ in user_headers}
    headers: list[tuple[str, str]] = []
    if "accept" not in lower_names:
        headers.append(("Accept", "application/json"))
    headers.extend(user_headers)
    if has_data and "content-type" not in lower_names:
        headers.append(("Content-Type", "application/json"))
    if token is not None:
        headers.append(("Authorization", f"Bearer {token}"))
    return headers


def _is_json_content_type(content_type: Optional[str]) -> bool:
    if not content_type:
        return False
    media_type = content_type.split(";", 1)[0].strip().lower()
    return "json" in media_type


def _write_raw_stdout(data: bytes) -> None:
    if not data:
        return
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        sys.stdout.flush()
        buffer.write(data)
        buffer.flush()
    else:
        sys.stdout.write(data.decode("utf-8", errors="replace"))


def _write_response_body(response: HttpResponse, *, raw: bool) -> None:
    if not response.body:
        return
    if not raw and _is_json_content_type(response.get_header("content-type")):
        try:
            parsed = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            _write_raw_stdout(response.body)
            return
        sys.stdout.write(json.dumps(parsed, indent=2) + "\n")
        return
    _write_raw_stdout(response.body)


def cmd_api(args: argparse.Namespace, ctx: AppContext) -> int:
    """Execute `sensectl api [options] METHOD PATH`."""
    config = load_config(ctx.paths.config_file)
    target_name = resolve_target_name(config, flag_value=args.target)
    if not target_name:
        raise SensectlError(
            "no target specified; pass -t NAME, set SENSECTL_TARGET, or configure a default target",
            EXIT_USAGE,
        )
    validate_name("target", target_name)
    target = config.targets.get(target_name)
    if target is None:
        raise SensectlError(f"unknown target '{target_name}'", EXIT_USAGE)

    method = _normalize_method(args.method)
    # Enforce the write guard before any request, the version check included.
    guard_write(method, target_name, target, allow_write=args.allow_write)

    user_headers = _parse_headers(args.header)
    query_params = _parse_query_params(args.query)
    full_url, request_target = resolve_api_url(target.orch_url, args.path, query_params=query_params)
    data_file = _validate_data_file(args.data)
    check_orchestrator_version(ctx.paths.cache_dir, target_name, target)

    token: Optional[str] = None
    if args.anon:
        account_label = "anon"
    else:
        account_name = resolve_account_name(config, flag_value=args.account, target_name=target_name)
        if not account_name:
            raise SensectlError(
                f"no account specified; pass -a NAME, set SENSECTL_ACCOUNT, "
                f"or set a default account on target '{target_name}'",
                EXIT_USAGE,
            )
        validate_name("account", account_name)
        account = config.accounts.get(account_name)
        if account is None:
            raise SensectlError(f"unknown account '{account_name}'", EXIT_USAGE)

        verify_target_keycloak(ctx.paths.cache_dir, account_name, account, target_name, target)
        token = get_access_token(ctx.paths.cache_dir, account_name, account)
        account_label = account_name

    body = _load_request_body(args.data, data_file)
    headers = _build_request_headers(user_headers, has_data=args.data is not None, token=token)
    response = http_request(
        method,
        full_url,
        headers=headers,
        data=body,
        insecure_tls=target.insecure_tls,
        timeout=args.timeout,
    )

    if not args.quiet:
        sys.stderr.write(
            f"HTTP {response.status} {method} {request_target} ({response.elapsed:.3f}s) "
            f"[target={target_name} account={account_label}]\n"
        )

    if args.include:
        reason_suffix = f" {response.reason}" if response.reason else ""
        sys.stderr.write(f"HTTP/1.1 {response.status}{reason_suffix}\n")
        for key, value in response.headers:
            sys.stderr.write(f"{key}: {value}\n")
        sys.stderr.write("\n")

    _write_response_body(response, raw=args.raw)
    return _exit_code_for(response)


def _exit_code_for(response: HttpResponse) -> int:
    """Map an HTTP response to an exit code; a redirect is never followed, so it never counts as success."""
    if response.status in _REDIRECT_STATUSES:
        location = response.get_header("location") or ""
        if urlsplit(location).path.endswith(_OIDC_LOGIN_PATH):
            sys.stderr.write(
                "sensectl: the orchestrator redirected to a Keycloak login page, so the request was not "
                "authenticated; run 'sensectl whoami' to check the session\n"
            )
            return EXIT_AUTH
        sys.stderr.write(f"sensectl: redirect not followed: {location or '(no Location header)'}\n")
        return EXIT_ERROR
    return EXIT_OK if 100 <= response.status < 400 else EXIT_ERROR


def register_api_parser(subparsers: Any) -> None:
    """Register the `sensectl api` subcommand."""
    common = make_global_options_parser()
    parser = subparsers.add_parser(
        "api",
        parents=[common],
        help="Send a direct REST API request to an orchestrator.",
        description=(
            "Send an origin-locked HTTP request to a configured orchestrator target. "
            "PATH resolves relative to <orch_url>/StackV-web/restapi unless it starts with /StackV-web/."
        ),
    )
    parser.add_argument("-t", "--target", default=None, help="Target name (overrides SENSECTL_TARGET and default).")
    parser.add_argument("-a", "--account", default=None, help="Account name (overrides SENSECTL_ACCOUNT and default).")
    parser.add_argument(
        "--anon",
        action="store_true",
        help="Send no Authorization header and skip account loading and Keycloak checks.",
    )
    parser.add_argument(
        "-d",
        "--data",
        default=None,
        metavar="BODY",
        help="Request body: inline text, @FILE, or @- for stdin.",
    )
    parser.add_argument(
        "-H",
        "--header",
        action="append",
        default=[],
        metavar="HEADER",
        help="Extra request header in 'Name: Value' form (repeatable).",
    )
    parser.add_argument(
        "-Q",
        "--query",
        action="append",
        default=[],
        metavar="K=V",
        help="URL-encoded query parameter in 'KEY=VALUE' form (repeatable).",
    )
    parser.add_argument(
        "--allow-write",
        action="store_true",
        help="Permit a non-read-only method on a target with allow_writes=false.",
    )
    parser.add_argument(
        "--timeout",
        type=_positive_seconds,
        default=None,
        metavar="SECONDS",
        help="Give up waiting for the response after SECONDS (default: wait as long as the orchestrator takes, "
        "since synchronous operations can run for minutes).",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Write the response body verbatim without JSON pretty-printing.",
    )
    parser.add_argument(
        "-i",
        "--include",
        action="store_true",
        help="Print response status and headers to stderr.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Omit the HTTP status line on stderr.",
    )
    parser.add_argument("method", metavar="METHOD", help="HTTP method (GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE).")
    parser.add_argument("path", metavar="PATH", help="Relative API path (or /StackV-web/... path).")
    parser.set_defaults(handler=cmd_api)
