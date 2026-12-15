"""Unit and localhost mock-server tests for cache.py and keycloak.py."""

from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import socket
import socketserver
import stat
import sys
import tempfile
import threading
import time
import unittest
from typing import Any, Optional
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit
import urllib.request

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

from sensectl import EXIT_AUTH, EXIT_NETWORK, EXIT_USAGE, SensectlError
from sensectl import keycloak as keycloak_module
from sensectl.cache import (
    TokenCacheEntry,
    config_fingerprint,
    account_token_lock,
    kc_check_path,
    load_token_cache,
    save_token_cache,
    token_cache_path,
)
from sensectl.config import AccountConfig, TargetConfig
from sensectl.keycloak import (
    build_whoami_claims,
    get_access_token,
    get_token_entry,
    inspect_auth_status,
    login_device,
    login_pkce,
    logout_account,
    refresh_session,
    verify_target_keycloak,
)


def make_jwt(
    *,
    iss: str = "http://127.0.0.1/realms/StackV",
    sub: str = "user-123",
    username: str = "alice",
    azp: str = "Portal",
    roles: Optional[list[str]] = None,
    groups: Optional[list[str]] = None,
    exp: int = 2000000000,
) -> str:
    """Build an unsigned JWT suitable for payload-decoding tests."""
    header = {"alg": "none", "typ": "JWT"}
    payload = {
        "iss": iss,
        "sub": sub,
        "preferred_username": username,
        "azp": azp,
        "realm_access": {"roles": roles if roles is not None else ["ADMIN"]},
        "groups": groups if groups is not None else ["/sense/ops"],
        "exp": exp,
    }

    def _b64(obj: dict[str, Any]) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return f"{_b64(header)}.{_b64(payload)}.sig"


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def version_response(system_version: Any) -> tuple[int, bytes]:
    """Return the (status, body) a fake orchestrator answers /system/version with, as its system_version describes."""
    if system_version is None:
        return 404, b'{"error":"not_found"}'
    if isinstance(system_version, tuple):
        return system_version
    if isinstance(system_version, bytes):
        return 200, system_version
    payload = {"version": system_version, "git.commit.id.abbrev": "abc1234"}
    return 200, json.dumps(payload).encode("utf-8")


