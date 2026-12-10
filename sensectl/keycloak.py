"""Keycloak OAuth 2.0 / OIDC flows, token management, JWT inspection, and issuer checks."""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import html
import http.server
import json
import os
from pathlib import Path
import secrets
import socketserver
import sys
import threading
import time
from typing import Any, Callable, Mapping, Optional, TextIO
from urllib.parse import parse_qs, quote, urlencode, urlsplit
import webbrowser

from sensectl import EXIT_AUTH, EXIT_NETWORK, EXIT_USAGE, SensectlError
from sensectl.cache import (
    REFRESH_LEEWAY_SECONDS,
    TokenCacheEntry,
    account_token_lock,
    config_fingerprint,
    delete_token_cache,
    is_kc_check_valid,
    load_token_cache,
    read_cached_session,
    save_kc_check,
    save_token_cache,
)
from sensectl.config import AccountConfig, TargetConfig
from sensectl.http_client import DEFAULT_TIMEOUT, HttpResponse, http_request, resolve_api_url, url_origin

DEFAULT_TOKEN_EXPIRES_IN = 60.0
DEFAULT_DEVICE_INTERVAL = 5.0
DEFAULT_DEVICE_EXPIRES_IN = 600.0
DEFAULT_PKCE_TIMEOUT = 300.0
DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
INTERACTIVE_GRANTS = frozenset({"pkce", "device"})


def oidc_url(account: AccountConfig, endpoint: str) -> str:
    """Construct a Keycloak OIDC protocol endpoint URL for the account's realm."""
    base = account.kc_url.rstrip("/")
    realm = quote(account.kc_realm, safe="")
    clean_endpoint = endpoint.lstrip("/")
    return f"{base}/realms/{realm}/protocol/openid-connect/{clean_endpoint}"


def _resolve_secret(
    account_name: str,
    env_var: Optional[str],
    stored: Optional[str],
) -> Optional[str]:
    if not env_var:
        return stored
    value = os.environ.get(env_var)
    if not value:
        raise SensectlError(
            f"account '{account_name}': environment variable '{env_var}' is not set or empty",
            EXIT_USAGE,
        )
    return value


def resolve_client_secret(
    account_name: str,
    account: AccountConfig,
) -> Optional[str]:
    """Resolve an account's client secret from its configured env var or stored value."""
    return _resolve_secret(account_name, account.kc_client_secret_env, account.kc_client_secret)


def resolve_password(
    account_name: str,
    account: AccountConfig,
) -> Optional[str]:
    """Resolve an account's password from its configured env var or stored value."""
    return _resolve_secret(account_name, account.password_env, account.password)


def extract_kc_error(response: HttpResponse) -> str:
    """Extract Keycloak's 'error: error_description' string from an HTTP response."""
    try:
        payload = response.json()
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    if isinstance(payload, dict):
        parts = [
            str(payload[key]).strip()
            for key in ("error", "error_description")
            if isinstance(payload.get(key), str) and str(payload.get(key)).strip()
        ]
        if parts:
            return ": ".join(parts)
    if response.reason:
        return response.reason
    return f"HTTP {response.status}"


def _post_form(
    url: str,
    fields: Mapping[str, Optional[str]],
    *,
    insecure_tls: bool,
    timeout: float = DEFAULT_TIMEOUT,
) -> HttpResponse:
    encoded_pairs = [(k, v) for k, v in fields.items() if v is not None and v != ""]
    body = urlencode(encoded_pairs).encode("utf-8")
    return http_request(
        "POST",
        url,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data=body,
        insecure_tls=insecure_tls,
        timeout=timeout,
    )


