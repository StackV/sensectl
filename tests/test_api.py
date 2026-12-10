"""Behavioral tests for `sensectl api` using localhost mock orchestrator and Keycloak servers."""

from __future__ import annotations

import http.server
import io
import json
import os
from pathlib import Path
import socketserver
import sys
import tempfile
import threading
import time
from typing import Any, Optional
import unittest
from unittest import mock
from urllib.parse import urlsplit

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from sensectl import (
    EXIT_AUTH,
    EXIT_ERROR,
    EXIT_NETWORK,
    EXIT_OK,
    EXIT_USAGE,
    EXIT_WRITE_REFUSED,
    SUPPORTED_SENSE_O,
)
from sensectl.cli import main
from sensectl.commands import api as api_module
from test_keycloak import MockOIDCServer, _free_local_port, version_response
from support import run_cli as _run_cli


class _FastHTTPServer(http.server.HTTPServer):
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A client that gave up on purpose (the --timeout test) is expected, not a failure to print.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


class MockOrchestratorServer:
    """Localhost HTTP server emulating StackV orchestrator REST and discovery endpoints."""

    def __init__(self, keycloak_url: str, *, keycloak_realm: str = "StackV") -> None:
        self.requests: list[dict[str, Any]] = []
        self.system_info_status = 200
        self.system_info_payload: dict[str, Any] = {
            "deploymentName": "Test-StackV",
            "keycloakURL": keycloak_url,
            "keycloakRealm": keycloak_realm,
        }
        self.next_response: Optional[dict[str, Any]] = None
        # None answers /system/version with 404; a str is served as its version key, bytes as the whole body, and a
        # (status, bytes) pair as is.
        self.system_version: Any = None

        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _handle(self, method: str) -> None:
                parsed = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length) if length > 0 else b""
                headers_lower = {k.lower(): v for k, v in self.headers.items()}
                record = {
                    "method": method,
                    "path": parsed.path,
                    "query": parsed.query,
                    "raw_path": self.path,
                    "headers": headers_lower,
                    "body": raw_body,
                }
                parent.requests.append(record)

                if parsed.path == "/StackV-web/restapi/system/info" and method == "GET":
                    body = json.dumps(parent.system_info_payload).encode("utf-8")
                    self._write_response(
                        parent.system_info_status,
                        body,
                        {"Content-Type": "application/json"},
                        head_only=False,
                    )
                    return

                if parsed.path == "/StackV-web/restapi/system/version" and method == "GET":
                    status, body = version_response(parent.system_version)
                    self._write_response(status, body, {"Content-Type": "application/json"}, head_only=False)
                    return

                override = parent.next_response
                if override is not None:
                    parent.next_response = None
                    time.sleep(float(override.get("delay", 0)))
                    status = int(override.get("status", 200))
                    resp_headers = dict(override.get("headers", {}))
                    raw = override.get("body", b"")
                    if isinstance(raw, str):
                        raw = raw.encode("utf-8")
                    self._write_response(status, raw, resp_headers, head_only=(method == "HEAD"))
                    return

                echo = {
                    "method": method,
                    "path": parsed.path,
                    "query": parsed.query,
                    "body": raw_body.decode("utf-8", errors="replace"),
                    "accept": headers_lower.get("accept"),
                    "content_type": headers_lower.get("content-type"),
                    "has_auth": "authorization" in headers_lower,
                }
                body = json.dumps(echo, separators=(",", ":")).encode("utf-8")
                self._write_response(
                    200,
                    body,
                    {"Content-Type": "application/json; charset=utf-8", "X-Test-Echo": "yes"},
                    head_only=(method == "HEAD"),
                )

            def _write_response(
                self,
                status: int,
                body: bytes,
                headers: dict[str, str],
                *,
                head_only: bool,
            ) -> None:
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                if status != 204:
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not head_only and status != 204 and body:
                    self.wfile.write(body)

            def do_GET(self) -> None:
                self._handle("GET")

            def do_HEAD(self) -> None:
                self._handle("HEAD")

            def do_OPTIONS(self) -> None:
                self._handle("OPTIONS")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_PUT(self) -> None:
                self._handle("PUT")

            def do_PATCH(self) -> None:
                self._handle("PATCH")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = _FastHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class ApiCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = str(Path(self.tmp.name) / "config")
        self.cache_dir = str(Path(self.tmp.name) / "cache")
        self.base_args = ["--config-dir", self.cfg_dir, "--cache-dir", self.cache_dir]

        self.kc = MockOIDCServer()
        self.orch = MockOrchestratorServer(self.kc.base_url)

        # Configure a read-only target, a writable target, and password + client_credentials accounts.
        self._must_ok(["target", "add", "ro", self.orch.base_url, "--no-discover", "--use"])
        self._must_ok(["target", "add", "rw", self.orch.base_url, "--no-discover"])
        self._must_ok(["target", "set", "rw", "--allow-writes"])
        self._must_ok(
            [
                "account",
                "add",
                "alice",
                "--grant",
                "password",
                "--kc-url",
                self.kc.base_url,
                "--username",
                "alice",
                "--password-stdin",
                "--use",
            ],
            stdin=b"secret-pw\n",
        )
        self._must_ok(
            [
                "account",
                "add",
                "bot",
                "--grant",
                "client_credentials",
                "--kc-url",
                self.kc.base_url,
                "--client-secret-stdin",
            ],
            stdin=b"bot-secret\n",
        )
        self._must_ok(["target", "set", "ro", "--default-account", "alice"])
        self.kc.requests.clear()
        self.orch.requests.clear()

    def tearDown(self) -> None:
        self.orch.close()
        self.kc.close()
        self.tmp.cleanup()

    def _must_ok(self, args: list[str], stdin: Optional[bytes] = None) -> None:
        code, _, err = _run_cli(self.base_args + args, stdin=stdin)
        self.assertEqual(code, EXIT_OK, err)

    def test_read_only_methods_get_head_options_and_status_line(self) -> None:
        # GET (lowercase -> uppercased), relative path without leading slash
        code, out, err = _run_cli(self.base_args + ["api", "get", "service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertRegex(
            err,
            r"^HTTP 200 GET /StackV-web/restapi/service \(\d+\.\d{3}s\) \[target=ro account=alice\]\n$",
        )
        parsed = json.loads(out)
        self.assertEqual(parsed["method"], "GET")
        self.assertEqual(parsed["path"], "/StackV-web/restapi/service")
        self.assertEqual(parsed["accept"], "application/json")
        self.assertTrue(parsed["has_auth"])
        # Verify pretty-printed JSON by default
        self.assertIn('\n  "method": "GET"', out)
        # Verify Bearer token was actually sent
        api_req = [r for r in self.orch.requests if r["path"] == "/StackV-web/restapi/service"][-1]
        self.assertEqual(api_req["headers"]["authorization"], f"Bearer {self.kc.access_token}")
        # Verify the version check, /system/info check, and token mint each ran once
        self.assertEqual(len(self.kc.requests), 1)
        self.assertEqual(sum(1 for r in self.orch.requests if r["path"] == "/StackV-web/restapi/system/info"), 1)
        self.assertEqual([r["path"] for r in self.orch.requests][0], "/StackV-web/restapi/system/version")
        self.assertEqual(len(self.orch.requests), 3)

        # HEAD is read-only and returns empty body; cached version, kc-check, and token are reused
        self.kc.requests.clear()
        self.orch.requests.clear()
        code, out, err = _run_cli(self.base_args + ["api", "head", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "")
        self.assertIn("HTTP 200 HEAD /StackV-web/restapi/service", err)
        self.assertEqual(self.kc.requests, [])
        self.assertEqual(len(self.orch.requests), 1)
        self.assertEqual(self.orch.requests[0]["method"], "HEAD")

        # OPTIONS is read-only and context-root /StackV-web/ path resolves without /restapi prefix
        code, out, err = _run_cli(self.base_args + ["api", "options", "/StackV-web/openapi/next/openapi.json"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("HTTP 200 OPTIONS /StackV-web/openapi/next/openapi.json", err)
        self.assertEqual(json.loads(out)["path"], "/StackV-web/openapi/next/openapi.json")

    def test_write_guard_refuses_before_auth_and_allows_override_or_writable_target(self) -> None:
        for method in ("POST", "post", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.kc.requests.clear()
                self.orch.requests.clear()
                code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "-a", "bot", method, "/service"])
                self.assertEqual(code, EXIT_WRITE_REFUSED)
                self.assertEqual(out, "")
                self.assertIn("read-only", err)
                # Write guard runs before Keycloak check and token acquisition
                self.assertEqual(self.kc.requests, [])
                self.assertEqual(self.orch.requests, [])

        # Even --anon writes are refused on a read-only target
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "POST", "/service"])
        self.assertEqual(code, EXIT_WRITE_REFUSED)
        self.assertEqual(self.orch.requests, [])

        # --allow-write permits POST on read-only target
        code, out, err = _run_cli(
            self.base_args + ["api", "-t", "ro", "-a", "bot", "--allow-write", "post", "/service", "-d", '{"a":1}']
        )
        self.assertEqual(code, EXIT_OK, err)
        body = json.loads(out)
        self.assertEqual(body["method"], "POST")
        self.assertEqual(body["body"], '{"a":1}')
        self.assertEqual(body["content_type"], "application/json")

        # Target with allow_writes=true permits DELETE without --allow-write
        code, out, err = _run_cli(self.base_args + ["api", "-t", "rw", "-a", "bot", "DELETE", "/service/123"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(json.loads(out)["method"], "DELETE")
        self.assertIn("[target=rw account=bot]", err)

    def test_anon_skips_account_loading_and_keycloak_check(self) -> None:
        # Remove default account and point target at no account; --anon must still succeed
        self._must_ok(["target", "add", "noacct", self.orch.base_url, "--no-discover"])
        self.kc.requests.clear()
        self.orch.requests.clear()

        code, out, err = _run_cli(self.base_args + ["api", "-t", "noacct", "--anon", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("[target=noacct account=anon]", err)
        self.assertEqual(self.kc.requests, [])
        # The version check and the API request were sent, no /system/info probe
        self.assertEqual(
            [r["path"] for r in self.orch.requests],
            ["/StackV-web/restapi/system/version", "/StackV-web/restapi/service"],
        )
        self.assertNotIn("authorization", self.orch.requests[1]["headers"])
        self.assertFalse(json.loads(out)["has_auth"])

    def test_data_inline_file_and_stdin_with_content_type_defaults_and_override(self) -> None:
        # Inline string gets default Content-Type: application/json
        code, out, err = _run_cli(
            self.base_args + ["api", "-t", "rw", "--anon", "POST", "/service", "-d", '{"name":"demo"}']
        )
        self.assertEqual(code, EXIT_OK, err)
        parsed = json.loads(out)
        self.assertEqual(parsed["body"], '{"name":"demo"}')
        self.assertEqual(parsed["content_type"], "application/json")

        # @FILE reads payload bytes from file
        payload_file = Path(self.tmp.name) / "payload.json"
        payload_file.write_text('{"from":"file"}\n', encoding="utf-8")
        code, out, err = _run_cli(
            self.base_args + ["api", "-t", "rw", "--anon", "PUT", "/service/1", "-d", f"@{payload_file}"]
        )
        self.assertEqual(code, EXIT_OK, err)
        parsed = json.loads(out)
        self.assertEqual(parsed["body"], '{"from":"file"}\n')
        self.assertEqual(parsed["content_type"], "application/json")

        # @- reads payload from stdin and honors explicit Content-Type override
        code, out, err = _run_cli(
            self.base_args
            + [
                "api",
                "-t",
                "rw",
                "--anon",
                "POST",
                "/service/text",
                "-d",
                "@-",
                "-H",
                "Content-Type: text/plain",
            ],
            stdin=b"hello from stdin\n",
        )
        self.assertEqual(code, EXIT_OK, err)
        parsed = json.loads(out)
        self.assertEqual(parsed["body"], "hello from stdin\n")
        self.assertEqual(parsed["content_type"], "text/plain")

        # Missing @file fails with exit code 2 without hitting server
        self.orch.requests.clear()
        code, _, err = _run_cli(
            self.base_args + ["api", "-t", "rw", "--anon", "POST", "/service", "-d", "@/no/such/file.json"]
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no such data file", err)
        self.assertEqual(self.orch.requests, [])

        # Bare '@' fails with exit code 2
        code, _, _ = _run_cli(self.base_args + ["api", "-t", "rw", "--anon", "POST", "/service", "-d", "@"])
        self.assertEqual(code, EXIT_USAGE)

    def test_headers_and_query_encoding_and_merging(self) -> None:
        self.orch.requests.clear()
        code, out, err = _run_cli(
            self.base_args
            + [
                "api",
                "-t",
                "ro",
                "--anon",
                "-H",
                "Accept: text/plain",
                "-H",
                "X-Custom-One: value 1",
                "-H",
                "X-Custom-Two: a:b:c",
                "-Q",
                "owner=alice smith",
                "-Q",
                "filter=a&b=c",
                "-Q",
                "empty=",
                "GET",
                "/service/list?state=READY",
            ]
        )
        self.assertEqual(code, EXIT_OK, err)
        req = self.orch.requests[-1]
        self.assertEqual(
            req["raw_path"],
            "/StackV-web/restapi/service/list?state=READY&owner=alice+smith&filter=a%26b%3Dc&empty=",
        )
        self.assertEqual(req["headers"]["accept"], "text/plain")
        self.assertEqual(req["headers"]["x-custom-one"], "value 1")
        self.assertEqual(req["headers"]["x-custom-two"], "a:b:c")
        self.assertIn("state=READY&owner=alice+smith&filter=a%26b%3Dc&empty=", err)
        self.assertEqual(json.loads(out)["query"], "state=READY&owner=alice+smith&filter=a%26b%3Dc&empty=")

        # Invalid -H and -Q fail with exit code 2 without contacting server
        self.orch.requests.clear()
        for bad_args in (
            ["-H", "MissingColon"],
            ["-H", ": value"],
            ["-H", "Bad Name: value"],
            ["-H", "X-Bad: val\r\nInjected: 1"],
            ["-Q", "noequals"],
            ["-Q", "=missingkey"],
        ):
            with self.subTest(bad_args=bad_args):
                code, _, _ = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", *bad_args, "GET", "/system/info"])
                self.assertEqual(code, EXIT_USAGE)
        self.assertEqual(self.orch.requests, [])

    def test_pretty_vs_raw_output_and_include_and_quiet_flags(self) -> None:
        # --raw writes compact JSON verbatim without adding formatting
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "--raw", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertNotIn("\n", out)
        self.assertTrue(out.startswith('{"method":"GET"'))

        # -i prints response status and headers to stderr; stdout stays body-only
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-i", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("HTTP 200 GET /StackV-web/restapi/service", err)
        self.assertIn("HTTP/1.1 200 OK\n", err)
        self.assertIn("X-Test-Echo: yes\n", err)
        self.assertEqual(json.loads(out)["method"], "GET")

        # -q omits status line on stderr; -q with -i still prints headers
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out)["method"], "GET")

        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-q", "-i", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertNotIn("[target=ro", err)
        self.assertIn("HTTP/1.1 200 OK\n", err)
        self.assertIn("X-Test-Echo: yes\n", err)

        # Non-JSON response is written verbatim even without --raw
        self.orch.next_response = {
            "status": 200,
            "headers": {"Content-Type": "text/plain"},
            "body": "plain text body",
        }
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/plain"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "plain text body")

        # Invalid JSON with application/json header falls back to raw output cleanly
        self.orch.next_response = {
            "status": 200,
            "headers": {"Content-Type": "application/json"},
            "body": "not-json{",
        }
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/broken-json"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "not-json{")

    def test_waits_for_slow_responses_by_default_and_timeout_reports_the_request_as_sent(self) -> None:
        timeouts: list[Optional[float]] = []
        real_request = api_module.http_request

        def spy(*args: Any, **kwargs: Any) -> Any:
            timeouts.append(kwargs.get("timeout"))
            return real_request(*args, **kwargs)

        with mock.patch.object(api_module, "http_request", spy):
            code, _, err = _run_cli(self.base_args + ["api", "--anon", "-q", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(timeouts, [None])

        self.orch.next_response = {"status": 200, "body": "{}", "delay": 0.6}
        code, _, err = _run_cli(
            self.base_args + ["api", "-t", "rw", "--anon", "--timeout", "0.2", "PUT", "/service/abc/cancel"]
        )
        self.assertEqual(code, EXIT_NETWORK)
        self.assertIn("no response within 0.2s", err)
        self.assertIn("may still be acting on it", err)
        self.assertEqual(self.orch.requests[-1]["method"], "PUT")

        for bad in ("0", "-1", "soon"):
            with self.subTest(timeout=bad):
                code, _, _ = _run_cli(self.base_args + ["api", "--anon", "--timeout", bad, "GET", "/x"])
                self.assertEqual(code, EXIT_USAGE)

    def _version_requests(self, server: Optional[MockOrchestratorServer] = None) -> list[dict[str, Any]]:
        requests = (server or self.orch).requests
        return [r for r in requests if r["path"] == "/StackV-web/restapi/system/version"]

    def test_version_outside_the_supported_range_warns_without_changing_the_result(self) -> None:
        self.orch.system_version = "26.9"
        in_code, in_out, in_err = _run_cli(self.base_args + ["api", "-t", "rw", "--anon", "-q", "GET", "/service"])
        self.assertEqual(in_code, EXIT_OK, in_err)
        self.assertEqual(in_err, "")

        self.orch.system_version = "28.0"
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        warning = (
            f"sensectl: warning: target 'ro' runs SENSE-O 28.0, outside this sensectl's supported range "
            f"{SUPPORTED_SENSE_O}; the copy matched to it is at {self.orch.base_url}/StackV-web/cli/sensectl\n"
        )
        self.assertEqual((code, out, err), (in_code, in_out, warning))

        # With an account the cached result still warns, and no second version request is sent.
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "-q", "GET", "/service"])
        self.assertEqual((code, err), (EXIT_OK, warning))
        self.assertEqual(len(self._version_requests()), 2)
        self.assertTrue(any("authorization" in r["headers"] for r in self.orch.requests))
        for request in self._version_requests():
            self.assertNotIn("authorization", request["headers"])

        # 28 pads to 28.0, so it is out of range too.
        self.orch.system_version = "28"
        self._must_ok(["target", "add", "bare", self.orch.base_url, "--no-discover"])
        code, _, err = _run_cli(self.base_args + ["api", "-t", "bare", "--anon", "-q", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("target 'bare' runs SENSE-O 28, outside", err)

    def test_unwritable_cache_leaves_the_command_running(self) -> None:
        self.orch.system_version = "28.1"
        cache = Path(self.cache_dir)
        cache.mkdir(parents=True, exist_ok=True)
        cache.chmod(0o500)
        try:
            code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        finally:
            cache.chmod(0o700)
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(json.loads(out)["path"], "/StackV-web/restapi/service")
        self.assertIn("target 'ro' runs SENSE-O 28.1", err)

    def test_version_marker_lasts_an_hour_for_the_target_url_and_goes_with_the_target(self) -> None:
        self.orch.system_version = "26.09"
        self._must_ok(["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        marker = Path(self.cache_dir) / "version-check" / "ro.json"
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        text = marker.read_text(encoding="utf-8")
        self.assertEqual(json.loads(text)["version"], "26.09")
        self.assertNotIn("token", text)
        self.assertNotIn(self.kc.access_token, text)

        self._must_ok(["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        self.assertEqual(len(self._version_requests()), 1)

        payload = json.loads(text)
        payload["checked_at"] -= 3600
        marker.write_text(json.dumps(payload), encoding="utf-8")
        self._must_ok(["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        self.assertEqual(len(self._version_requests()), 2)

        # A marker written for the old URL is ignored once the target points elsewhere.
        other = MockOrchestratorServer(self.kc.base_url)
        self.addCleanup(other.close)
        other.system_version = "28.1"
        self._must_ok(["target", "set", "ro", "--url", other.base_url])
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-q", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("target 'ro' runs SENSE-O 28.1", err)
        self.assertEqual(len(self._version_requests(other)), 1)

        self._must_ok(["target", "remove", "ro"])
        self.assertFalse(marker.exists())

    def test_unknown_version_is_silent_and_cached_for_the_hour(self) -> None:
        cases = {
            "missing-endpoint": None,
            "not-json": b"<html>Not Found</html>",
            "not-an-object": b'["26.09"]',
            "no-version": b'{"git.commit.id.abbrev": "abc1234"}',
            "not-dotted-integers": "1.0-SNAPSHOT",
            "too-long": "9" * 5000,
            "not-200": (500, b'{"version": "28.1"}'),
        }
        for name, system_version in cases.items():
            with self.subTest(case=name):
                self.orch.system_version = system_version
                self.orch.requests.clear()
                self._must_ok(["target", "add", name, self.orch.base_url, "--no-discover"])
                # Without discovery, target add sends the orchestrator nothing.
                self.assertEqual(self.orch.requests, [])
                for _ in range(2):
                    code, out, err = _run_cli(self.base_args + ["api", "-t", name, "--anon", "-q", "GET", "/service"])
                    self.assertEqual((code, err), (EXIT_OK, ""))
                    self.assertEqual(json.loads(out)["path"], "/StackV-web/restapi/service")
                self.assertEqual(len(self._version_requests()), 1)
                marker = Path(self.cache_dir) / "version-check" / f"{name}.json"
                self.assertIsNone(json.loads(marker.read_text(encoding="utf-8"))["version"])

    def test_origin_locking_rejects_absolute_urls_and_traversal_without_network(self) -> None:
        self.kc.requests.clear()
        self.orch.requests.clear()
        # The full list of rejected paths is in test_target; this pins only that rejection precedes any request.
        code, _, _ = _run_cli(self.base_args + ["api", "-t", "ro", "GET", "/StackV-web/%2e%2e/admin"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertEqual(self.kc.requests, [])
        self.assertEqual(self.orch.requests, [])

    def test_exit_codes_0_through_5(self) -> None:
        # Exit 0: 204 No Content and 304 Not Modified
        self.orch.next_response = {"status": 204, "headers": {}, "body": b""}
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/empty"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "")
        self.assertIn("HTTP 204 GET /StackV-web/restapi/empty", err)

        self.orch.next_response = {"status": 304, "headers": {}, "body": b""}
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/cached"])
        self.assertEqual(code, EXIT_OK, err)

        # Exit 1: a redirect, which is reported and not followed
        self.orch.next_response = {
            "status": 302,
            "headers": {"Location": "https://evil.example.org/steal"},
            "body": b"redirected",
        }
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "-i", "GET", "/redir"])
        self.assertEqual(code, EXIT_ERROR, err)
        self.assertIn("HTTP 302 GET /StackV-web/restapi/redir", err)
        self.assertIn("Location: https://evil.example.org/steal", err)
        self.assertIn("redirect not followed: https://evil.example.org/steal", err)
        self.assertEqual(out, "redirected")

        # Exit 3: a redirect to a Keycloak login page means the request was not authenticated
        self.orch.next_response = {
            "status": 302,
            "headers": {
                "Location": "https://kc.example.org/realms/StackV/protocol/openid-connect/auth?client_id=Portal"
            },
            "body": b"",
        }
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/addon"])
        self.assertEqual(code, EXIT_AUTH, err)
        self.assertIn("redirected to a Keycloak login page", err)

        # Exit 1: 4xx and 5xx responses
        self.orch.next_response = {
            "status": 404,
            "headers": {"Content-Type": "application/problem+json"},
            "body": '{"error":"not_found"}',
        }
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/missing"])
        self.assertEqual(code, EXIT_ERROR)
        self.assertIn("HTTP 404 GET /StackV-web/restapi/missing", err)
        self.assertEqual(json.loads(out), {"error": "not_found"})

        self.orch.next_response = {
            "status": 500,
            "headers": {"Content-Type": "application/json"},
            "body": '{"error":"boom"}',
        }
        code, out, err = _run_cli(self.base_args + ["api", "-t", "ro", "--anon", "GET", "/boom"])
        self.assertEqual(code, EXIT_ERROR)
        self.assertIn("HTTP 500", err)

        # Exit 2: usage/config errors (no target, no account, unknown target, unknown account, invalid method)
        empty_cfg_dir = str(Path(self.tmp.name) / "empty-config")
        code, _, err = _run_cli(["--config-dir", empty_cfg_dir, "--cache-dir", self.cache_dir, "api", "GET", "/x"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no target", err)

        self._must_ok(["target", "add", "bare", self.orch.base_url, "--no-discover"])
        self._must_ok(["account", "remove", "alice"])
        code, _, err = _run_cli(self.base_args + ["api", "-t", "bare", "GET", "/x"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no account", err)

        code, _, _ = _run_cli(self.base_args + ["api", "-t", "missing-target", "GET", "/service"])
        self.assertEqual(code, EXIT_USAGE)
        code, _, _ = _run_cli(self.base_args + ["api", "-t", "ro", "-a", "missing-acct", "GET", "/service"])
        self.assertEqual(code, EXIT_USAGE)
        code, _, _ = _run_cli(self.base_args + ["api", "-t", "ro", "BAD METHOD", "/service"])
        self.assertEqual(code, EXIT_USAGE)

        # Exit 3: Keycloak issuer mismatch (refused before token request)
        self._must_ok(
            [
                "account",
                "add",
                "wrong-kc",
                "--grant",
                "client_credentials",
                "--kc-url",
                "https://other-kc.example.org",
                "--client-secret-stdin",
            ],
            stdin=b"sec\n",
        )
        self.kc.requests.clear()
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "-a", "wrong-kc", "GET", "/service"])
        self.assertEqual(code, EXIT_AUTH)
        self.assertIn("trusts", err)
        self.assertEqual(self.kc.requests, [])

        # An account on the target's Keycloak server but another realm
        self._must_ok(
            [
                "account",
                "add",
                "wrong-realm",
                "--grant",
                "client_credentials",
                "--kc-url",
                self.kc.base_url,
                "--kc-realm",
                "OtherRealm",
                "--client-secret-stdin",
            ],
            stdin=b"sec\n",
        )

        # kc_check=false allows calling despite realm mismatch
        self._must_ok(["target", "set", "rw", "--no-kc-check"])
        code, _, err = _run_cli(self.base_args + ["api", "-t", "rw", "-a", "wrong-realm", "GET", "/service"])
        self.assertEqual(code, EXIT_OK, err)

        # Exit 3: Keycloak rejects credentials
        self.kc.token_status = 401
        code, _, err = _run_cli(self.base_args + ["api", "-t", "ro", "-a", "bot", "GET", "/service"])
        self.assertEqual(code, EXIT_AUTH)
        self.assertIn("invalid_grant", err)
        self.kc.token_status = 200

        # Exit 4: write guard refusal
        code, _, _ = _run_cli(self.base_args + ["api", "-t", "ro", "DELETE", "/service/1"])
        self.assertEqual(code, EXIT_WRITE_REFUSED)

        # Exit 5: network error (closed localhost port)
        closed_port = _free_local_port()
        self._must_ok(["target", "add", "down", f"http://127.0.0.1:{closed_port}", "--no-discover"])
        code, _, err = _run_cli(self.base_args + ["api", "-t", "down", "--anon", "GET", "/service"])
        self.assertEqual(code, EXIT_NETWORK)
        self.assertIn("could not reach", err)


if __name__ == "__main__":
    unittest.main()
