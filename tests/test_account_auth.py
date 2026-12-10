"""CLI tests for `sensectl account`, `sensectl auth`, and top-level login/logout/whoami."""

from __future__ import annotations

import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from sensectl import EXIT_AUTH, EXIT_OK, EXIT_USAGE
from sensectl.cache import kc_check_path, load_version_check, save_version_check, token_cache_path
from sensectl.cli import main
from sensectl.config import TargetConfig, load_config
from test_keycloak import MockOIDCServer, _http_get_raw
from support import run_cli as _run_cli


class AccountCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = str(Path(self.tmp.name) / "config")
        self.cache_dir = str(Path(self.tmp.name) / "cache")
        self.base_args = ["--config-dir", self.cfg_dir, "--cache-dir", self.cache_dir]
        self.server = MockOIDCServer()

    def tearDown(self) -> None:
        self.server.close()
        self.tmp.cleanup()

    def test_account_add_with_target_seeding_and_legacy_fallback(self) -> None:
        self.server.system_info_payload = {
            "deploymentName": "Dev-StackV",
            "keycloakURL": self.server.base_url,
            "keycloakRealm": "CustomRealm",
            "keycloakCliClientID": "sense-ctl",
        }
        code, _, err = _run_cli(self.base_args + ["target", "add", "dev", self.server.base_url])
        self.assertEqual(code, EXIT_OK, err)

        code, out, err = _run_cli(
            self.base_args
            + [
                "account",
                "add",
                "alice",
                "--grant",
                "pkce",
                "--target",
                "dev",
                "--kc-scope",
                "offline_access",
                "--redirect-port",
                "8989",
                "--use",
            ]
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Added account 'alice'", out)

        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertEqual(cfg.default_account, "alice")
        acct = cfg.accounts["alice"]
        self.assertEqual(acct.grant, "pkce")
        self.assertEqual(acct.kc_url, self.server.base_url)
        self.assertEqual(acct.kc_realm, "CustomRealm")
        self.assertEqual(acct.kc_client_id, "sense-ctl")
        self.assertEqual(acct.kc_scope, "offline_access")
        self.assertEqual(acct.redirect_port, 8989)

        # Older orchestrator omitting realm & client ID defaults to StackV and sense-ctl
        self.server.system_info_payload = {"deploymentName": "Legacy", "keycloakURL": self.server.base_url}
        code, _, err = _run_cli(self.base_args + ["account", "add", "devacct", "--grant", "device", "--target", "dev"])
        self.assertEqual(code, EXIT_OK, err)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertEqual(cfg.accounts["devacct"].kc_realm, "StackV")
        self.assertEqual(cfg.accounts["devacct"].kc_client_id, "sense-ctl")

    def test_account_add_non_tty_missing_flags_exits_2(self) -> None:
        with mock.patch("sensectl.commands.account._is_tty", return_value=False):
            # Missing grant
            code, _, err = _run_cli(self.base_args + ["account", "add", "a1", "--kc-url", self.server.base_url])
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("--grant", err)

            # Missing kc-url
            code, _, err = _run_cli(self.base_args + ["account", "add", "a1", "--grant", "device"])
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("--kc-url", err)

            # Missing password for password grant
            code, _, err = _run_cli(
                self.base_args
                + ["account", "add", "pw1", "--grant", "password", "--kc-url", self.server.base_url, "--username", "u"]
            )
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("--password", err)

            # Missing client secret for client_credentials grant
            code, _, err = _run_cli(
                self.base_args + ["account", "add", "bot1", "--grant", "client_credentials", "--kc-url", self.server.base_url]
            )
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("--client-secret", err)

            # redirect-port rejected on non-pkce grant
            code, _, err = _run_cli(
                self.base_args
                + [
                    "account",
                    "add",
                    "dev1",
                    "--grant",
                    "device",
                    "--kc-url",
                    self.server.base_url,
                    "--redirect-port",
                    "8989",
                ]
            )
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("--redirect-port", err)

    def test_account_add_interactive_tty_uses_getpass_for_secrets(self) -> None:
        with mock.patch("sensectl.commands.account._is_tty", return_value=True), mock.patch(
            "builtins.input", side_effect=["password", self.server.base_url, "alice"]
        ), mock.patch("sensectl.commands.account.getpass.getpass", return_value="top-secret-pw") as gp:
            code, out, err = _run_cli(self.base_args + ["account", "add", "interactive-pw"])

        self.assertEqual(code, EXIT_OK, err)
        gp.assert_called_once()
        self.assertNotIn("top-secret-pw", out)
        self.assertNotIn("top-secret-pw", err)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertEqual(cfg.accounts["interactive-pw"].username, "alice")
        self.assertEqual(cfg.accounts["interactive-pw"].password, "top-secret-pw")

    def test_account_show_and_list_redact_secrets_and_set_use_remove_lifecycle(self) -> None:
        code, _, err = _run_cli(
            self.base_args
            + [
                "account",
                "add",
                "pw-acct",
                "--grant",
                "password",
                "--kc-url",
                self.server.base_url,
                "--username",
                "alice",
                "--password-stdin",
                "--use",
            ],
            stdin="super-secret-password\n",
        )
        self.assertEqual(code, EXIT_OK, err)
        code, _, err = _run_cli(
            self.base_args + ["account", "set", "pw-acct", "--client-secret-stdin"],
            stdin="super-secret-client\n",
        )
        self.assertEqual(code, EXIT_OK, err)

        # account show plain text redacts secrets
        code, out, err = _run_cli(self.base_args + ["account", "show"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertNotIn("super-secret-password", out)
        self.assertNotIn("super-secret-client", out)
        self.assertIn("password: <redacted>", out)
        self.assertIn("kc_client_secret: <redacted>", out)

        # account show --json redacts secrets
        code, out, err = _run_cli(self.base_args + ["account", "show", "pw-acct", "--json"])
        self.assertEqual(code, EXIT_OK, err)
        shown = json.loads(out)
        self.assertEqual(shown["password"], "<redacted>")
        self.assertEqual(shown["kc_client_secret"], "<redacted>")

        # account list and --json never reveal secrets
        code, out, err = _run_cli(self.base_args + ["account", "list"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("* pw-acct", out)
        self.assertNotIn("super-secret", out)

        code, out, err = _run_cli(self.base_args + ["account", "list", "--json"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertNotIn("super-secret", out)

        # account set switches stored secrets to *_env and enables kc_insecure_tls
        code, _, err = _run_cli(
            self.base_args
            + [
                "account",
                "set",
                "pw-acct",
                "--password-env",
                "MY_PW_ENV",
                "--client-secret-env",
                "MY_CS_ENV",
                "--kc-insecure-tls",
            ]
        )
        self.assertEqual(code, EXIT_OK, err)
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        acct = cfg.accounts["pw-acct"]
        self.assertIsNone(acct.password)
        self.assertEqual(acct.password_env, "MY_PW_ENV")
        self.assertIsNone(acct.kc_client_secret)
        self.assertEqual(acct.kc_client_secret_env, "MY_CS_ENV")
        self.assertTrue(acct.kc_insecure_tls)

        # No-op set exits 2
        code, _, _ = _run_cli(self.base_args + ["account", "set", "pw-acct"])
        self.assertEqual(code, EXIT_USAGE)

        # Add second account, switch default with account use, then remove
        code, _, err = _run_cli(
            self.base_args + ["account", "add", "bot", "--grant", "client_credentials", "--kc-url", self.server.base_url, "--client-secret-env", "BOT_SEC"]
        )
        self.assertEqual(code, EXIT_OK, err)
        code, out, err = _run_cli(self.base_args + ["account", "use", "bot"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Default account set to 'bot'", out)

        # Mint token and check cache deletion on account remove
        code, _, err = _run_cli(self.base_args + ["auth", "token", "-a", "bot"], env={"BOT_SEC": "secret-val"})
        self.assertEqual(code, EXIT_OK, err)
        self.assertTrue(token_cache_path(Path(self.cache_dir), "bot").exists())

        code, _, err = _run_cli(self.base_args + ["account", "remove", "bot"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertFalse(token_cache_path(Path(self.cache_dir), "bot").exists())
        cfg = load_config(Path(self.cfg_dir) / "config.json")
        self.assertNotIn("bot", cfg.accounts)
        self.assertIsNone(cfg.default_account)


class AuthCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = str(Path(self.tmp.name) / "config")
        self.cache_dir = str(Path(self.tmp.name) / "cache")
        self.base_args = ["--config-dir", self.cfg_dir, "--cache-dir", self.cache_dir]
        self.server = MockOIDCServer()

        # Add default target pointing at mock server
        code, _, err = _run_cli(self.base_args + ["target", "add", "local", self.server.base_url, "--use"])
        self.assertEqual(code, EXIT_OK, err)

    def tearDown(self) -> None:
        self.server.close()
        self.tmp.cleanup()

    def test_login_refuses_password_and_client_credentials_with_exit_2(self) -> None:
        _run_cli(
            self.base_args
            + [
                "account",
                "add",
                "pw",
                "--grant",
                "password",
                "--kc-url",
                self.server.base_url,
                "--username",
                "alice",
                "--password-stdin",
            ],
            stdin="pw123\n",
        )
        _run_cli(
            self.base_args
            + [
                "account",
                "add",
                "bot",
                "--grant",
                "client_credentials",
                "--kc-url",
                self.server.base_url,
                "--client-secret-stdin",
            ],
            stdin="sec123\n",
        )
        self.server.requests.clear()

        code, _, err = _run_cli(self.base_args + ["login", "-a", "pw"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("mints its own tokens", err)

        code, _, err = _run_cli(self.base_args + ["auth", "login", "-a", "bot"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("mints its own tokens", err)
        self.assertEqual(self.server.requests, [])

    def test_pkce_login_whoami_token_status_and_logout_cli_flow(self) -> None:
        _run_cli(self.base_args + ["account", "add", "alice", "--grant", "pkce", "--kc-url", self.server.base_url, "--use"])

        # auth status before login: exit 3, no network calls, no browser launch
        self.server.requests.clear()
        with mock.patch("sensectl.keycloak.webbrowser.open") as wb:
            code, out, err = _run_cli(self.base_args + ["auth", "status", "--json"])
        self.assertEqual(code, EXIT_AUTH, err)
        wb.assert_not_called()
        self.assertEqual(self.server.requests, [])
        status_before = json.loads(out)
        self.assertEqual(status_before["state"], "not_logged_in")
        self.assertFalse(status_before["valid"])

        # Top-level `login` with real loopback callback
        def fake_browser(auth_url: str) -> bool:
            _, _, headers = _http_get_raw(auth_url)
            _http_get_raw(headers["location"])
            return True

        with mock.patch("sensectl.keycloak.webbrowser.open", side_effect=fake_browser):
            code, out, err = _run_cli(self.base_args + ["login"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "")
        self.assertIn("Logged in as alice", err)
        self.assertNotIn(self.server.access_token, err)

        # Account-only login skips the implicit target.
        self.assertEqual(stat.S_IMODE(token_cache_path(Path(self.cache_dir), "alice").stat().st_mode), 0o600)
        self.assertFalse(kc_check_path(Path(self.cache_dir), "alice", "local").exists())

        self.server.system_info_payload["keycloakRealm"] = "Other"

        # Top-level `whoami` returns claims JSON without raw token
        code, out, err = _run_cli(self.base_args + ["whoami"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertNotIn(self.server.access_token, out)
        claims = json.loads(out)
        self.assertEqual(
            set(claims.keys()),
            {"target", "account", "issuer", "subject", "username", "client", "realm_roles", "groups", "expires"},
        )
        self.assertEqual(claims["target"], "local")
        self.assertEqual(claims["account"], "alice")
        self.assertEqual(claims["username"], "alice")
        self.assertEqual(claims["realm_roles"], ["ADMIN"])
        self.assertEqual(claims["groups"], ["/sense/ops"])

        # `auth token` prints ONLY raw access token
        code, out, err = _run_cli(self.base_args + ["auth", "token"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(err, "")
        self.assertEqual(out, f"{self.server.access_token}\n")

        # `auth token --json` adds the type and the expiry truncated to whole seconds, and never the refresh token
        cache_file = token_cache_path(Path(self.cache_dir), "alice")
        cached = json.loads(cache_file.read_text())
        cached["expires_at"] = 1900000000.9
        cache_file.write_text(json.dumps(cached))
        code, out, err = _run_cli(self.base_args + ["auth", "token", "--json"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(err, "")
        self.assertNotIn("rt-1", out)
        self.assertEqual(
            json.loads(out),
            {"access_token": self.server.access_token, "token_type": "Bearer", "expires_at": 1900000000},
        )
        self.assertIsInstance(json.loads(out)["expires_at"], int)

        code, _, err = _run_cli(self.base_args + ["auth", "token"], env={"SENSECTL_TARGET": "local"})
        self.assertEqual(code, EXIT_AUTH, err)

        # `auth status` after login: exit 0, no tokens printed, no network calls
        self.server.requests.clear()
        code, out, err = _run_cli(self.base_args + ["auth", "status"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("state: valid", out)
        self.assertNotIn(self.server.access_token, out)
        self.assertNotIn("rt-1", out)
        self.assertEqual(self.server.requests, [])

        # Top-level `logout` clears cache and calls Keycloak logout
        code, out, err = _run_cli(self.base_args + ["logout"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "")
        self.assertIn("Logged out account 'alice'", err)
        self.assertFalse(token_cache_path(Path(self.cache_dir), "alice").exists())

    def test_device_login_via_cli_and_keycloak_mismatch_rejection(self) -> None:
        _run_cli(self.base_args + ["account", "add", "dev", "--grant", "device", "--kc-url", self.server.base_url])
        _run_cli(
            self.base_args + ["account", "add", "wrong", "--grant", "device", "--kc-url", "https://other-kc.example.org"]
        )

        # Mismatched target Keycloak fails with exit 3 before calling /auth/device
        self.server.requests.clear()
        code, _, err = _run_cli(self.base_args + ["auth", "login", "-t", "local", "-a", "wrong"])
        self.assertEqual(code, EXIT_AUTH)
        self.assertIn("trusts", err)
        self.assertFalse(any(r["path"].endswith("/auth/device") for r in self.server.requests))

        # Matching target succeeds
        self.server.device_poll_outcomes = ["pending", "ok"]
        with mock.patch("sensectl.keycloak.time.sleep", return_value=None):
            code, _, err = _run_cli(self.base_args + ["auth", "login", "-t", "local", "-a", "dev"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("WDJB-MJHT", err)
        self.assertIn("Logged in as alice", err)

    def test_login_whoami_and_token_warn_on_an_out_of_range_target_without_changing_their_result(self) -> None:
        code, _, err = _run_cli(
            self.base_args + ["account", "add", "dev", "--grant", "device", "--kc-url", self.server.base_url]
        )
        self.assertEqual(code, EXIT_OK, err)
        self.server.system_version = "28.1"
        self.server.device_interval = 0.01
        # setUp's `target add` cached an unknown version; start these commands without a marker.
        (Path(self.cache_dir) / "version-check" / "local.json").unlink()
        warning = "sensectl: warning: target 'local' runs SENSE-O 28.1, outside this sensectl's supported range"
        version_path = "/StackV-web/restapi/system/version"
        self.server.requests.clear()

        code, _, login_err = _run_cli(self.base_args + ["login", "-t", "local", "-a", "dev"])
        self.assertEqual(code, EXIT_OK, login_err)
        self.assertEqual(login_err.count(warning), 1)
        self.assertIn("Logged in as alice", login_err)
        version_requests = [r for r in self.server.requests if r["path"] == version_path]
        self.assertEqual(len(version_requests), 1)

        # With kc_check off the issuer check sends nothing, and the version check still runs.
        code, _, err = _run_cli(self.base_args + ["target", "set", "local", "--no-kc-check"])
        self.assertEqual(code, EXIT_OK, err)
        self.server.requests.clear()
        code, out, whoami_err = _run_cli(self.base_args + ["whoami", "-t", "local", "-a", "dev"])
        self.assertEqual(code, EXIT_OK, whoami_err)
        self.assertEqual(whoami_err.count(warning), 1)
        self.assertEqual(json.loads(out)["target"], "local")
        self.assertEqual([r["path"] for r in self.server.requests], [version_path])
        version_requests.extend(self.server.requests)

        # The warning goes to stderr only, so auth token's stdout stays the bare token or its JSON object.
        code, out, token_err = _run_cli(self.base_args + ["auth", "token", "-t", "local", "-a", "dev"])
        self.assertEqual(code, EXIT_OK, token_err)
        self.assertEqual(token_err.count(warning), 1)
        self.assertEqual(out, f"{self.server.access_token}\n")
        code, out, json_err = _run_cli(self.base_args + ["auth", "token", "--json", "-t", "local", "-a", "dev"])
        self.assertEqual(code, EXIT_OK, json_err)
        self.assertEqual(json_err.count(warning), 1)
        self.assertEqual(json.loads(out)["access_token"], self.server.access_token)
        self.assertEqual(len([r for r in self.server.requests if r["path"] == version_path]), 1)

        for request in version_requests:
            self.assertNotIn("authorization", request["headers"])
        for err in (login_err, whoami_err, token_err, json_err):
            self.assertNotIn(self.server.access_token, err)

        # A default target alone is not resolved for these commands, so they send no version request.
        self.server.requests.clear()
        for command in (["login"], ["whoami"], ["auth", "token"], ["auth", "token", "--json"]):
            code, _, err = _run_cli(self.base_args + command + ["-a", "dev"])
            self.assertEqual(code, EXIT_OK, err)
            self.assertNotIn("warning", err)
        self.assertEqual([r for r in self.server.requests if r["path"] == version_path], [])

    def test_target_add_warns_on_an_out_of_range_orchestrator_and_reads_it_fresh(self) -> None:
        version_path = "/StackV-web/restapi/system/version"
        # The target as discovery will save it, so the in-range marker is fresh and valid when target add runs.
        marked = TargetConfig(orch_url=self.server.base_url, deployment_name="Mock-StackV")
        save_version_check(Path(self.cache_dir), "prod", marked, "26.09")
        self.assertEqual(load_version_check(Path(self.cache_dir), "prod", marked), (True, "26.09"))
        self.server.system_version = "28.1"
        self.server.requests.clear()

        code, out, err = _run_cli(self.base_args + ["target", "add", "prod", self.server.base_url])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Added target 'prod'", out)
        self.assertIn("target 'prod' runs SENSE-O 28.1, outside this sensectl's supported range", err)
        self.assertIn(f"{self.server.base_url}/StackV-web/cli/sensectl", err)
        self.assertIn("prod", load_config(Path(self.cfg_dir) / "config.json").targets)
        version_requests = [r for r in self.server.requests if r["path"] == version_path]
        self.assertEqual(len(version_requests), 1)
        self.assertNotIn("authorization", version_requests[0]["headers"])

        # The fresh read replaced the stale in-range answer, so the next command warns from the marker.
        self.assertEqual(load_version_check(Path(self.cache_dir), "prod", marked), (True, "28.1"))

        # Without discovery, target add makes no request to the orchestrator, so it does not check the version.
        self.server.requests.clear()
        code, _, err = _run_cli(self.base_args + ["target", "add", "offline", self.server.base_url, "--no-discover"])
        self.assertEqual((code, err), (EXIT_OK, ""))
        self.assertEqual(self.server.requests, [])

    def test_auth_status_passes_the_active_target_to_account_resolution(self) -> None:
        for name in ("cfg-acct", "tgt-acct"):
            code, _, err = _run_cli(
                self.base_args
                + ["account", "add", name, "--grant", "password", "--kc-url", self.server.base_url,
                   "--username", name, "--password-stdin"],
                stdin="pw\n",
            )
            self.assertEqual(code, EXIT_OK, err)
        _run_cli(self.base_args + ["account", "use", "cfg-acct"])
        _run_cli(self.base_args + ["target", "set", "local", "--default-account", "tgt-acct"])

        code, out, err = _run_cli(self.base_args + ["auth", "status", "--json"], env={"SENSECTL_ACCOUNT": ""})
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(json.loads(out)["account"], "tgt-acct")

    def test_secrets_passed_as_argv_values_are_refused_without_saving(self) -> None:
        for flag in ("--password", "--client-secret", "--kc-client-secret"):
            with self.subTest(flag=flag):
                code, _, err = _run_cli(
                    self.base_args
                    + ["account", "add", "leak", "--grant", "password", "--kc-url", self.server.base_url]
                    + ["--username", "u", flag, "hunter2"]
                )
                self.assertEqual(code, EXIT_USAGE)
                self.assertIn("process listings", err)
                self.assertNotIn("hunter2", err)
        config_file = Path(self.cfg_dir) / "config.json"
        if config_file.exists():
            self.assertNotIn("leak", load_config(config_file).accounts)
            self.assertNotIn("hunter2", config_file.read_text())

    def test_secret_stdin_flags_clear_flags_and_conflicts(self) -> None:
        add = ["account", "add", "pw", "--grant", "password", "--kc-url", self.server.base_url, "--username", "u"]
        code, _, err = _run_cli(self.base_args + add + ["--password-stdin"], stdin="pw1\n")
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(load_config(Path(self.cfg_dir) / "config.json").accounts["pw"].password, "pw1")

        with mock.patch("sensectl.commands.account._is_tty", return_value=False):
            for extra, stdin, expected in (
                (["--password-stdin"], "", "must not be empty"),
                (["--password-stdin", "--clear-password"], "x\n", "--clear-password"),
                (["--password-stdin", "--client-secret-stdin"], "x\n", "one secret"),
                (["--password-stdin", "--password-env", "PW"], "x\n", "--password-env"),
            ):
                with self.subTest(extra=extra):
                    code, _, err = _run_cli(self.base_args + ["account", "set", "pw"] + extra, stdin=stdin)
                    self.assertEqual(code, EXIT_USAGE)
                    self.assertIn(expected, err)

        code, _, err = _run_cli(self.base_args + ["account", "set", "pw", "--clear-password", "--password-env", "PW"])
        self.assertEqual(code, EXIT_OK, err)
        acct = load_config(Path(self.cfg_dir) / "config.json").accounts["pw"]
        self.assertIsNone(acct.password)
        self.assertEqual(acct.password_env, "PW")

    def test_removing_account_or_target_cleans_references_and_check_markers(self) -> None:
        for target in ("t1", "t2"):
            code, _, err = _run_cli(
                self.base_args + ["target", "add", target, self.server.base_url, "--no-discover", "--default-account", "bob"]
            )
            self.assertEqual(code, EXIT_OK, err)
        code, _, err = _run_cli(
            self.base_args + ["account", "add", "bob", "--grant", "device", "--kc-url", self.server.base_url]
        )
        self.assertEqual(code, EXIT_OK, err)

        cache = Path(self.cache_dir)
        markers = {pair: kc_check_path(cache, *pair) for pair in (("bob", "t1"), ("carol", "t1"), ("bob", "t2"))}
        for path in markers.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")

        code, _, err = _run_cli(self.base_args + ["target", "remove", "t1"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertFalse(markers[("bob", "t1")].exists())
        self.assertFalse(markers[("carol", "t1")].exists())
        self.assertTrue(markers[("bob", "t2")].exists())

        code, out, err = _run_cli(self.base_args + ["account", "remove", "bob"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("t2", out)
        self.assertIsNone(load_config(Path(self.cfg_dir) / "config.json").targets["t2"].default_account)
        self.assertFalse(markers[("bob", "t2")].exists())


if __name__ == "__main__":
    unittest.main()
