"""Unit tests for http_client, target commands, and CLI grammar."""

from __future__ import annotations

from email.message import Message
import io
import json
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.request

CLI_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from sensectl import EXIT_NETWORK, EXIT_OK, EXIT_USAGE, SUPPORTED_SENSE_O, SensectlError, __version__
from sensectl.cli import main
from sensectl.config import load_config
from sensectl.http_client import HttpResponse, _NoRedirectHandler, build_ssl_context, http_request, resolve_api_url
from support import run_cli as _run_cli


def _make_headers(pairs: list[tuple[str, str]]) -> Message:
    msg = Message()
    for key, value in pairs:
        msg[key] = value
    return msg


class _FakeUrlopenResponse:
    def __init__(self, status: int, body: bytes, headers: list[tuple[str, str]], reason: str = "OK") -> None:
        self.status = status
        self.reason = reason
        self.headers = _make_headers(headers)
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeUrlopenResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class UrlResolutionAndHttpTests(unittest.TestCase):
    def test_relative_paths_resolve_against_restapi_or_context_root(self) -> None:
        base = "https://orch.example.org:8443/StackV-web/"
        self.assertEqual(
            resolve_api_url(base, "/system/version"),
            ("https://orch.example.org:8443/StackV-web/restapi/system/version", "/StackV-web/restapi/system/version"),
        )
        self.assertEqual(
            resolve_api_url(base, "system/version"),
            ("https://orch.example.org:8443/StackV-web/restapi/system/version", "/StackV-web/restapi/system/version"),
        )
        self.assertEqual(
            resolve_api_url(base, "/StackV-web/openapi/next/openapi.json"),
            (
                "https://orch.example.org:8443/StackV-web/openapi/next/openapi.json",
                "/StackV-web/openapi/next/openapi.json",
            ),
        )
        self.assertEqual(
            resolve_api_url(base, "../openapi/next/openapi.json"),
            (
                "https://orch.example.org:8443/StackV-web/openapi/next/openapi.json",
                "/StackV-web/openapi/next/openapi.json",
            ),
        )

    def test_query_merging_and_encoding(self) -> None:
        url, target = resolve_api_url(
            "https://orch.example.org",
            "/service/list?state=READY",
            query_params=[("owner", "a b"), ("tag", "x&y")],
        )
        self.assertEqual(target, "/StackV-web/restapi/service/list?state=READY&owner=a+b&tag=x%26y")
        self.assertEqual(url, f"https://orch.example.org{target}")

    def test_spaces_and_non_ascii_are_percent_encoded_and_existing_escapes_kept(self) -> None:
        _, target = resolve_api_url("https://orch.example.org", "instances/my vm?note=a b&tag=café")
        self.assertEqual(target, "/StackV-web/restapi/instances/my%20vm?note=a%20b&tag=caf%C3%A9")

        _, target = resolve_api_url("https://orch.example.org", "drivers/urn%3Aogf%2Fx")
        self.assertEqual(target, "/StackV-web/restapi/drivers/urn%3Aogf%2Fx")

    def test_refuses_absolute_urls_and_context_root_escapes(self) -> None:
        bad_paths = (
            "",
            "https://evil.example.org/StackV-web/restapi/system/info",
            "http://evil.example.org/x",
            "//evil.example.org/StackV-web/restapi/x",
            "/../../etc/passwd",
            "../../etc/passwd",
            "/StackV-web/../admin",
            "/StackV-web/%2e%2e/admin",
            "/StackV-web/%2e%2e%2fadmin",
            "/StackV-web/../StackV-web/restapi/system/info",
            "/StackV-web\\..\\admin",
            "/system/info\r\nX-Injected: 1",
        )
        for bad in bad_paths:
            with self.subTest(path=bad):
                with self.assertRaises(SensectlError) as ctx:
                    resolve_api_url("https://orch.example.org", bad)
                self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)

    def test_ssl_context_and_no_redirect_handler(self) -> None:
        strict_ctx = build_ssl_context(insecure_tls=False)
        self.assertTrue(strict_ctx.check_hostname)
        self.assertEqual(strict_ctx.verify_mode, ssl.CERT_REQUIRED)

        insecure_ctx = build_ssl_context(insecure_tls=True)
        self.assertFalse(insecure_ctx.check_hostname)
        self.assertEqual(insecure_ctx.verify_mode, ssl.CERT_NONE)

        handler = _NoRedirectHandler()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example.org"))

    def test_http_request_handles_success_streams_headers_and_tls(self) -> None:
        captured: dict[str, object] = {}

        class FakeOpener:
            def open(self, req: urllib.request.Request, timeout: float = 0) -> _FakeUrlopenResponse:
                captured["req"] = req
                captured["timeout"] = timeout
                return _FakeUrlopenResponse(201, req.data or b"", [("Content-Type", "application/json")], "Created")

        def fake_build_opener(*handlers: object) -> FakeOpener:
            captured["handlers"] = handlers
            return FakeOpener()

        with mock.patch("sensectl.http_client.urllib.request.build_opener", side_effect=fake_build_opener):
            resp = http_request(
                "post",
                "https://orch.example.org/StackV-web/restapi/echo",
                headers=[("Content-Type", "application/json"), ("X-Custom", "v1")],
                data=io.BytesIO(b'{"hello":"world"}'),
                insecure_tls=True,
                timeout=12.5,
            )

        self.assertEqual(resp.status, 201)
        self.assertEqual(resp.body, b'{"hello":"world"}')
        self.assertEqual(resp.get_header("content-type"), "application/json")
        self.assertEqual(captured["timeout"], 12.5)
        req = captured["req"]
        assert isinstance(req, urllib.request.Request)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.data, b'{"hello":"world"}')
        self.assertEqual(req.get_header("X-custom"), "v1")
        self.assertEqual(req.get_header("User-agent"), f"sensectl/{__version__}")

        handlers = captured["handlers"]
        assert isinstance(handlers, tuple)
        self.assertTrue(any(isinstance(h, _NoRedirectHandler) for h in handlers))
        https_handlers = [h for h in handlers if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https_handlers), 1)
        self.assertEqual(https_handlers[0]._context.verify_mode, ssl.CERT_NONE)

    def test_http_request_returns_http_error_as_response(self) -> None:
        err = urllib.error.HTTPError(
            "https://orch.example.org/StackV-web/restapi/redirect",
            302,
            "Found",
            _make_headers([("Location", "https://evil.example.org/steal")]),
            io.BytesIO(b"redirected"),
        )
        fake_opener = mock.Mock()
        fake_opener.open.side_effect = err
        with mock.patch("sensectl.http_client.urllib.request.build_opener", return_value=fake_opener):
            resp = http_request("GET", "https://orch.example.org/StackV-web/restapi/redirect")
        self.assertEqual(resp.status, 302)
        self.assertEqual(resp.get_header("Location"), "https://evil.example.org/steal")
        self.assertEqual(resp.body, b"redirected")

    def test_transport_errors_map_to_exit_network(self) -> None:
        errors = (
            urllib.error.URLError("connection refused"),
            TimeoutError("timed out"),
            ssl.SSLError("certificate verify failed"),
        )
        for exc in errors:
            with self.subTest(exc=type(exc).__name__):
                fake_opener = mock.Mock()
                fake_opener.open.side_effect = exc
                with mock.patch("sensectl.http_client.urllib.request.build_opener", return_value=fake_opener):
                    with self.assertRaises(SensectlError) as ctx:
                        http_request("GET", "https://orch.example.org/StackV-web/restapi/system/info")
                self.assertEqual(ctx.exception.exit_code, EXIT_NETWORK)


class TargetCommandsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = str(Path(self.tmp.name) / "config")
        self.cache_dir = str(Path(self.tmp.name) / "cache")
        self.base_args = ["--config-dir", self.cfg_dir, "--cache-dir", self.cache_dir]
        # `target add` asks the orchestrator for its version; the targets here are not real hosts.
        offline = mock.patch(
            "sensectl.version_check.http_request",
            side_effect=SensectlError("could not reach the orchestrator", EXIT_NETWORK),
        )
        self.version_request = offline.start()
        self.addCleanup(offline.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_target_add_discovers_system_info_and_normalizes_url(self) -> None:
        payload = {
            "deploymentName": "ESnet-Dev",
            "deploymentHost": "dev.example.org",
            "keycloakURL": "https://kc.example.org:8543",
            "keycloakRealm": "SenseDev",
            "keycloakCliClientID": "sense-ctl",
        }
        fake_resp = HttpResponse(
            status=200,
            reason="OK",
            headers=(("Content-Type", "application/json"),),
            body=json.dumps(payload).encode("utf-8"),
            elapsed=0.01,
        )
        version_resp = HttpResponse(
            status=200,
            reason="OK",
            headers=(("Content-Type", "application/json"),),
            body=b'{"version": "26.09"}',
            elapsed=0.01,
        )
        # The discovery probe and the version check each import http_request, so each has its own mock.
        with mock.patch("sensectl.commands.target.http_request", return_value=fake_resp) as req_mock, mock.patch(
            "sensectl.version_check.http_request", return_value=version_resp
        ) as version_mock:
            code, out, err = _run_cli(
                self.base_args + ["target", "add", "dev", "https://dev.example.org/StackV-web/"]
            )

        self.assertEqual(code, EXIT_OK, err)
        req_mock.assert_called_once()
        self.assertEqual(req_mock.call_args.args[0], "GET")
        self.assertEqual(req_mock.call_args.args[1], "https://dev.example.org/StackV-web/restapi/system/info")
        version_mock.assert_called_once()
        self.assertEqual(version_mock.call_args.args[1], "https://dev.example.org/StackV-web/restapi/system/version")
        self.assertIn("Added target 'dev'", out)
        self.assertIn("deployment_name: ESnet-Dev", out)
        self.assertIn("keycloakURL: https://kc.example.org:8543", out)
        self.assertIn("keycloakRealm: SenseDev", out)
        self.assertIn("keycloakCliClientID: sense-ctl", out)

        cfg = load_config(Path(self.cfg_dir) / "config.json")
        target = cfg.targets["dev"]
        self.assertEqual(target.orch_url, "https://dev.example.org")
        self.assertEqual(target.deployment_name, "ESnet-Dev")
        self.assertFalse(target.allow_writes)
        self.assertFalse(target.insecure_tls)
        self.assertTrue(target.kc_check)

    def test_target_add_asks_the_version_with_the_targets_tls_setting_and_a_short_timeout(self) -> None:
        info = HttpResponse(status=200, reason="OK", headers=(), body=b"{}", elapsed=0.01)
        with mock.patch("sensectl.commands.target.http_request", return_value=info):
            code, _, err = _run_cli(
                self.base_args + ["target", "add", "lab", "https://lab.example.org", "--insecure-tls"]
            )
        self.assertEqual(code, EXIT_OK, err)
        self.version_request.assert_called_once()
        self.assertTrue(self.version_request.call_args.kwargs["insecure_tls"])
        self.assertEqual(self.version_request.call_args.kwargs["timeout"], 10.0)

    def test_target_add_handles_older_orchestrator_without_realm_or_client_id(self) -> None:
        payload = {"deploymentName": "Legacy-Orch", "keycloakURL": "https://kc.example.org"}
        fake_resp = HttpResponse(
            status=200,
            reason="OK",
            headers=(("Content-Type", "application/json"),),
            body=json.dumps(payload).encode("utf-8"),
            elapsed=0.01,
        )
        with mock.patch("sensectl.commands.target.http_request", return_value=fake_resp):
            code, out, err = _run_cli(self.base_args + ["target", "add", "old", "https://old.example.org"])

        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("deployment_name: Legacy-Orch", out)
        self.assertIn("keycloakURL: https://kc.example.org", out)
        self.assertNotIn("keycloakRealm:", out)
        self.assertNotIn("keycloakCliClientID:", out)

    def test_target_add_no_discover_skips_http_probe(self) -> None:
        with mock.patch("sensectl.commands.target.http_request") as req_mock:
            code, out, err = _run_cli(
                self.base_args + ["target", "add", "offline", "https://offline.example.org/StackV-web", "--no-discover"]
            )
        self.assertEqual(code, EXIT_OK, err)
        req_mock.assert_not_called()
        self.assertIn("Added target 'offline'", out)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertEqual(cfg.targets["offline"].orch_url, "https://offline.example.org")
        self.assertIsNone(cfg.targets["offline"].deployment_name)

    def test_target_add_unreachable_server_exits_5(self) -> None:
        with mock.patch(
            "sensectl.commands.target.http_request",
            side_effect=SensectlError("could not reach https://down.example.org", EXIT_NETWORK),
        ):
            code, _, err = _run_cli(self.base_args + ["target", "add", "down", "https://down.example.org"])
        self.assertEqual(code, EXIT_NETWORK)
        self.assertIn("--no-discover", err)

    def test_target_add_non_200_system_info_warns_and_saves(self) -> None:
        fake_resp = HttpResponse(
            status=404,
            reason="Not Found",
            headers=(),
            body=b"not found",
            elapsed=0.01,
        )
        with mock.patch("sensectl.commands.target.http_request", return_value=fake_resp):
            code, out, err = _run_cli(self.base_args + ["target", "add", "legacy", "https://legacy.example.org"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("HTTP 404", err)
        self.assertIn("Added target 'legacy'", out)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertIn("legacy", cfg.targets)

    def test_target_list_show_set_use_remove_lifecycle(self) -> None:
        code, out, err = _run_cli(self.base_args + ["target", "list"])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(out, "")
        self.assertIn("No targets configured", err)

        code, _, err = _run_cli(
            self.base_args + ["target", "add", "prod", "https://prod.example.org/StackV-web/", "--no-discover"]
        )
        self.assertEqual(code, EXIT_OK, err)
        code, _, err = _run_cli(
            self.base_args + ["target", "add", "dev", "https://dev.example.org", "--no-discover", "--use"]
        )
        self.assertEqual(code, EXIT_OK, err)

        # Duplicate add refused
        code, _, _ = _run_cli(
            self.base_args + ["target", "add", "dev", "https://dev.example.org", "--no-discover"]
        )
        self.assertEqual(code, EXIT_USAGE)

        # Set fields on prod
        code, _, err = _run_cli(
            self.base_args
            + [
                "target",
                "set",
                "prod",
                "--url",
                "https://prod2.example.org/StackV-web",
                "--default-account",
                "alice",
                "--allow-writes",
                "--insecure-tls",
                "--no-kc-check",
            ]
        )
        self.assertEqual(code, EXIT_OK, err)

        # No-op set refused
        code, _, _ = _run_cli(self.base_args + ["target", "set", "prod"])
        self.assertEqual(code, EXIT_USAGE)

        # Switch default target to prod
        code, out, err = _run_cli(self.base_args + ["target", "use", "prod"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Default target set to 'prod'", out)

        # List shows default marker and updated settings
        code, out, err = _run_cli(self.base_args + ["target", "list"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("* prod", out)
        self.assertIn("https://prod2.example.org", out)
        self.assertIn("writes=yes", out)
        self.assertIn("default_account=alice", out)

        # Show without name uses default target
        code, out, err = _run_cli(self.base_args + ["target", "show", "--json"])
        self.assertEqual(code, EXIT_OK, err)
        shown = json.loads(out)
        self.assertEqual(shown["name"], "prod")
        self.assertTrue(shown["is_default"])
        self.assertTrue(shown["allow_writes"])
        self.assertTrue(shown["insecure_tls"])
        self.assertFalse(shown["kc_check"])

        # Plain-text show
        code, out, err = _run_cli(self.base_args + ["target", "show", "prod"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("orch_url: https://prod2.example.org", out)
        self.assertIn("allow_writes: true", out)

        # Clear default_account
        code, _, err = _run_cli(self.base_args + ["target", "set", "prod", "--default-account", ""])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIsNone(load_config(Path(self.cfg_dir) / "config.json").targets["prod"].default_account)

        # Remove default target clears default_target
        code, _, err = _run_cli(self.base_args + ["target", "remove", "prod"])
        self.assertEqual(code, EXIT_OK, err)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertNotIn("prod", cfg.targets)
        self.assertIsNone(cfg.default_target)

        # Unknown target fails with exit 2
        code, _, _ = _run_cli(self.base_args + ["target", "show", "missing"])
        self.assertEqual(code, EXIT_USAGE)


class CliGrammarTests(unittest.TestCase):
    def test_help_lists_all_top_level_commands(self) -> None:
        code, out, _ = _run_cli(["--help"])
        self.assertEqual(code, EXIT_OK)
        for cmd in (
            "api",
            "target",
            "account",
            "auth",
            "login",
            "logout",
            "whoami",
            "init",
            "doctor",
            "config",
            "version",
        ):
            self.assertIn(cmd, out)

    def test_no_args_exits_usage(self) -> None:
        code, _, err = _run_cli([])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("usage: sensectl", err)

    def test_version_command_matches_package_version(self) -> None:
        code, out, err = _run_cli(["version"])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(err, "")
        self.assertEqual(out.strip(), f"sensectl {__version__}\nsupported SENSE-O: {SUPPORTED_SENSE_O}")


if __name__ == "__main__":
    unittest.main()