def _positive_number(value: Any, default: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return default


def _parse_json_object(response: HttpResponse, error_message: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SensectlError(error_message, EXIT_AUTH) from exc
    if not isinstance(payload, dict):
        raise SensectlError(error_message, EXIT_AUTH)
    return payload


def verify_target_keycloak(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    target_name: str,
    target: TargetConfig,
    *,
    now: Optional[float] = None,
) -> None:
    """Verify the target orchestrator trusts the account's Keycloak origin and realm.

    Passing checks are cached for one hour and invalidated automatically when either
    the account or target configuration changes. Skipped when target.kc_check is False.
    """
    if not target.kc_check:
        return
    if is_kc_check_valid(cache_dir, account_name, account, target_name, target, now=now):
        return

    info_url, _ = resolve_api_url(target.orch_url, "/system/info")
    response = http_request(
        "GET",
        info_url,
        headers={"Accept": "application/json"},
        insecure_tls=target.insecure_tls,
    )
    if response.status != 200:
        raise SensectlError(
            f"target '{target_name}': /system/info returned HTTP {response.status}",
            EXIT_AUTH,
        )

    payload = _parse_json_object(
        response,
        f"target '{target_name}': /system/info did not return a valid JSON object",
    )

    check_keycloak_issuer(account_name, account, target_name, payload)
    save_kc_check(cache_dir, account_name, account, target_name, target, now=now)


def check_keycloak_issuer(
    account_name: str, account: AccountConfig, target_name: str, payload: Mapping[str, Any]
) -> None:
    reported_url = payload.get("keycloakURL")
    if not isinstance(reported_url, str) or not reported_url.strip():
        raise SensectlError(
            f"target '{target_name}' reported no Keycloak URL; run 'sensectl target set {target_name} --no-kc-check' to skip this check",
            EXIT_AUTH,
        )

    try:
        target_origin = url_origin(reported_url)
        account_origin = url_origin(account.kc_url)
    except SensectlError as exc:
        raise SensectlError(f"target '{target_name}': invalid Keycloak URL in /system/info: {exc.message}", EXIT_AUTH) from exc

    if account_origin != target_origin:
        raise SensectlError(
            f"account '{account_name}' uses Keycloak {account_origin}, but target '{target_name}' trusts {target_origin}; "
            f"pick a matching account, or run 'sensectl target set {target_name} --no-kc-check'",
            EXIT_AUTH,
        )

    reported_realm = payload.get("keycloakRealm")
    if isinstance(reported_realm, str) and reported_realm.strip():
        clean_realm = reported_realm.strip()
        if clean_realm != account.kc_realm:
            raise SensectlError(
                f"account '{account_name}' uses Keycloak realm '{account.kc_realm}', "
                f"but target '{target_name}' trusts realm '{clean_realm}'; "
                f"pick a matching account, or run 'sensectl target set {target_name} --no-kc-check'",
                EXIT_AUTH,
            )


def save_token_response(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    token_data: Mapping[str, Any],
    *,
    keep_existing_refresh: bool = False,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    """Persist a Keycloak token response to the account's 0600 cache.

    Only pkce and device accounts persist refresh tokens; password and
    client_credentials accounts never store refresh tokens on disk.
    """
    access_token = token_data.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise SensectlError(f"account '{account_name}': unreadable token response from Keycloak", EXIT_AUTH)

    ts = time.time() if now is None else now
    expires_in = _positive_number(token_data.get("expires_in"), DEFAULT_TOKEN_EXPIRES_IN)
    expires_at = ts + expires_in

    refresh_token: Optional[str] = None
    refresh_expires_at: Optional[float] = None
    if account.grant in INTERACTIVE_GRANTS:
        raw_rt = token_data.get("refresh_token")
        if isinstance(raw_rt, str) and raw_rt:
            refresh_token = raw_rt
            # 0 or absent means an offline refresh token with no fixed expiry.
            refresh_expires_in = _positive_number(token_data.get("refresh_expires_in"), 0.0)
            refresh_expires_at = ts + refresh_expires_in if refresh_expires_in else None
        elif keep_existing_refresh:
            existing = load_token_cache(cache_dir, account_name, account)
            if existing is not None and existing.refresh_token:
                refresh_token = existing.refresh_token
                refresh_expires_at = existing.refresh_expires_at

    logout_client = None
    if refresh_token:
        # A stored client secret stays out of the cache, so clearing or rotating it leaves no copy behind.
        logout_client = AccountConfig(
            grant=account.grant,
            kc_url=account.kc_url,
            kc_realm=account.kc_realm,
            kc_client_id=account.kc_client_id,
            kc_client_secret_env=account.kc_client_secret_env,
            kc_insecure_tls=account.kc_insecure_tls,
        )
    entry = TokenCacheEntry(
        logout_client=logout_client,
        access_token=access_token,
        expires_at=expires_at,
        fingerprint=config_fingerprint(account),
        refresh_token=refresh_token,
        refresh_expires_at=refresh_expires_at,
    )
    save_token_cache(cache_dir, account_name, entry)
    return entry


def refresh_session(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    """Renew an interactive (pkce/device) account's access token using its cached refresh token."""
    ts = time.time() if now is None else now
    cached = load_token_cache(cache_dir, account_name, account)
    if cached is None or not cached.is_refresh_valid(now=ts):
        raise SensectlError(
            f"account '{account_name}': not logged in; run: sensectl login -a {account_name}",
            EXIT_AUTH,
        )

    client_secret = resolve_client_secret(account_name, account)
    url = oidc_url(account, "token")
    response = _post_form(
        url,
        {
            "grant_type": "refresh_token",
            "client_id": account.kc_client_id,
            "client_secret": client_secret,
            "refresh_token": cached.refresh_token,
        },
        insecure_tls=account.kc_insecure_tls,
    )

    if response.status == 200:
        token_data = _parse_json_object(
            response,
            f"account '{account_name}': unreadable refresh response from Keycloak",
        )
        return save_token_response(
            cache_dir,
            account_name,
            account,
            token_data,
            keep_existing_refresh=True,
            now=ts,
        )

    err_detail = extract_kc_error(response)
    if response.status in (400, 401):
        # A concurrent login or refresh may have replaced the cache since it was read; keep that newer session.
        latest = load_token_cache(cache_dir, account_name, account)
        if latest is not None and latest.refresh_token != cached.refresh_token:
            if latest.is_access_valid(now=ts, leeway=REFRESH_LEEWAY_SECONDS):
                return latest
            raise SensectlError(
                f"account '{account_name}': another sensectl process renewed this login while this one was "
                "refreshing; retry the command",
                EXIT_AUTH,
            )
        delete_token_cache(cache_dir, account_name)
        raise SensectlError(
            f"account '{account_name}': Keycloak ended this login ({err_detail}); run: sensectl login -a {account_name}",
            EXIT_AUTH,
        )

    raise SensectlError(
        f"account '{account_name}': Keycloak returned HTTP {response.status}, the saved login is kept: {err_detail}",
        EXIT_AUTH,
    )


def get_access_token(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    now: Optional[float] = None,
) -> str:
    """Return a valid access token for the account, renewing or minting as needed."""
    return get_token_entry(cache_dir, account_name, account, now=now).access_token


def get_token_entry(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    """Return the account's cache entry once its access token is valid, for callers that need its expiry."""
    ts = time.time() if now is None else now
    cached = load_token_cache(cache_dir, account_name, account)
    if cached is not None and cached.is_access_valid(now=ts, leeway=REFRESH_LEEWAY_SECONDS):
        return cached

    with account_token_lock(cache_dir, account_name):
        # Another process may have renewed the token while this one waited for the lock.
        cached = load_token_cache(cache_dir, account_name, account)
        if cached is not None and cached.is_access_valid(now=ts, leeway=REFRESH_LEEWAY_SECONDS):
            return cached

        if account.grant in INTERACTIVE_GRANTS:
            return refresh_session(cache_dir, account_name, account, now=ts)

        return _mint_direct_token(cache_dir, account_name, account, now=ts)


def _mint_direct_token(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    creds_error = _check_direct_credentials(account_name, account)
    if creds_error is not None:
        raise SensectlError(creds_error, EXIT_USAGE)
    fields: dict[str, Optional[str]] = {
        "grant_type": account.grant,
        "client_id": account.kc_client_id,
        "client_secret": resolve_client_secret(account_name, account),
        "scope": account.kc_scope,
    }
    if account.grant == "password":
        fields["username"] = account.username
        fields["password"] = resolve_password(account_name, account)

    url = oidc_url(account, "token")
    response = _post_form(url, fields, insecure_tls=account.kc_insecure_tls)
    if response.status != 200:
        raise SensectlError(
            f"account '{account_name}': Keycloak returned HTTP {response.status}: {extract_kc_error(response)}",
            EXIT_AUTH,
        )

    token_data = _parse_json_object(
        response,
        f"account '{account_name}': unreadable token response from Keycloak",
    )
    return save_token_response(cache_dir, account_name, account, token_data, keep_existing_refresh=False, now=now)


def generate_pkce_pair() -> tuple[str, str]:
    """Generate an RFC 7636 PKCE code_verifier and S256 code_challenge pair."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _pkce_scope(kc_scope: Optional[str]) -> str:
    if not kc_scope or not kc_scope.strip():
        return "openid"
    tokens = kc_scope.split()
    if "openid" not in tokens:
        tokens.insert(0, "openid")
    return " ".join(tokens)


def _render_callback_html(title: str, body: str) -> bytes:
    safe_title = html.escape(title)
    safe_body = html.escape(body)
    doc = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        f"  <title>{safe_title} - sensectl</title>\n"
        "  <style>"
        "body{font-family:system-ui,-apple-system,sans-serif;max-width:34rem;margin:4rem auto;padding:0 1.25rem;"
        "color:#1f2937;line-height:1.5;}h1{font-size:1.35rem;margin-bottom:.5rem;}"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"  <h1>{safe_title}</h1>\n"
        f"  <p>{safe_body}</p>\n"
        "</body>\n"
        "</html>\n"
    )
    return doc.encode("utf-8")


class _LoopbackHTTPServer(http.server.HTTPServer):
    allow_reuse_address = True

    def server_bind(self) -> None:
        # Skip socket.getfqdn() reverse DNS lookup on 127.0.0.1.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


def login_pkce(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    no_browser: bool = False,
    redirect_port: Optional[int] = None,
    timeout: float = DEFAULT_PKCE_TIMEOUT,
    open_browser_fn: Optional[Callable[[str], Any]] = None,
    stderr: Optional[TextIO] = None,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    """Run Authorization Code + S256 PKCE login via a local 127.0.0.1 loopback server."""
    err_stream = sys.stderr if stderr is None else stderr
    verifier, challenge = generate_pkce_pair()
    expected_state = secrets.token_urlsafe(32)
    port = redirect_port if redirect_port is not None else (account.redirect_port or 0)

    done_event = threading.Event()
    result: dict[str, Optional[str]] = {"code": None, "error": None, "rejected": None}

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path != "/callback":
                self._send_html(404, "Not Found", "This callback server only handles /callback.")
                return

            params = parse_qs(parsed.query, keep_blank_values=True)

            # Check state before acting on anything else, and keep waiting on a mismatch, so another
            # local process can neither inject a code nor abort this login with a forged callback.
            received_state = (params.get("state") or [""])[0]
            if not received_state or not secrets.compare_digest(received_state, expected_state):
                result["rejected"] = "PKCE callback state mismatch; ignored a callback from another session"
                self._send_html(
                    400,
                    "Sign-in Rejected",
                    "The callback state parameter did not match this login session. You may close this tab.",
                )
                return

            oauth_error = (params.get("error") or [""])[0].strip()
            oauth_desc = (params.get("error_description") or [""])[0].strip()
            if oauth_error:
                detail = f"{oauth_error}: {oauth_desc}" if oauth_desc else oauth_error
                result["error"] = f"Keycloak rejected sign-in ({detail})"
                self._send_html(
                    400,
                    "Sign-in Failed",
                    f"Keycloak returned an error ({detail}). You may close this tab and return to sensectl.",
                )
                done_event.set()
                return

            code = (params.get("code") or [""])[0].strip()
            if not code:
                result["error"] = "PKCE callback did not include an authorization code"
                self._send_html(
                    400,
                    "Sign-in Failed",
                    "No authorization code was returned. You may close this tab and try again.",
                )
                done_event.set()
                return

            result["code"] = code
            self._send_html(
                200,
                "Sign-in Complete",
                "Authentication succeeded. You may close this tab and return to sensectl.",
            )
            done_event.set()

        def _send_html(self, status: int, title: str, message: str) -> None:
            payload = _render_callback_html(title, message)
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            return

    try:
        server = _LoopbackHTTPServer(("127.0.0.1", port), _CallbackHandler)
    except OSError as exc:
        raise SensectlError(
            f"account '{account_name}': could not bind PKCE loopback server on 127.0.0.1:{port}: {exc}",
            EXIT_NETWORK,
        ) from exc

    actual_port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{actual_port}/callback"
    auth_query = urlencode(
        [
            ("response_type", "code"),
            ("client_id", account.kc_client_id),
            ("redirect_uri", redirect_uri),
            ("scope", _pkce_scope(account.kc_scope)),
            ("code_challenge", challenge),
            ("code_challenge_method", "S256"),
            ("state", expected_state),
        ]
    )
    auth_url = f"{oidc_url(account, 'auth')}?{auth_query}"

    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        if no_browser:
            err_stream.write(f"Open this link in your browser to sign in:\n  {auth_url}\nWaiting for browser callback...\n")
            err_stream.flush()
        else:
            err_stream.write(
                f"Opening browser to sign in (if it does not open, visit this link):\n  {auth_url}\nWaiting for browser callback...\n"
            )
            err_stream.flush()
            opener = open_browser_fn or webbrowser.open
            try:
                opener(auth_url)
            except webbrowser.Error:
                pass

        completed = done_event.wait(timeout=timeout)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    if not completed:
        detail = f" ({result['rejected']})" if result["rejected"] else ""
        raise SensectlError(
            f"account '{account_name}': login timed out waiting for browser callback{detail}",
            EXIT_AUTH,
        )
    if result["error"]:
        raise SensectlError(f"account '{account_name}': {result['error']}", EXIT_AUTH)
    code = result["code"]

    client_secret = resolve_client_secret(account_name, account)
    token_url = oidc_url(account, "token")
    response = _post_form(
        token_url,
        {
            "grant_type": "authorization_code",
            "client_id": account.kc_client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
        insecure_tls=account.kc_insecure_tls,
    )
    if response.status != 200:
        raise SensectlError(
            f"account '{account_name}': token exchange failed (HTTP {response.status}): {extract_kc_error(response)}",
            EXIT_AUTH,
        )

    token_data = _parse_json_object(
        response,
        f"account '{account_name}': unreadable token response from Keycloak",
    )
    return save_token_response(cache_dir, account_name, account, token_data, keep_existing_refresh=False, now=now)


def login_device(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    stderr: Optional[TextIO] = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Optional[float] = None,
) -> TokenCacheEntry:
    """Run RFC 8628 Device Authorization Grant login against Keycloak."""
    err_stream = sys.stderr if stderr is None else stderr
    client_secret = resolve_client_secret(account_name, account)
    # Keycloak applies a client's "Require PKCE" setting to the device grant too; servers without it ignore these.
    verifier, challenge = generate_pkce_pair()

    device_url = oidc_url(account, "auth/device")
    init_resp = _post_form(
        device_url,
        {
            "client_id": account.kc_client_id,
            "client_secret": client_secret,
            "scope": account.kc_scope,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        insecure_tls=account.kc_insecure_tls,
    )
    if init_resp.status != 200:
        raise SensectlError(
            f"account '{account_name}': Keycloak returned HTTP {init_resp.status} to the device request: "
            f"{extract_kc_error(init_resp)}",
            EXIT_AUTH,
        )

    init_data = _parse_json_object(
        init_resp,
        f"account '{account_name}': unreadable device response from Keycloak",
    )
    device_code = init_data.get("device_code")
    user_code = init_data.get("user_code")
    link = init_data.get("verification_uri_complete") or init_data.get("verification_uri")
    if (
        not isinstance(device_code, str)
        or not device_code
        or not isinstance(user_code, str)
        or not user_code
        or not isinstance(link, str)
        or not link
    ):
        raise SensectlError(f"account '{account_name}': unreadable device response from Keycloak", EXIT_AUTH)

    interval = _positive_number(init_data.get("interval"), DEFAULT_DEVICE_INTERVAL)
    expires_in = _positive_number(init_data.get("expires_in"), DEFAULT_DEVICE_EXPIRES_IN)

    err_stream.write(f"Open this link and confirm the code:\n  {link}\nCode: {user_code}\nWaiting for approval...\n")
    err_stream.flush()

    token_url = oidc_url(account, "token")
    deadline = clock() + expires_in
    while True:
        if clock() >= deadline:
            raise SensectlError(
                f"account '{account_name}': the device code expired before it was approved",
                EXIT_AUTH,
            )
        sleep_fn(interval)
        poll_resp = _post_form(
            token_url,
            {
                "grant_type": DEVICE_GRANT_TYPE,
                "client_id": account.kc_client_id,
                "client_secret": client_secret,
                "device_code": device_code,
                "code_verifier": verifier,
            },
            insecure_tls=account.kc_insecure_tls,
        )
        if poll_resp.status == 200:
            token_data = _parse_json_object(
                poll_resp,
                f"account '{account_name}': unreadable token response from Keycloak",
            )
            return save_token_response(
                cache_dir,
                account_name,
                account,
                token_data,
                keep_existing_refresh=False,
                now=now,
            )

        error_code = ""
        try:
            body_json = poll_resp.json()
            if isinstance(body_json, dict) and isinstance(body_json.get("error"), str):
                error_code = body_json["error"].strip()
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass

        if error_code == "authorization_pending":
            continue
        if error_code == "slow_down":
            interval += 5.0
            continue
        if error_code == "expired_token":
            raise SensectlError(
                f"account '{account_name}': the device code expired before it was approved",
                EXIT_AUTH,
            )
        raise SensectlError(
            f"account '{account_name}': login failed (HTTP {poll_resp.status}): {extract_kc_error(poll_resp)}",
            EXIT_AUTH,
        )


def logout_account(cache_dir: Path, account_name: str, account: AccountConfig) -> str:
    """Delete local cached tokens and end the Keycloak session if a refresh token was cached."""
    with account_token_lock(cache_dir, account_name):
        cached = read_cached_session(cache_dir, account_name)
        delete_token_cache(cache_dir, account_name)

    if cached is None or not cached.refresh_token:
        return f"Account '{account_name}' has no Keycloak session to end; its saved token is removed."

    issuer = cached.logout_client or account
    # The account's stored secret is used only while the account still names the client that issued the login.
    same_client = (issuer.kc_url, issuer.kc_realm, issuer.kc_client_id) == (
        account.kc_url,
        account.kc_realm,
        account.kc_client_id,
    )
    account = replace(issuer, kc_client_secret=account.kc_client_secret if same_client else None)
    client_secret = resolve_client_secret(account_name, account)
    url = oidc_url(account, "logout")
    try:
        response = _post_form(
            url,
            {
                "client_id": account.kc_client_id,
                "client_secret": client_secret,
                "refresh_token": cached.refresh_token,
            },
            insecure_tls=account.kc_insecure_tls,
        )
    except SensectlError as exc:
        if exc.exit_code == EXIT_NETWORK:
            raise SensectlError(
                f"account '{account_name}': the local login was removed, but Keycloak at {url} was unreachable, "
                "so its session could not be ended",
                EXIT_NETWORK,
            ) from exc
        raise

    if 200 <= response.status < 300:
        return f"Logged out account '{account_name}'."
    if response.status in (400, 401):
        return f"Account '{account_name}': Keycloak had already ended the session; the local login is removed."

    raise SensectlError(
        f"account '{account_name}': the local login was removed, but Keycloak returned HTTP {response.status} "
        f"when ending the session: {extract_kc_error(response)}",
        EXIT_AUTH,
    )


def format_epoch_utc(timestamp: float) -> str:
    """Format a POSIX timestamp as an ISO-8601 UTC string."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def decode_jwt_payload(token: str) -> dict[str, Any]:
    """Decode the payload segment of a JWT without verifying its signature."""
    parts = token.split(".")
    if len(parts) < 2 or not parts[1]:
        raise SensectlError("access token is not a valid JWT", EXIT_AUTH)
    payload_b64 = parts[1]
    padded = payload_b64 + ("=" * ((4 - len(payload_b64) % 4) % 4))
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SensectlError(f"could not decode JWT payload: {exc}", EXIT_AUTH) from exc
    if not isinstance(parsed, dict):
        raise SensectlError("JWT payload is not a JSON object", EXIT_AUTH)
    return parsed


def build_whoami_claims(
    token: str,
    *,
    target_name: Optional[str],
    account_name: str,
) -> dict[str, Any]:
    """Extract normalized whoami claims from a JWT access token."""
    payload = decode_jwt_payload(token)
    realm_access = payload.get("realm_access")
    realm_roles: list[Any] = []
    if isinstance(realm_access, dict) and isinstance(realm_access.get("roles"), list):
        realm_roles = realm_access["roles"]

    raw_groups = payload.get("groups")
    groups: list[Any] = raw_groups if isinstance(raw_groups, list) else []

    raw_exp = payload.get("exp")
    expires: Optional[str] = None
    if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool):
        expires = format_epoch_utc(float(raw_exp))

    return {
        "target": target_name,
        "account": account_name,
        "issuer": payload.get("iss"),
        "subject": payload.get("sub"),
        "username": payload.get("preferred_username"),
        "client": payload.get("azp"),
        "realm_roles": realm_roles,
        "groups": groups,
        "expires": expires,
    }


def inspect_auth_status(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    *,
    target_name: Optional[str] = None,
    now: Optional[float] = None,
) -> dict[str, Any]:
    """Report local session validity without making network calls, opening a browser, or revealing tokens."""
    ts = time.time() if now is None else now
    cached = load_token_cache(cache_dir, account_name, account)

    access_valid = cached is not None and cached.is_access_valid(now=ts, leeway=REFRESH_LEEWAY_SECONDS)
    access_expires_at = format_epoch_utc(cached.expires_at) if cached is not None else None
    refresh_present = bool(cached is not None and cached.refresh_token)
    refresh_valid = cached is not None and cached.is_refresh_valid(now=ts)
    refresh_expires_at = (
        format_epoch_utc(cached.refresh_expires_at)
        if cached is not None and cached.refresh_expires_at is not None
        else None
    )

    username: Optional[str] = account.username
    if cached is not None:
        try:
            claims = decode_jwt_payload(cached.access_token)
            if isinstance(claims.get("preferred_username"), str) and claims["preferred_username"]:
                username = claims["preferred_username"]
        except SensectlError:
            pass

    if account.grant in INTERACTIVE_GRANTS:
        if access_valid:
            state = "valid"
            valid = True
            message = f"Active session for account '{account_name}' (expires {access_expires_at})."
        elif refresh_valid:
            state = "refreshable"
            valid = True
            message = f"Access token expired for account '{account_name}', but a valid refresh token is cached."
        elif cached is not None:
            state = "expired"
            valid = False
            message = f"Session expired for account '{account_name}'; run: sensectl login -a {account_name}"
        else:
            state = "not_logged_in"
            valid = False
            message = f"Account '{account_name}' is not logged in; run: sensectl login -a {account_name}"
    else:
        creds_error = _check_direct_credentials(account_name, account)
        if creds_error is not None:
            state = "misconfigured"
            valid = False
            message = creds_error
        elif access_valid:
            state = "valid"
            valid = True
            message = f"Cached token valid for account '{account_name}' (expires {access_expires_at}); mints on demand."
        else:
            state = "ready"
            valid = True
            message = f"No active cached token for account '{account_name}'; grant '{account.grant}' mints on demand."

    return {
        "account": account_name,
        "target": target_name,
        "grant": account.grant,
        "kc_url": account.kc_url,
        "kc_realm": account.kc_realm,
        "kc_client_id": account.kc_client_id,
        "username": username,
        "state": state,
        "valid": valid,
        "access_token_valid": access_valid,
        "access_expires_at": access_expires_at,
        "refresh_token_present": refresh_present,
        "refresh_token_valid": refresh_valid,
        "refresh_expires_at": refresh_expires_at,
        "message": message,
    }


def _check_direct_credentials(account_name: str, account: AccountConfig) -> Optional[str]:
    try:
        client_secret = resolve_client_secret(account_name, account)
        if account.grant == "password":
            password = resolve_password(account_name, account)
            if not account.username or not password:
                return f"account '{account_name}': grant 'password' requires username and password (or password_env)"
        elif account.grant == "client_credentials":
            if not client_secret:
                return (
                    f"account '{account_name}': grant 'client_credentials' requires "
                    "kc_client_secret (or kc_client_secret_env)"
                )
    except SensectlError as exc:
        return exc.message
    return None