class MockOIDCServer:
    """Real localhost HTTP server emulating both Keycloak OIDC endpoints and orchestrator /system/info."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.system_info_status = 200
        self.system_info_payload: dict[str, Any] = {}
        # None answers /system/version with 404; a str is served as its version key, bytes as the whole body, and a
        # (status, bytes) pair as is.
        self.system_version: Any = None
        self.well_known_status = 200
        self.well_known_payload: Optional[dict[str, Any]] = None
        self.token_status = 200
        self.token_error_body: dict[str, Any] = {
            "error": "invalid_grant",
            "error_description": "Invalid user credentials",
        }
        self.refresh_status = 200
        self.refresh_omit_rt = False
        self.refresh_token_counter = 0
        self.refresh_expires_in: Optional[int] = 1800
        self.device_poll_outcomes: list[str] = ["ok"]
        self.device_poll_index = 0
        self.device_interval = 5
        self.device_expires_in = 600
        self.logout_status = 204
        self.pkce_codes: dict[str, dict[str, str]] = {}
        self.access_token = make_jwt()
        self.last_pkce_code_challenge: Optional[str] = None

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query, keep_blank_values=True)
                headers = {key.lower(): value for key, value in self.headers.items()}
                parent.requests.append({"method": "GET", "path": parsed.path, "query": query, "headers": headers})

                if parsed.path == "/StackV-web/restapi/system/info":
                    self._write_json(parent.system_info_status, parent.system_info_payload)
                    return

                if parsed.path == "/StackV-web/restapi/system/version":
                    status, body = version_response(parent.system_version)
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parsed.path.endswith("/.well-known/openid-configuration"):
                    realm_path = parsed.path[: -len("/.well-known/openid-configuration")]
                    payload = parent.well_known_payload
                    if payload is None:
                        payload = {"issuer": f"{parent.base_url}{realm_path}"}
                    self._write_json(parent.well_known_status, payload)
                    return

                if parsed.path.endswith("/protocol/openid-connect/auth"):
                    # Like Keycloak, redirect only to a registered URI: here the loopback callback.
                    requested = urlsplit((query.get("redirect_uri") or [""])[0])
                    if (requested.scheme, requested.hostname, requested.path) != ("http", "127.0.0.1", "/callback"):
                        self._write_json(400, {"error": "invalid_request", "error_description": "invalid redirect_uri"})
                        return
                    redirect_uri = f"http://127.0.0.1:{int(requested.port or 80)}/callback"
                    state = (query.get("state") or [""])[0]
                    challenge = (query.get("code_challenge") or [""])[0]
                    parent.last_pkce_code_challenge = challenge
                    code = "auth-code-xyz"
                    parent.pkce_codes[code] = {
                        "code_challenge": challenge,
                        "redirect_uri": redirect_uri,
                    }
                    location = f"{redirect_uri}?{urlencode({'code': code, 'state': state})}"
                    self.send_response(302)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                self._write_json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                parsed = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8")
                form = {k: v[0] for k, v in parse_qs(raw_body, keep_blank_values=True).items()}
                parent.requests.append({"method": "POST", "path": parsed.path, "form": form})

                if parsed.path.endswith("/protocol/openid-connect/auth/device"):
                    self._write_json(
                        200,
                        {
                            "device_code": "dc-secret-1",
                            "user_code": "WDJB-MJHT",
                            "verification_uri": f"{parent.base_url}/device",
                            "verification_uri_complete": f"{parent.base_url}/device?user_code=WDJB-MJHT",
                            "expires_in": parent.device_expires_in,
                            "interval": parent.device_interval,
                        },
                    )
                    return

                if parsed.path.endswith("/protocol/openid-connect/logout"):
                    if parent.logout_status == 204:
                        self.send_response(204)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    elif parent.logout_status >= 400:
                        self._write_json(
                            parent.logout_status,
                            {"error": "invalid_token", "error_description": "Session not active"},
                        )
                    else:
                        self._write_json(parent.logout_status, {"ok": True})
                    return

                if parsed.path.endswith("/protocol/openid-connect/token"):
                    grant_type = form.get("grant_type", "")
                    if grant_type == "authorization_code":
                        code = form.get("code", "")
                        saved = parent.pkce_codes.get(code)
                        if not saved:
                            self._write_json(400, {"error": "invalid_grant", "error_description": "Unknown code"})
                            return
                        verifier = form.get("code_verifier", "")
                        expected_challenge = (
                            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                            .rstrip(b"=")
                            .decode("ascii")
                        )
                        if expected_challenge != saved["code_challenge"]:
                            self._write_json(
                                400,
                                {"error": "invalid_grant", "error_description": "PKCE verification failed"},
                            )
                            return
                        if form.get("redirect_uri") != saved["redirect_uri"]:
                            self._write_json(
                                400,
                                {"error": "invalid_grant", "error_description": "redirect_uri mismatch"},
                            )
                            return
                        parent.refresh_token_counter += 1
                        payload: dict[str, Any] = {
                            "access_token": parent.access_token,
                            "expires_in": 300,
                            "refresh_token": f"rt-{parent.refresh_token_counter}",
                        }
                        if parent.refresh_expires_in is not None:
                            payload["refresh_expires_in"] = parent.refresh_expires_in
                        self._write_json(200, payload)
                        return

                    if grant_type == "urn:ietf:params:oauth:grant-type:device_code":
                        idx = parent.device_poll_index
                        parent.device_poll_index += 1
                        outcome = (
                            parent.device_poll_outcomes[idx]
                            if idx < len(parent.device_poll_outcomes)
                            else parent.device_poll_outcomes[-1]
                        )
                        if outcome == "pending":
                            self._write_json(400, {"error": "authorization_pending"})
                        elif outcome == "slow_down":
                            self._write_json(400, {"error": "slow_down"})
                        elif outcome == "denied":
                            self._write_json(
                                400,
                                {"error": "access_denied", "error_description": "The user denied access"},
                            )
                        elif outcome == "expired":
                            self._write_json(400, {"error": "expired_token"})
                        else:
                            parent.refresh_token_counter += 1
                            payload = {
                                "access_token": parent.access_token,
                                "expires_in": 300,
                                "refresh_token": f"rt-{parent.refresh_token_counter}",
                            }
                            if parent.refresh_expires_in is not None:
                                payload["refresh_expires_in"] = parent.refresh_expires_in
                            self._write_json(200, payload)
                        return

                    if grant_type == "refresh_token":
                        if parent.refresh_status != 200:
                            self._write_json(
                                parent.refresh_status,
                                {"error": "invalid_grant", "error_description": "Token is not active"},
                            )
                            return
                        payload = {
                            "access_token": parent.access_token,
                            "expires_in": 300,
                        }
                        if not parent.refresh_omit_rt:
                            parent.refresh_token_counter += 1
                            payload["refresh_token"] = f"rt-{parent.refresh_token_counter}"
                            if parent.refresh_expires_in is not None:
                                payload["refresh_expires_in"] = parent.refresh_expires_in
                        self._write_json(200, payload)
                        return

                    # password or client_credentials
                    if parent.token_status != 200:
                        self._write_json(parent.token_status, parent.token_error_body)
                        return
                    self._write_json(
                        200,
                        {
                            "access_token": parent.access_token,
                            "expires_in": 300,
                            "refresh_token": "should-never-be-stored",
                            "refresh_expires_in": 1800,
                        },
                    )
                    return

                self._write_json(404, {"error": "not_found"})

            def _write_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: Any) -> None:
                return

        class _FastThreadingServer(http.server.ThreadingHTTPServer):
            allow_reuse_address = True

            def server_bind(self) -> None:
                socketserver.TCPServer.server_bind(self)
                host, port = self.server_address[:2]
                self.server_name = str(host)
                self.server_port = int(port)

        self._server = _FastThreadingServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.system_info_payload = {
            "deploymentName": "Mock-StackV",
            "deploymentHost": f"127.0.0.1:{self.port}",
            "keycloakURL": self.base_url,
            "keycloakRealm": "StackV",
            "keycloakCliClientID": "Portal",
        }
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def _http_get_raw(url: str) -> tuple[int, str, dict[str, str]]:
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(url, timeout=5.0) as resp:
            return int(resp.status), resp.read().decode("utf-8"), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        exc.close()
        return int(exc.code), body, headers


class KeycloakFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cache_dir = Path(self.tmp.name) / "cache"
        self.server = MockOIDCServer()

    def tearDown(self) -> None:
        self.server.close()
        self.tmp.cleanup()

    def test_pkce_loopback_exchange_and_browser_html(self) -> None:
        account = AccountConfig(
            grant="pkce",
            kc_url=self.server.base_url,
            kc_realm="StackV",
            kc_client_id="Portal",
            kc_scope="offline_access",
        )
        callback_responses: list[tuple[int, str]] = []

        def fake_browser(auth_url: str) -> bool:
            # First follow Keycloak's /auth redirect (which validates params & generates code)
            status, _, headers = _http_get_raw(auth_url)
            self.assertEqual(status, 302)
            callback_url = headers["location"]

            # Verify unrelated path like /favicon.ico returns 404 without terminating wait
            cb_origin = f"http://{urlsplit(callback_url).netloc}"
            fav_status, _, _ = _http_get_raw(f"{cb_origin}/favicon.ico")
            self.assertEqual(fav_status, 404)

            cb_status, cb_body, _ = _http_get_raw(callback_url)
            callback_responses.append((cb_status, cb_body))
            return True

        stderr = io.StringIO()
        entry = login_pkce(
            self.cache_dir,
            "alice",
            account,
            open_browser_fn=fake_browser,
            stderr=stderr,
            now=1000.0,
        )

        self.assertEqual(entry.access_token, self.server.access_token)
        self.assertEqual(entry.refresh_token, "rt-1")
        self.assertEqual(entry.expires_at, 1300.0)
        self.assertEqual(entry.refresh_expires_at, 2800.0)
        self.assertEqual(len(callback_responses), 1)
        self.assertEqual(callback_responses[0][0], 200)
        self.assertIn("Sign-in Complete", callback_responses[0][1])

        # Verify S256 challenge and openid scope were sent on /auth
        auth_reqs = [r for r in self.server.requests if r["path"].endswith("/auth")]
        self.assertEqual(len(auth_reqs), 1)
        self.assertEqual(auth_reqs[0]["query"]["code_challenge_method"], ["S256"])
        self.assertEqual(auth_reqs[0]["query"]["scope"], ["openid offline_access"])

        # Verify 0600 permissions and no leftover temp files
        cache_file = token_cache_path(self.cache_dir, "alice")
        self.assertEqual(stat.S_IMODE(cache_file.stat().st_mode), 0o600)
        leftovers = [p.name for p in cache_file.parent.iterdir() if p.name != "alice.json"]
        self.assertEqual(leftovers, [])

    def test_pkce_fixed_redirect_port_and_no_browser(self) -> None:
        port = _free_local_port()
        account = AccountConfig(
            grant="pkce",
            kc_url=self.server.base_url,
            kc_realm="StackV",
            kc_client_id="Portal",
        )
        stderr = io.StringIO()
        browser_called = False

        def unexpected_browser(_url: str) -> bool:
            nonlocal browser_called
            browser_called = True
            return True

        # Wait until stderr contains the printed auth URL, then simulate manual browser visit
        def drive_manual_visit() -> None:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                text = stderr.getvalue()
                for line in text.splitlines():
                    stripped = line.strip()
                    if stripped.startswith(self.server.base_url):
                        self.assertIn(f"127.0.0.1%3A{port}%2Fcallback", stripped)
                        _, _, headers = _http_get_raw(stripped)
                        _http_get_raw(headers["location"])
                        return
                time.sleep(0.02)

        driver = threading.Thread(target=drive_manual_visit, daemon=True)
        driver.start()
        entry = login_pkce(
            self.cache_dir,
            "alice",
            account,
            no_browser=True,
            redirect_port=port,
            open_browser_fn=unexpected_browser,
            stderr=stderr,
            timeout=5.0,
            now=2000.0,
        )
        driver.join(timeout=2.0)

        self.assertFalse(browser_called)
        self.assertEqual(entry.access_token, self.server.access_token)

    def test_pkce_ignores_forged_callbacks_and_completes_with_the_real_one(self) -> None:
        account = AccountConfig(
            grant="pkce",
            kc_url=self.server.base_url,
            kc_realm="StackV",
            kc_client_id="Portal",
        )
        callback_responses: list[tuple[int, str]] = []

        def forge_then_sign_in(auth_url: str) -> bool:
            query = parse_qs(urlsplit(auth_url).query)
            redirect_uri = query["redirect_uri"][0]
            # A forged code and a forged error, neither carrying this session's state.
            for forged in (
                f"{redirect_uri}?code=evil-code&state=wrong-state",
                f"{redirect_uri}?error=access_denied",
            ):
                cb_status, cb_body, _ = _http_get_raw(forged)
                callback_responses.append((cb_status, cb_body))
            _, _, headers = _http_get_raw(auth_url)
            _http_get_raw(headers["location"])
            return True

        entry = login_pkce(
            self.cache_dir,
            "alice",
            account,
            open_browser_fn=forge_then_sign_in,
            stderr=io.StringIO(),
            timeout=5.0,
        )
        self.assertEqual(entry.access_token, self.server.access_token)
        self.assertEqual([status for status, _ in callback_responses], [400, 400])
        self.assertIn("Sign-in Rejected", callback_responses[0][1])

        token_reqs = [r for r in self.server.requests if r["path"].endswith("/token")]
        self.assertEqual(len(token_reqs), 1)
        self.assertEqual(token_reqs[0]["form"]["code"], "auth-code-xyz")

    def test_pkce_forged_callback_alone_times_out_and_names_the_rejection(self) -> None:
        account = AccountConfig(grant="pkce", kc_url=self.server.base_url)

        def forge_only(auth_url: str) -> bool:
            redirect_uri = parse_qs(urlsplit(auth_url).query)["redirect_uri"][0]
            _http_get_raw(f"{redirect_uri}?code=evil-code&state=wrong-state")
            return True

        with self.assertRaises(SensectlError) as ctx:
            login_pkce(
                self.cache_dir,
                "alice",
                account,
                open_browser_fn=forge_only,
                stderr=io.StringIO(),
                timeout=0.5,
            )
        self.assertEqual(ctx.exception.exit_code, EXIT_AUTH)
        self.assertIn("state mismatch", ctx.exception.message)
        token_reqs = [r for r in self.server.requests if r["path"].endswith("/token")]
        self.assertEqual(token_reqs, [])
        self.assertFalse(token_cache_path(self.cache_dir, "alice").exists())

    def test_device_grant_polling_pending_slow_down_and_offline_token(self) -> None:
        self.server.device_poll_outcomes = ["pending", "slow_down", "ok"]
        self.server.refresh_expires_in = 0
        account = AccountConfig(
            grant="device",
            kc_url=self.server.base_url,
            kc_realm="StackV",
            kc_client_id="Portal",
            kc_client_secret="dev-secret",
            kc_scope="offline_access",
        )
        sleeps: list[float] = []
        fake_now = [100.0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            fake_now[0] += seconds

        stderr = io.StringIO()
        entry = login_device(
            self.cache_dir,
            "dev",
            account,
            stderr=stderr,
            sleep_fn=fake_sleep,
            clock=lambda: fake_now[0],
            now=5000.0,
        )

        self.assertEqual(sleeps, [5.0, 5.0, 10.0])
        self.assertIn("WDJB-MJHT", stderr.getvalue())
        self.assertIn(f"{self.server.base_url}/device?user_code=WDJB-MJHT", stderr.getvalue())
        self.assertEqual(entry.refresh_token, "rt-1")
        self.assertIsNone(entry.refresh_expires_at)

        cache_file = token_cache_path(self.cache_dir, "dev")
        self.assertEqual(stat.S_IMODE(cache_file.stat().st_mode), 0o600)

        device_reqs = [r for r in self.server.requests if r["path"].endswith("/auth/device")]
        self.assertEqual(len(device_reqs), 1)
        self.assertEqual(device_reqs[0]["form"]["scope"], "offline_access")
        self.assertEqual(device_reqs[0]["form"]["client_secret"], "dev-secret")

        # A client with "Require PKCE" rejects a device request without a challenge, so every poll proves the verifier.
        self.assertEqual(device_reqs[0]["form"]["code_challenge_method"], "S256")
        polls = [r["form"] for r in self.server.requests if r["form"].get("grant_type", "").endswith("device_code")]
        self.assertTrue(polls)
        for poll in polls:
            digest = hashlib.sha256(poll["code_verifier"].encode("ascii")).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            self.assertEqual(challenge, device_reqs[0]["form"]["code_challenge"])

    def test_device_grant_enforces_expiry(self) -> None:
        self.server.device_poll_outcomes = ["pending"]
        self.server.device_interval = 5
        self.server.device_expires_in = 10
        account = AccountConfig(grant="device", kc_url=self.server.base_url)
        fake_now = [0.0]

        def fake_sleep(seconds: float) -> None:
            fake_now[0] += seconds

        with self.assertRaises(SensectlError) as ctx:
            login_device(
                self.cache_dir,
                "dev",
                account,
                stderr=io.StringIO(),
                sleep_fn=fake_sleep,
                clock=lambda: fake_now[0],
            )
        self.assertEqual(ctx.exception.exit_code, EXIT_AUTH)
        self.assertIn("expired", ctx.exception.message)
        self.assertFalse(token_cache_path(self.cache_dir, "dev").exists())

    def test_password_and_client_credentials_env_resolution_and_no_refresh_persisted(self) -> None:
        pw_acct = AccountConfig(
            grant="password",
            kc_url=self.server.base_url,
            kc_client_id="StackV",
            username="alice",
            password_env="TEST_SENSE_PW",
            kc_scope="profile",
        )
        # Missing env var fails with exit code 2 before hitting Keycloak
        with self.assertRaises(SensectlError) as ctx:
            with mock.patch.dict(os.environ, {}):
                get_access_token(self.cache_dir, "pw", pw_acct, now=1000.0)
        self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)
        self.assertEqual(self.server.requests, [])

        with mock.patch.dict(os.environ, {"TEST_SENSE_PW": "p$#&1"}):
            entry = get_token_entry(self.cache_dir, "pw", pw_acct, now=1000.0)
        token = entry.access_token
        self.assertEqual(token, self.server.access_token)
        self.assertEqual(entry.expires_at, 1300.0)
        token_reqs = [r for r in self.server.requests if r["path"].endswith("/token")]
        self.assertEqual(len(token_reqs), 1)
        self.assertEqual(token_reqs[0]["form"]["grant_type"], "password")
        self.assertEqual(token_reqs[0]["form"]["username"], "alice")
        self.assertEqual(token_reqs[0]["form"]["password"], "p$#&1")
        self.assertEqual(token_reqs[0]["form"]["scope"], "profile")

        # Refresh token must never be persisted for password accounts
        raw_pw_cache = json.loads(token_cache_path(self.cache_dir, "pw").read_text(encoding="utf-8"))
        self.assertNotIn("refresh_token", raw_pw_cache)

        # Cached token is reused while outside the 30s leeway window
        with mock.patch.dict(os.environ, {"TEST_SENSE_PW": "p$#&1"}):
            token2 = get_access_token(self.cache_dir, "pw", pw_acct, now=1260.0)
        self.assertEqual(token2, token)
        self.assertEqual(len([r for r in self.server.requests if r["path"].endswith("/token")]), 1)

        # Client credentials with env var
        bot_acct = AccountConfig(
            grant="client_credentials",
            kc_url=self.server.base_url,
            kc_client_id="sense-bot",
            kc_client_secret_env="TEST_BOT_SECRET",
        )
        with mock.patch.dict(os.environ, {"TEST_BOT_SECRET": "s3cr3t"}):
            bot_token = get_access_token(self.cache_dir, "bot", bot_acct, now=1000.0)
        self.assertEqual(bot_token, self.server.access_token)
        last_form = self.server.requests[-1]["form"]
        self.assertEqual(last_form["grant_type"], "client_credentials")
        self.assertEqual(last_form["client_id"], "sense-bot")
        self.assertEqual(last_form["client_secret"], "s3cr3t")
        self.assertNotIn("username", last_form)
        raw_bot_cache = json.loads(token_cache_path(self.cache_dir, "bot").read_text(encoding="utf-8"))
        self.assertNotIn("refresh_token", raw_bot_cache)

    def test_silent_refresh_rotation_keep_old_rt_401_delete_and_500_keep(self) -> None:
        account = AccountConfig(grant="device", kc_url=self.server.base_url)
        login_device(
            self.cache_dir,
            "dev",
            account,
            stderr=io.StringIO(),
            sleep_fn=lambda _: None,
            now=1000.0,
        )
        # Access token expires at 1300.0; at 1269.0 (31s left) it is reused without refresh
        self.server.requests.clear()
        get_access_token(self.cache_dir, "dev", account, now=1269.0)
        self.assertEqual(self.server.requests, [])

        # At 1271.0 (29s left, inside 30s leeway), silent refresh triggers and rotates rt-1 -> rt-2
        refreshed = get_token_entry(self.cache_dir, "dev", account, now=1271.0)
        self.assertEqual(refreshed.expires_at, 1571.0)
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.requests[0]["form"]["refresh_token"], "rt-1")
        cached = load_token_cache(self.cache_dir, "dev", account)
        assert cached is not None
        self.assertEqual(cached.refresh_token, "rt-2")

        # When Keycloak omits refresh_token on refresh, previous rt-2 and expiry are preserved
        self.server.refresh_omit_rt = True
        get_access_token(self.cache_dir, "dev", account, now=1600.0)
        cached_after = load_token_cache(self.cache_dir, "dev", account)
        assert cached_after is not None
        self.assertEqual(cached_after.refresh_token, "rt-2")
        self.assertEqual(cached_after.refresh_expires_at, cached.refresh_expires_at)

        # HTTP 500 keeps the cached session and exits 3
        self.server.refresh_status = 500
        with self.assertRaises(SensectlError) as ctx_500:
            get_access_token(self.cache_dir, "dev", account, now=2000.0)
        self.assertEqual(ctx_500.exception.exit_code, EXIT_AUTH)
        self.assertTrue(token_cache_path(self.cache_dir, "dev").exists())

        # HTTP 401 deletes the cached session and exits 3
        self.server.refresh_status = 401
        with self.assertRaises(SensectlError) as ctx_401:
            get_access_token(self.cache_dir, "dev", account, now=2000.0)
        self.assertEqual(ctx_401.exception.exit_code, EXIT_AUTH)
        self.assertFalse(token_cache_path(self.cache_dir, "dev").exists())

        # HTTP 400 also deletes the cached session and exits 3
        self.server.refresh_status = 200
        self.server.device_poll_index = 0
        login_device(self.cache_dir, "dev", account, stderr=io.StringIO(), sleep_fn=lambda _: None, now=2100.0)
        self.server.refresh_status = 400
        with self.assertRaises(SensectlError) as ctx_400:
            get_access_token(self.cache_dir, "dev", account, now=2500.0)
        self.assertEqual(ctx_400.exception.exit_code, EXIT_AUTH)
        self.assertFalse(token_cache_path(self.cache_dir, "dev").exists())

    def test_rejected_refresh_keeps_a_session_another_process_saved_meanwhile(self) -> None:
        account = AccountConfig(grant="device", kc_url=self.server.base_url)
        login_device(self.cache_dir, "dev", account, stderr=io.StringIO(), sleep_fn=lambda _: None, now=1000.0)
        self.server.refresh_status = 400

        race: dict[str, Any] = {}

        def post_then_race(url: str, fields: Any, **kwargs: Any) -> Any:
            response = keycloak_module.http_request("POST", url, data=urlencode(fields).encode(), **kwargs)
            # Stands in for a second process that spent the same refresh token first and saved its result.
            save_token_cache(
                self.cache_dir,
                "dev",
                TokenCacheEntry(
                    access_token="token-from-other-process",
                    expires_at=race["expires_at"],
                    fingerprint=config_fingerprint(account),
                    refresh_token=race["refresh_token"],
                ),
            )
            return response

        # The newer session is still fresh: it is returned and kept.
        race.update(expires_at=5000.0, refresh_token="rt-other")
        with mock.patch.object(keycloak_module, "_post_form", post_then_race):
            token = refresh_session(self.cache_dir, "dev", account, now=2000.0).access_token
        self.assertEqual(token, "token-from-other-process")
        self.assertTrue(token_cache_path(self.cache_dir, "dev").exists())

        # The newer session already needs renewal: exit 3 asking for a retry, and the cache is kept.
        race.update(expires_at=1500.0, refresh_token="rt-newer")
        with mock.patch.object(keycloak_module, "_post_form", post_then_race):
            with self.assertRaises(SensectlError) as ctx:
                refresh_session(self.cache_dir, "dev", account, now=2000.0)
        self.assertEqual(ctx.exception.exit_code, EXIT_AUTH)
        self.assertIn("retry", ctx.exception.message)
        self.assertTrue(token_cache_path(self.cache_dir, "dev").exists())

    def test_token_renewal_waits_for_the_account_lock_and_reuses_a_token_renewed_meanwhile(self) -> None:
        account = AccountConfig(grant="device", kc_url=self.server.base_url)
        login_device(self.cache_dir, "dev", account, stderr=io.StringIO(), sleep_fn=lambda _: None, now=1000.0)
        self.server.requests.clear()
        result: dict[str, str] = {}

        def renew() -> None:
            result["token"] = get_access_token(self.cache_dir, "dev", account, now=2000.0)

        with account_token_lock(self.cache_dir, "dev"):
            worker = threading.Thread(target=renew)
            worker.start()
            time.sleep(0.2)
            self.assertNotIn("token", result, "renewal must wait while another process holds the lock")
            save_token_cache(
                self.cache_dir,
                "dev",
                TokenCacheEntry(
                    access_token="renewed-elsewhere",
                    expires_at=9000.0,
                    fingerprint=config_fingerprint(account),
                    refresh_token="rt-elsewhere",
                ),
            )
        worker.join(timeout=5.0)

        self.assertEqual(result.get("token"), "renewed-elsewhere")
        self.assertEqual(self.server.requests, [], "no second refresh after the lock holder renewed")

    def test_logout_handles_2xx_400_401_and_unreachable_keycloak(self) -> None:
        account = AccountConfig(grant="device", kc_url=self.server.base_url, kc_client_secret="kc-client-s3cret")
        cached_path = token_cache_path(self.cache_dir, "dev")

        def login() -> None:
            self.server.device_poll_index = 0
            login_device(self.cache_dir, "dev", account, stderr=io.StringIO(), sleep_fn=lambda _: None, now=1000.0)
            self.server.requests.clear()

        # The cache never holds the stored client secret; logout borrows it from the unchanged account.
        login()
        self.assertNotIn("kc-client-s3cret", cached_path.read_text(encoding="utf-8"))
        self.assertIn("Logged out", logout_account(self.cache_dir, "dev", account))
        self.assertFalse(cached_path.exists())
        self.assertEqual(len(self.server.requests), 1)
        form = self.server.requests[0]["form"]
        self.assertTrue(self.server.requests[0]["path"].endswith("/logout"))
        self.assertEqual(form["refresh_token"], "rt-1")
        self.assertEqual(form["client_id"], account.kc_client_id)
        self.assertEqual(form["client_secret"], "kc-client-s3cret")

        # After a cleared secret, or a switch to another issuer and client, logout still reaches the issuing
        # Keycloak as the issuing client and sends no secret.
        cleared = replace(account, kc_client_secret=None)
        edited = AccountConfig(
            grant="device", kc_url="http://127.0.0.1:1", kc_client_id="other", kc_client_secret="other-secret"
        )
        for changed in (cleared, edited):
            login()
            self.assertIsNone(load_token_cache(self.cache_dir, "dev", changed))
            self.assertIn("Logged out", logout_account(self.cache_dir, "dev", changed))
            self.assertEqual(len(self.server.requests), 1)
            form = self.server.requests[0]["form"]
            self.assertEqual(form["client_id"], account.kc_client_id)
            self.assertNotIn("client_secret", form)

        # 400 and 401 treated as success
        for status_code in (400, 401):
            login()
            self.server.logout_status = status_code
            msg = logout_account(self.cache_dir, "dev", account)
            self.assertIn("already ended", msg)
            self.assertFalse(cached_path.exists())

        # Unreachable Keycloak removes local cache first and raises EXIT_NETWORK (5)
        login()
        raw = json.loads(cached_path.read_text(encoding="utf-8"))
        raw["logout_client"]["kc_url"] = f"http://127.0.0.1:{_free_local_port()}"
        cached_path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(SensectlError) as ctx:
            logout_account(self.cache_dir, "dev", account)
        self.assertEqual(ctx.exception.exit_code, EXIT_NETWORK)
        self.assertFalse(cached_path.exists())

    def test_keycloak_verification_origin_realm_cache_ttl_and_fingerprint_invalidation(self) -> None:
        target = TargetConfig(orch_url=self.server.base_url, kc_check=True)
        account = AccountConfig(grant="pkce", kc_url=self.server.base_url, kc_realm="StackV")

        # First call hits /system/info and caches 0600 marker
        verify_target_keycloak(self.cache_dir, "alice", account, "local", target, now=1000.0)
        self.assertEqual(len(self.server.requests), 1)
        marker = kc_check_path(self.cache_dir, "alice", "local")
        self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)

        # Within 1 hour -> cached, 0 HTTP calls
        verify_target_keycloak(self.cache_dir, "alice", account, "local", target, now=4599.0)
        self.assertEqual(len(self.server.requests), 1)

        # Changing account config alters fingerprint -> automatically invalidates marker
        modified_account = AccountConfig(
            grant="pkce",
            kc_url=self.server.base_url,
            kc_realm="StackV",
            kc_scope="offline_access",
        )
        verify_target_keycloak(self.cache_dir, "alice", modified_account, "local", target, now=2000.0)
        self.assertEqual(len(self.server.requests), 2)

        # After 1 hour -> re-verifies
        verify_target_keycloak(self.cache_dir, "alice", modified_account, "local", target, now=5601.0)
        self.assertEqual(len(self.server.requests), 3)

        # Realm mismatch -> exit 3
        wrong_realm = AccountConfig(grant="pkce", kc_url=self.server.base_url, kc_realm="OtherRealm")
        with self.assertRaises(SensectlError) as ctx_realm:
            verify_target_keycloak(self.cache_dir, "bad", wrong_realm, "local", target, now=6000.0)
        self.assertEqual(ctx_realm.exception.exit_code, EXIT_AUTH)
        self.assertIn("realm", ctx_realm.exception.message)

        # Origin mismatch -> exit 3
        wrong_origin = AccountConfig(grant="pkce", kc_url="https://other-kc.example.org", kc_realm="StackV")
        with self.assertRaises(SensectlError) as ctx_origin:
            verify_target_keycloak(self.cache_dir, "bad2", wrong_origin, "local", target, now=6000.0)
        self.assertEqual(ctx_origin.exception.exit_code, EXIT_AUTH)
        self.assertIn("trusts", ctx_origin.exception.message)

        # Older orchestrator omitting keycloakRealm still passes on origin match
        self.server.system_info_payload = {"deploymentName": "Legacy", "keycloakURL": self.server.base_url}
        verify_target_keycloak(self.cache_dir, "legacy_acct", wrong_realm, "local", target, now=6000.0)

        # kc_check=False skips /system/info completely
        self.server.requests.clear()
        skip_target = TargetConfig(orch_url=self.server.base_url, kc_check=False)
        verify_target_keycloak(self.cache_dir, "bad2", wrong_origin, "local", skip_target, now=6000.0)
        self.assertEqual(self.server.requests, [])

    def test_account_config_change_invalidates_token_cache(self) -> None:
        account = AccountConfig(
            grant="password",
            kc_url=self.server.base_url,
            kc_client_id="Portal",
            username="alice",
            password="pw1",
        )
        get_access_token(self.cache_dir, "alice", account, now=1000.0)
        self.assertEqual(len(self.server.requests), 1)

        # Same config uses cache
        get_access_token(self.cache_dir, "alice", account, now=1050.0)
        self.assertEqual(len(self.server.requests), 1)

        # Modified config alters fingerprint and re-mints token
        changed = AccountConfig(
            grant="password",
            kc_url=self.server.base_url,
            kc_client_id="Portal",
            username="alice",
            password="pw2",
        )
        get_access_token(self.cache_dir, "alice", changed, now=1050.0)
        self.assertEqual(len(self.server.requests), 2)

    def test_whoami_claims_and_inspect_auth_status(self) -> None:
        claims = build_whoami_claims(self.server.access_token, target_name="prod", account_name="alice")
        self.assertEqual(
            claims,
            {
                "target": "prod",
                "account": "alice",
                "issuer": "http://127.0.0.1/realms/StackV",
                "subject": "user-123",
                "username": "alice",
                "client": "Portal",
                "realm_roles": ["ADMIN"],
                "groups": ["/sense/ops"],
                "expires": "2033-05-18T03:33:20Z",
            },
        )

        # Status on unauthenticated pkce account makes 0 network calls
        self.server.requests.clear()
        acct = AccountConfig(grant="pkce", kc_url=self.server.base_url)
        st = inspect_auth_status(self.cache_dir, "alice", acct, now=1000.0)
        self.assertFalse(st["valid"])
        self.assertEqual(st["state"], "not_logged_in")
        self.assertEqual(self.server.requests, [])

        # Refreshable and expired states on an interactive account
        dev_acct = AccountConfig(grant="device", kc_url=self.server.base_url)
        login_device(self.cache_dir, "dev", dev_acct, stderr=io.StringIO(), sleep_fn=lambda _: None, now=1000.0)
        self.server.requests.clear()

        st_valid = inspect_auth_status(self.cache_dir, "dev", dev_acct, now=1100.0)
        self.assertTrue(st_valid["valid"])
        self.assertEqual(st_valid["state"], "valid")

        st_refreshable = inspect_auth_status(self.cache_dir, "dev", dev_acct, now=1400.0)
        self.assertTrue(st_refreshable["valid"])
        self.assertEqual(st_refreshable["state"], "refreshable")

        st_expired = inspect_auth_status(self.cache_dir, "dev", dev_acct, now=3000.0)
        self.assertFalse(st_expired["valid"])
        self.assertEqual(st_expired["state"], "expired")
        self.assertEqual(self.server.requests, [])

        # Misconfigured direct account when env var is missing
        bot_acct = AccountConfig(
            grant="client_credentials",
            kc_url=self.server.base_url,
            kc_client_secret_env="MISSING_SECRET_VAR",
        )
        with mock.patch.dict(os.environ, {}):
            st_misconf = inspect_auth_status(self.cache_dir, "bot", bot_acct, now=1000.0)
        self.assertFalse(st_misconf["valid"])
        self.assertEqual(st_misconf["state"], "misconfigured")
        with mock.patch.dict(os.environ, {"MISSING_SECRET_VAR": "ok"}):
            st_ready = inspect_auth_status(self.cache_dir, "bot", bot_acct, now=1000.0)
        self.assertTrue(st_ready["valid"])
        self.assertEqual(st_ready["state"], "ready")


if __name__ == "__main__":
    unittest.main()
