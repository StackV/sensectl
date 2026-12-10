"""CLI tests for `sensectl init`, `sensectl doctor` / `config doctor`, and `sensectl config migrate`."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Optional
import unittest
from unittest import mock

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from sensectl import EXIT_AUTH, EXIT_ERROR, EXIT_OK, EXIT_USAGE
from sensectl.cache import (
    TokenCacheEntry,
    config_fingerprint,
    save_token_cache,
    save_version_check,
    token_cache_path,
    version_check_path,
)
from sensectl.cli import main
from sensectl.commands.config_cmd import find_legacy_home, find_py_client_file
from sensectl.commands.init_cmd import _has_desktop
from sensectl.config import AccountConfig, Config, TargetConfig, load_config, save_config
from test_keycloak import MockOIDCServer, _free_local_port, _http_get_raw, make_jwt
from support import run_cli as _run_cli


class _TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg_dir = self.root / "config"
        self.cache_dir = self.root / "cache"
        self.config_file = self.cfg_dir / "config.json"
        self.base_args = ["--config-dir", str(self.cfg_dir), "--cache-dir", str(self.cache_dir)]

    def tearDown(self) -> None:
        self.tmp.cleanup()


class InitCommandTests(_TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = MockOIDCServer()
        self.server.device_interval = 1
        self.server.system_info_payload = {
            "deploymentName": "Dev-StackV",
            "keycloakURL": self.server.base_url,
            "keycloakRealm": "DevRealm",
            "keycloakCliClientID": "sense-ctl",
        }

    def tearDown(self) -> None:
        self.server.close()
        super().tearDown()

    def _token_posts(self) -> list[dict[str, Any]]:
        return [r for r in self.server.requests if r["method"] == "POST"]

    def test_device_no_login_creates_read_only_target_and_account_with_defaults(self) -> None:
        code, out, err = _run_cli(
            self.base_args
            + ["init", self.server.base_url, "--device", "--no-login", "--target", "dev", "--account", "alice"]
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Configured target 'dev'", out)
        self.assertIn("sensectl login -a alice", err)
        self.assertEqual(self._token_posts(), [])

        config = load_config(self.config_file)
        target = config.targets["dev"]
        self.assertEqual(target.orch_url, self.server.base_url)
        self.assertFalse(target.allow_writes)
        self.assertEqual(target.default_account, "alice")
        self.assertEqual(target.deployment_name, "Dev-StackV")
        account = config.accounts["alice"]
        self.assertEqual(account.grant, "device")
        self.assertEqual(
            (account.kc_url, account.kc_realm, account.kc_client_id),
            (self.server.base_url, "DevRealm", "sense-ctl"),
        )
        self.assertEqual((config.default_target, config.default_account), ("dev", "alice"))
        self.assertEqual(stat.S_IMODE(self.config_file.stat().st_mode), 0o600)

    def test_out_of_range_orchestrator_warns_and_is_read_fresh_on_every_run(self) -> None:
        version_path = "/StackV-web/restapi/system/version"
        args = self.base_args + ["init", self.server.base_url, "--device", "--no-login", "--target", "dev"]
        self.server.system_version = "26.09"
        code, _, err = _run_cli(args)
        self.assertEqual((code, err.count("warning")), (EXIT_OK, 0), err)

        # The marker from the first run is fresh and in range, and the second run asks again anyway.
        self.server.system_version = "28.1"
        self.server.requests.clear()
        code, out, err = _run_cli(args)
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("target 'dev' runs SENSE-O 28.1, outside this sensectl's supported range", err)
        self.assertIn(f"{self.server.base_url}/StackV-web/cli/sensectl", err)
        self.assertIn("Configured target 'dev'", out)
        version_requests = [r for r in self.server.requests if r["path"] == version_path]
        self.assertEqual(len(version_requests), 1)
        self.assertNotIn("authorization", version_requests[0]["headers"])
        self.assertIn("dev", load_config(self.config_file).targets)

        # Signing in runs login's own check, which asks fresh too, and the warning appears once.
        self.server.device_interval = 0.01
        login_args = self.base_args + ["init", self.server.base_url, "--device", "--target", "dev"]
        for system_version, warnings in (("28.1", 1), ("26.09", 0)):
            with self.subTest(system_version=system_version):
                self.server.system_version = system_version
                self.server.requests.clear()
                code, _, err = _run_cli(login_args)
                self.assertEqual(code, EXIT_OK, err)
                self.assertIn("Logged in as alice", err)
                self.assertEqual(err.count("sensectl: warning: target 'dev' runs SENSE-O"), warnings, err)
                self.assertEqual(len([r for r in self.server.requests if r["path"] == version_path]), 1)

    def test_pkce_flag_runs_browser_login(self) -> None:
        def fake_browser(auth_url: str) -> bool:
            _, _, headers = _http_get_raw(auth_url)
            _http_get_raw(headers["location"])
            return True

        with mock.patch("sensectl.keycloak.webbrowser.open", side_effect=fake_browser):
            code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--pkce", "--target", "dev"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Logged in as alice", err)
        self.assertEqual(load_config(self.config_file).accounts["dev-user"].grant, "pkce")
        self.assertTrue(token_cache_path(self.cache_dir, "dev-user").is_file())

    def test_headless_default_selects_device_and_logs_in(self) -> None:
        code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--target", "dev"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("WDJB-MJHT", err)
        self.assertIn("Logged in as alice", err)
        self.assertEqual(load_config(self.config_file).accounts["dev-user"].grant, "device")
        self.assertTrue(token_cache_path(self.cache_dir, "dev-user").is_file())

    def test_desktop_tty_default_selects_pkce(self) -> None:
        with mock.patch("sensectl.commands.init_cmd._is_tty", return_value=True), mock.patch(
            "sensectl.commands.init_cmd._has_desktop", return_value=True
        ):
            code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--no-login"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(load_config(self.config_file).accounts["dev-stackv-user"].grant, "pkce")

    def test_tty_without_desktop_and_explicit_device_select_device(self) -> None:
        with mock.patch("sensectl.commands.init_cmd._is_tty", return_value=True), mock.patch(
            "sensectl.commands.init_cmd._has_desktop", return_value=False
        ):
            code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--no-login"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(load_config(self.config_file).accounts["dev-stackv-user"].grant, "device")

        with mock.patch("sensectl.commands.init_cmd._is_tty", return_value=True), mock.patch(
            "sensectl.commands.init_cmd._has_desktop", return_value=True
        ):
            code, _, err = _run_cli(
                self.base_args + ["init", self.server.base_url, "--device", "--no-login", "--account", "second"]
            )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(load_config(self.config_file).accounts["second"].grant, "device")

    def test_desktop_detection(self) -> None:
        self.assertTrue(_has_desktop({}, "darwin"))
        self.assertFalse(_has_desktop({"SSH_CONNECTION": "1.2.3.4 22 5.6.7.8 22"}, "darwin"))
        self.assertFalse(_has_desktop({}, "linux"))
        self.assertTrue(_has_desktop({"DISPLAY": ":0"}, "linux"))
        self.assertTrue(_has_desktop({"WAYLAND_DISPLAY": "wayland-0"}, "linux"))
        self.assertFalse(_has_desktop({"DISPLAY": ":0", "SSH_TTY": "/dev/pts/1"}, "linux"))

    def test_names_derive_from_deployment_name_and_scope_and_insecure_tls_are_stored(self) -> None:
        self.server.system_info_payload["deploymentName"] = "My Lab_01"
        code, _, err = _run_cli(
            self.base_args
            + ["init", self.server.base_url, "--device", "--no-login", "--scope", "offline_access", "--insecure-tls"]
        )
        self.assertEqual(code, EXIT_OK, err)
        config = load_config(self.config_file)
        self.assertEqual(list(config.targets), ["my-lab_01"])
        self.assertTrue(config.targets["my-lab_01"].insecure_tls)
        account = config.accounts["my-lab_01-user"]
        self.assertEqual(account.kc_scope, "offline_access")
        self.assertTrue(account.kc_insecure_tls)

    def test_prompts_for_url_on_a_terminal_and_fails_without_one(self) -> None:
        with mock.patch("sensectl.commands.init_cmd._is_tty", return_value=True), mock.patch(
            "sensectl.commands.init_cmd._prompt_text", return_value=self.server.base_url
        ) as prompt:
            code, _, err = _run_cli(self.base_args + ["init", "--device", "--no-login"])
        self.assertEqual(code, EXIT_OK, err)
        prompt.assert_called_once()
        self.assertEqual(len(load_config(self.config_file).targets), 1)

        code, _, err = _run_cli(self.base_args + ["init"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("missing orchestrator URL", err)

    def test_rerun_updates_same_target_and_resets_allow_writes(self) -> None:
        args = self.base_args + ["init", self.server.base_url, "--device", "--no-login"]
        self.assertEqual(_run_cli(args)[0], EXIT_OK)
        self.assertEqual(_run_cli(self.base_args + ["target", "set", "dev-stackv", "--allow-writes"])[0], EXIT_OK)

        self.server.system_info_payload["keycloakRealm"] = "Moved"
        code, _, err = _run_cli(args + ["--scope", "offline_access"])
        self.assertEqual(code, EXIT_OK, err)

        config = load_config(self.config_file)
        self.assertEqual(list(config.targets), ["dev-stackv"])
        self.assertEqual(list(config.accounts), ["dev-stackv-user"])
        self.assertFalse(config.targets["dev-stackv"].allow_writes)
        self.assertEqual(config.accounts["dev-stackv-user"].kc_realm, "Moved")
        self.assertEqual(config.accounts["dev-stackv-user"].kc_scope, "offline_access")

    def test_missing_keycloak_url_and_bad_probe_fail_without_writing_config(self) -> None:
        del self.server.system_info_payload["keycloakURL"]
        code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--device", "--no-login"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("reported no Keycloak URL", err)
        self.assertFalse(self.config_file.exists())

        self.server.system_info_status = 503
        code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--device", "--no-login"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("HTTP 503", err)
        self.assertFalse(self.config_file.exists())

        dead_url = f"http://127.0.0.1:{_free_local_port()}"
        code, _, err = _run_cli(self.base_args + ["init", dead_url, "--device", "--no-login"])
        self.assertEqual(code, 5)
        self.assertNotIn("--no-discover", err)
        self.assertFalse(self.config_file.exists())

    def test_existing_password_account_is_not_overwritten(self) -> None:
        _run_cli(
            self.base_args
            + ["account", "add", "bot", "--grant", "password", "--username", "u", "--password-env", "BOT_PW"]
            + ["--kc-url", self.server.base_url]
        )
        code, _, err = _run_cli(
            self.base_args + ["init", self.server.base_url, "--device", "--no-login", "--account", "bot"]
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("which init does not manage", err)
        self.assertEqual(load_config(self.config_file).accounts["bot"].grant, "password")

    def test_login_failure_keeps_configuration_and_reports_retry(self) -> None:
        self.server.device_poll_outcomes = ["denied"]
        code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--device", "--target", "dev"])
        self.assertEqual(code, EXIT_AUTH)
        self.assertIn("configuration saved", err)
        self.assertIn("sensectl login -a dev-user", err)
        self.assertIn("dev", load_config(self.config_file).targets)

    def test_pkce_and_device_flags_conflict(self) -> None:
        code, _, err = _run_cli(self.base_args + ["init", self.server.base_url, "--pkce", "--device"])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("not allowed with", err)


class DoctorCommandTests(_TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = MockOIDCServer()

    def tearDown(self) -> None:
        self.server.close()
        super().tearDown()

    def _write_config(
        self,
        *,
        orch_url: Optional[str] = None,
        kc_url: Optional[str] = None,
        insecure_tls: bool = False,
        kc_check: bool = True,
        grant: str = "device",
    ) -> AccountConfig:
        account = AccountConfig(grant=grant, kc_url=kc_url or self.server.base_url)
        config = Config(
            default_target="local",
            default_account="alice",
            targets={
                "local": TargetConfig(
                    orch_url=orch_url or self.server.base_url,
                    default_account="alice",
                    insecure_tls=insecure_tls,
                    kc_check=kc_check,
                )
            },
            accounts={"alice": account},
        )
        save_config(self.config_file, config)
        return account

    def _save_session(
        self,
        account: AccountConfig,
        *,
        expires_in: float = 300.0,
        refresh_in: Optional[float] = None,
    ) -> Path:
        now = time.time()
        entry = TokenCacheEntry(
            access_token=make_jwt(),
            expires_at=now + expires_in,
            fingerprint=config_fingerprint(account),
            refresh_token="refresh-secret" if refresh_in is not None else None,
            refresh_expires_at=(now + refresh_in) if refresh_in is not None else None,
        )
        return save_token_cache(self.cache_dir, "alice", entry)

    def _doctor(self, *extra: str) -> tuple[int, dict[str, Any], str]:
        code, out, err = _run_cli(self.base_args + ["doctor", "--json", *extra])
        return code, json.loads(out), err

    @staticmethod
    def _statuses(report: dict[str, Any]) -> dict[str, str]:
        return {check["id"]: check["status"] for check in report["checks"]}

    def test_healthy_setup_passes_without_network_login_or_printing_tokens(self) -> None:
        account = self._write_config()
        self._save_session(account)
        self.server.requests.clear()

        with mock.patch("sensectl.keycloak.webbrowser.open") as browser:
            code, out, err = _run_cli(self.base_args + ["doctor"])
        self.assertEqual(code, EXIT_OK, out + err)
        browser.assert_not_called()
        self.assertIn("PASS  python", out)
        self.assertIn("PASS  session", out)
        self.assertNotIn("FAIL", out)
        self.assertNotIn(make_jwt(), out)
        self.assertEqual([r for r in self.server.requests if r["method"] == "POST"], [])

        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(
            self._statuses(report),
            {
                "python": "PASS",
                "config_file": "PASS",
                "config_permissions": "PASS",
                "cache_permissions": "PASS",
                "target_reachable": "PASS",
                "system_info": "PASS",
                "orchestrator_version": "WARN",
                "keycloak_metadata": "PASS",
                "issuer_match": "PASS",
                "session": "PASS",
            },
        )

    def _version_check(self, report: dict[str, Any]) -> dict[str, Any]:
        return [check for check in report["checks"] if check["id"] == "orchestrator_version"][0]

    def test_orchestrator_version_check_passes_in_range_and_warns_otherwise_without_failing_doctor(self) -> None:
        account = self._write_config()
        self._save_session(account)
        version_path = "/StackV-web/restapi/system/version"
        cli_url = f"{self.server.base_url}/StackV-web/cli/sensectl"

        self.server.system_version = "26.9"
        code, report, _ = self._doctor()
        check = self._version_check(report)
        self.assertEqual((code, check["status"]), (EXIT_OK, "PASS"))
        self.assertIn("SENSE-O 26.9", check["message"])
        version_requests = [r for r in self.server.requests if r["path"] == version_path]
        self.assertEqual(len(version_requests), 1)
        self.assertNotIn("authorization", version_requests[0]["headers"])

        # A WARN alone leaves the exit code at 0, and its hint names the matched copy.
        for system_version, expected in (("28.1", "SENSE-O 28.1"), (None, "did not report a readable version")):
            with self.subTest(system_version=system_version):
                self.server.system_version = system_version
                code, report, _ = self._doctor()
                check = self._version_check(report)
                self.assertEqual((code, check["status"]), (EXIT_OK, "WARN"))
                self.assertIn(expected, check["message"])
                self.assertIn(cli_url, check["hint"])

        code, out, _ = _run_cli(self.base_args + ["doctor"])
        self.assertEqual(code, EXIT_OK, out)
        self.assertIn(f"hint: use the copy matched to this orchestrator: {cli_url}", out)

    def test_orchestrator_version_check_ignores_the_marker_and_leaves_it_alone(self) -> None:
        account = self._write_config()
        self._save_session(account)
        target = load_config(self.config_file).targets["local"]
        save_version_check(self.cache_dir, "local", target, "26.09")
        marker = version_check_path(self.cache_dir, "local")
        before = marker.read_bytes()
        self.server.system_version = "28.1"
        self.server.requests.clear()

        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._version_check(report)["status"], "WARN")
        self.assertEqual(len([r for r in self.server.requests if r["path"].endswith("/system/version")]), 1)
        self.assertEqual(marker.read_bytes(), before)

        marker.unlink()
        self._doctor()
        self.assertFalse(marker.exists())

    def test_json_structure(self) -> None:
        self._write_config()
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(set(report), {"ok", "target", "account", "summary", "checks"})
        self.assertFalse(report["ok"])
        self.assertEqual((report["target"], report["account"]), ("local", "alice"))
        self.assertEqual(set(report["summary"]), {"pass", "warn", "fail"})
        self.assertEqual(sum(report["summary"].values()), len(report["checks"]))
        for check in report["checks"]:
            self.assertEqual(set(check), {"id", "status", "message", "hint"})
            self.assertIn(check["status"], ("PASS", "WARN", "FAIL"))
        session = [c for c in report["checks"] if c["id"] == "session"][0]
        self.assertEqual(session["status"], "FAIL")
        self.assertIn("sensectl login -a alice", session["hint"])

    def test_config_doctor_is_an_alias(self) -> None:
        account = self._write_config()
        self._save_session(account)
        code, out, err = _run_cli(self.base_args + ["config", "doctor", "--json", "-t", "local", "-a", "alice"])
        self.assertEqual(code, EXIT_OK, err)
        self.assertTrue(json.loads(out)["ok"])

    def test_config_file_permissions_fail_with_chmod_hint(self) -> None:
        account = self._write_config()
        self._save_session(account)
        os.chmod(self.config_file, 0o644)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        check = [c for c in report["checks"] if c["id"] == "config_permissions"][0]
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("0644", check["message"])
        self.assertIn("chmod 600", check["hint"])

        os.chmod(self.config_file, 0o400)
        code, report, _ = self._doctor()
        self.assertEqual(self._statuses(report)["config_permissions"], "PASS")

    def test_cache_permissions_warn_on_directory_and_fail_on_token_file(self) -> None:
        account = self._write_config()
        token_file = self._save_session(account)

        os.chmod(self.cache_dir, 0o755)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._statuses(report)["cache_permissions"], "WARN")

        os.chmod(self.cache_dir, 0o700)
        os.chmod(token_file, 0o644)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["cache_permissions"], "FAIL")

    def test_unreachable_target_fails(self) -> None:
        account = self._write_config(orch_url=f"http://127.0.0.1:{_free_local_port()}")
        self._save_session(account)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        statuses = self._statuses(report)
        self.assertEqual(statuses["target_reachable"], "FAIL")
        self.assertNotIn("system_info", statuses)
        self.assertNotIn("orchestrator_version", statuses)
        self.assertEqual(statuses["keycloak_metadata"], "PASS")

    def test_system_info_failures(self) -> None:
        account = self._write_config()
        self._save_session(account)
        self.server.system_info_status = 500
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["system_info"], "FAIL")

        self.server.system_info_status = 200
        self.server.system_info_payload = {"deploymentName": "x"}
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["system_info"], "FAIL")
        self.assertNotIn("issuer_match", self._statuses(report))

        self._write_config(kc_check=False)
        self._save_session(AccountConfig(grant="device", kc_url=self.server.base_url))
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._statuses(report)["system_info"], "WARN")

    def test_insecure_tls_target_warns(self) -> None:
        account = self._write_config(insecure_tls=True)
        self._save_session(account)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._statuses(report)["target_reachable"], "WARN")

    def test_issuer_and_realm_mismatch_fail_with_remediation(self) -> None:
        account = self._write_config()
        self._save_session(account)
        self.server.system_info_payload["keycloakURL"] = "http://127.0.0.1:1"
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        check = [c for c in report["checks"] if c["id"] == "issuer_match"][0]
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("trusts http://127.0.0.1:1", check["message"])
        self.assertIn("sensectl account set alice --target local", check["hint"])

        self.server.system_info_payload["keycloakURL"] = self.server.base_url
        self.server.system_info_payload["keycloakRealm"] = "OtherRealm"
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["issuer_match"], "FAIL")

        self._write_config(kc_check=False)
        self._save_session(AccountConfig(grant="device", kc_url=self.server.base_url))
        code, report, _ = self._doctor()
        self.assertEqual(self._statuses(report)["issuer_match"], "WARN")

    def test_session_states(self) -> None:
        account = self._write_config()

        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["session"], "FAIL")

        self._save_session(account, expires_in=-60.0)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        session = [c for c in report["checks"] if c["id"] == "session"][0]
        self.assertEqual(session["status"], "FAIL")
        self.assertIn("expired", session["message"])
        self.assertIn("sensectl login -a alice", session["hint"])

        self._save_session(account, expires_in=-60.0, refresh_in=1800.0)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._statuses(report)["session"], "PASS")

        self._save_session(account, expires_in=-60.0, refresh_in=-5.0)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["session"], "FAIL")

    def test_keycloak_metadata_failures(self) -> None:
        account = self._write_config()
        self._save_session(account)

        self.server.well_known_status = 404
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        check = [c for c in report["checks"] if c["id"] == "keycloak_metadata"][0]
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("realm 'StackV'", check["message"])

        self.server.well_known_status = 200
        self.server.well_known_payload = {"issuer": "https://other-host.example.org/realms/StackV"}
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._statuses(report)["keycloak_metadata"], "WARN")

        self.server.well_known_payload = {"not": "oidc"}
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["keycloak_metadata"], "FAIL")

        self._write_config(kc_url=f"http://127.0.0.1:{_free_local_port()}")
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["keycloak_metadata"], "FAIL")

    def test_missing_invalid_and_unknown_selections(self) -> None:
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_OK)
        statuses = self._statuses(report)
        self.assertEqual(statuses["config_file"], "WARN")
        self.assertNotIn("config_permissions", statuses)

        self.cfg_dir.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text("{not json", encoding="utf-8")
        os.chmod(self.config_file, 0o600)
        code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        statuses = self._statuses(report)
        self.assertEqual(statuses["config_file"], "FAIL")
        self.assertNotIn("target_reachable", statuses)

        account = self._write_config()
        self._save_session(account)
        code, report, _ = self._doctor("-t", "nope")
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["target"], "FAIL")

        code, report, _ = self._doctor("-a", "nobody")
        self.assertEqual(code, EXIT_ERROR)
        self.assertEqual(self._statuses(report)["account"], "FAIL")

    def test_password_account_with_missing_env_is_misconfigured(self) -> None:
        self._write_config()
        config = load_config(self.config_file)
        config.accounts["alice"] = AccountConfig(
            grant="password",
            kc_url=self.server.base_url,
            username="alice",
            password_env="SENSECTL_DOCTOR_TEST_PW",
        )
        save_config(self.config_file, config)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SENSECTL_DOCTOR_TEST_PW", None)
            code, report, _ = self._doctor()
        self.assertEqual(code, EXIT_ERROR)
        session = [c for c in report["checks"] if c["id"] == "session"][0]
        self.assertEqual(session["status"], "FAIL")
        self.assertIn("SENSECTL_DOCTOR_TEST_PW", session["message"])



LEGACY_TARGET = """\
# Local WildFly.
ORCH_URL=https://localhost:8443/StackV-web/
DEFAULT_ACCOUNT=tester
ALLOW_WRITES=true
INSECURE_TLS=yes
KC_CHECK=false
"""
LEGACY_PASSWORD_ACCOUNT = """\
GRANT=password
KC_URL=https://kc.example.org:8543/
KC_REALM=
KC_CLIENT_ID=Portal
KC_CLIENT_SECRET=
USERNAME=admin
PASSWORD="s3cret # not a comment"
KC_INSECURE_TLS=false
"""
LEGACY_DEVICE_ACCOUNT = (
    "export GRANT='device'\r\n"
    "  KC_URL = https://kc.example.org:8543\r\n"
    "KC_CLIENT_ID=Portal\r\n"
    "KC_SCOPE=offline_access\r\n"
    "USERNAME=ignored\r\n"
    "PASSWORD=ignored\r\n"
    "KC_INSECURE_TLS=1"
)
LEGACY_CC_ACCOUNT = """\
GRANT=client_credentials
KC_URL=https://kc.example.org:8543
KC_CLIENT_ID=svc
KC_CLIENT_SECRET=svc-secret
"""


class ConfigMigrateTests(_TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.legacy = self.root / "legacy" / ".sense-api"
        (self.legacy / "targets").mkdir(parents=True)
        (self.legacy / "accounts").mkdir(parents=True)
        self._write("targets/local.env", LEGACY_TARGET)
        self._write("targets/local.env.example", "ORCH_URL=https://example.invalid\nBOGUS_KEY=1\n")
        self._write("targets/plain.env", "ORCH_URL=https://plain.example.org\n")
        self._write("accounts/admin.env", LEGACY_PASSWORD_ACCOUNT)
        self._write("accounts/dev.env", LEGACY_DEVICE_ACCOUNT)
        self._write("accounts/svc.env", LEGACY_CC_ACCOUNT)
        self._write("accounts/user.env.example", "GRANT=password\nUSERNAME=replace-me\n")

    def _write(self, relative: str, text: str) -> None:
        (self.legacy / relative).write_bytes(text.encode("utf-8"))

    def _snapshot(self) -> dict[str, tuple[bytes, int]]:
        return {
            str(path.relative_to(self.legacy)): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in sorted(self.legacy.rglob("*"))
            if path.is_file()
        }

    def _migrate(self, *extra: str, env: Optional[dict[str, str]] = None) -> tuple[int, str, str]:
        return _run_cli(self.base_args + ["config", "migrate", *extra], env=env)

    def test_imports_targets_and_accounts_and_leaves_sources_untouched(self) -> None:
        before = self._snapshot()
        code, out, err = self._migrate(str(self.legacy))
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(self._snapshot(), before)
        self.assertIn("Imported 5, skipped 0, failed 0.", out)
        self.assertNotIn("s3cret", out + err)
        self.assertNotIn("svc-secret", out + err)
        self.assertEqual(stat.S_IMODE(self.config_file.stat().st_mode), 0o600)

        config = load_config(self.config_file)
        self.assertEqual(sorted(config.targets), ["local", "plain"])
        self.assertEqual(sorted(config.accounts), ["admin", "dev", "svc"])

        local = config.targets["local"]
        self.assertEqual(local.orch_url, "https://localhost:8443")
        self.assertEqual(local.default_account, "tester")
        self.assertTrue(local.allow_writes)
        self.assertTrue(local.insecure_tls)
        self.assertFalse(local.kc_check)
        plain = config.targets["plain"]
        self.assertFalse(plain.allow_writes)
        self.assertFalse(plain.insecure_tls)
        self.assertTrue(plain.kc_check)

        admin = config.accounts["admin"]
        self.assertEqual(admin.grant, "password")
        self.assertEqual(admin.kc_url, "https://kc.example.org:8543")
        self.assertEqual(admin.kc_realm, "StackV")
        self.assertEqual(admin.kc_client_id, "Portal")
        self.assertEqual((admin.username, admin.password), ("admin", "s3cret # not a comment"))
        self.assertIsNone(admin.kc_client_secret)

        dev = config.accounts["dev"]
        self.assertEqual(dev.grant, "device")
        self.assertEqual(dev.kc_scope, "offline_access")
        self.assertTrue(dev.kc_insecure_tls)
        self.assertEqual((dev.username, dev.password), (None, None))
        self.assertIn("sensectl login -a dev", out)

        svc = config.accounts["svc"]
        self.assertEqual((svc.grant, svc.kc_client_secret), ("client_credentials", "svc-secret"))

    def test_existing_names_are_skipped_unless_overwrite(self) -> None:
        save_config(
            self.config_file,
            Config(
                default_target="local",
                targets={"local": TargetConfig(orch_url="https://keep.example.org")},
                accounts={"admin": AccountConfig(grant="device", kc_url="https://keep-kc.example.org")},
            ),
        )
        code, out, err = self._migrate(str(self.legacy))
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Imported 3, skipped 2, failed 0.", out)
        self.assertIn("skipped target 'local'", out)
        config = load_config(self.config_file)
        self.assertEqual(config.targets["local"].orch_url, "https://keep.example.org")
        self.assertEqual(config.accounts["admin"].grant, "device")
        self.assertEqual(config.default_target, "local")

        code, out, err = self._migrate(str(self.legacy), "--overwrite")
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Imported 5, skipped 0, failed 0.", out)
        config = load_config(self.config_file)
        self.assertEqual(config.targets["local"].orch_url, "https://localhost:8443")
        self.assertEqual(config.accounts["admin"].grant, "password")

    def test_invalid_files_fail_individually_and_the_rest_import(self) -> None:
        self._write("targets/typo.env", "ORCH_URL=https://typo.example.org\nALLOW_WRITE=true\n")
        self._write("targets/nourl.env", "DEFAULT_ACCOUNT=x\n")
        self._write("accounts/noclient.env", "GRANT=device\nKC_URL=https://kc.example.org\n")
        self._write("accounts/nopass.env", "GRANT=password\nKC_URL=https://kc.example.org\nKC_CLIENT_ID=Portal\n")
        self._write("accounts/badgrant.env", "GRANT=pkce\nKC_URL=https://kc.example.org\nKC_CLIENT_ID=Portal\n")
        self._write("accounts/noeq.env", "GRANT=device\nPASSWORD hunter2\n")
        code, out, err = self._migrate(str(self.legacy))
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("Imported 5, skipped 0, failed 6.", out)
        self.assertIn("unknown key 'ALLOW_WRITE'", err)
        self.assertIn("ORCH_URL is not set", err)
        self.assertIn("KC_CLIENT_ID is not set", err)
        self.assertIn("GRANT=password needs USERNAME and PASSWORD", err)
        self.assertIn("GRANT must be", err)
        self.assertIn("line 2 is not KEY=VALUE", err)
        self.assertNotIn("hunter2", out + err)
        config = load_config(self.config_file)
        self.assertEqual(sorted(config.targets), ["local", "plain"])

    def test_nothing_to_import_does_not_write_config(self) -> None:
        for path in list((self.legacy / "targets").iterdir()) + list((self.legacy / "accounts").iterdir()):
            if path.name.endswith(".env"):
                path.unlink()
        code, _, err = self._migrate(str(self.legacy))
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no targets/*.env or accounts/*.env files", err)
        self.assertFalse(self.config_file.exists())

        code, _, err = self._migrate(str(self.root / "missing"))
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("no legacy directory", err)

    def test_discovery_uses_explicit_path_then_env_then_git_checkout(self) -> None:
        checkout = self.legacy.parent
        self.assertEqual(find_legacy_home(str(checkout), env={}), self.legacy)
        self.assertEqual(find_legacy_home(str(self.legacy), env={}), self.legacy)
        self.assertEqual(find_legacy_home(None, env={"SENSE_API_HOME": str(self.legacy)}), self.legacy)

        code, out, err = self._migrate(env={"SENSE_API_HOME": str(self.legacy)})
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn(f"Legacy directory: {self.legacy}", out)

        main_checkout = self.root / "main"
        (main_checkout / ".git").mkdir(parents=True)
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=f"{main_checkout / '.git'}\n")
        with mock.patch("sensectl.commands.config_cmd.subprocess.run", return_value=completed) as run:
            found = find_legacy_home(None, env={}, cwd=self.root / "worktree")
        self.assertEqual(found, (main_checkout / ".sense-api").resolve())
        self.assertEqual(run.call_args[0][0], ["git", "rev-parse", "--git-common-dir"])

        with mock.patch("sensectl.commands.config_cmd.subprocess.run", side_effect=FileNotFoundError):
            found = find_legacy_home(None, env={}, cwd=self.root)
        self.assertEqual(found, self.root / ".sense-api")


# Laid out like a deployed /etc/sense-o-auth.yaml: alternates and spare credentials are commented out, SECRET is the
# py-client's `None`, and the token URL has no /auth prefix.
PY_CLIENT_FILE = """CLIENT_ID: Portal
SECRET: None

# CLIENT_ID: StackV
# SECRET: commented-secret

# production
AUTH_ENDPOINT: https://sense-o.example.org:8543/realms/StackV/protocol/openid-connect/token
API_ENDPOINT: https://sense-o.example.org:8443/StackV-web/restapi

# development
# AUTH_ENDPOINT: https://dev.example.org:8543/realms/StackV/protocol/openid-connect/token
# API_ENDPOINT: https://dev.example.org:8443/StackV-web/restapi

# USERNAME: spare-user
# PASSWORD: spare-pass

USERNAME: tester
PASSWORD: py-pass-1

verify: False
# verify: True
"""


class ConfigMigratePyClientTests(_TempDirTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.auth_file = self.root / "sense-o-auth.yaml"
        self.auth_file.write_text(PY_CLIENT_FILE, encoding="utf-8")

    def _migrate(self, *extra: str, env: Optional[dict[str, str]] = None) -> tuple[int, str, str]:
        return _run_cli(self.base_args + ["config", "migrate", *extra], env=env)

    def test_imports_a_deployed_file_as_a_linked_target_and_password_account(self) -> None:
        before = (self.auth_file.read_bytes(), self.auth_file.stat().st_mtime_ns)
        code, out, err = self._migrate("--py-client", str(self.auth_file))
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual((self.auth_file.read_bytes(), self.auth_file.stat().st_mtime_ns), before)
        self.assertIn("Imported 2, skipped 0, failed 0.", out)
        self.assertIn("sensectl target use sense-o.example.org", out)
        self.assertNotIn("py-pass-1", out + err)
        self.assertEqual(stat.S_IMODE(self.config_file.stat().st_mode), 0o600)

        config = load_config(self.config_file)
        target = config.targets["sense-o.example.org"]
        self.assertEqual(target.orch_url, "https://sense-o.example.org:8443")
        self.assertEqual(target.default_account, "sense-o.example.org")
        self.assertTrue(target.insecure_tls)
        self.assertFalse(target.allow_writes)
        account = config.accounts["sense-o.example.org"]
        self.assertEqual(account.grant, "password")
        self.assertEqual(account.kc_url, "https://sense-o.example.org:8543")
        self.assertEqual(account.kc_realm, "StackV")
        self.assertEqual(account.kc_client_id, "Portal")
        self.assertEqual((account.username, account.password), ("tester", "py-pass-1"))
        self.assertIsNone(account.kc_client_secret)
        self.assertTrue(account.kc_insecure_tls)

    def test_reads_yaml_scalars_as_the_py_client_does_and_ignores_other_keys(self) -> None:
        self.auth_file.write_text(
            "---\n"
            "AUTH_ENDPOINT: https://kc.example.org/auth/realms/Dev%20Realm/protocol/openid-connect/token\n"
            "API_ENDPOINT: 'https://orch.example.org/StackV-web/restapi/'\n"
            "CLIENT_ID: StackV  # the public client\n"
            "SECRET: \"api key\"\n"
            "USERNAME: 'o''brien'\n"
            "PASSWORD: pa#ss word # trailing comment\n"
            "ACCESS_TOKEN: ignored-token\n"
            "SITERM_VERIFY: false\n"
            "headers:\n"
            "  Accept: application/json\n",
            encoding="utf-8",
        )
        code, _, err = self._migrate("--py-client", str(self.auth_file), "--name", "dev")
        self.assertEqual(code, EXIT_OK, err)
        config = load_config(self.config_file)
        self.assertEqual(config.targets["dev"].orch_url, "https://orch.example.org")
        self.assertFalse(config.targets["dev"].insecure_tls)
        account = config.accounts["dev"]
        self.assertEqual((account.kc_url, account.kc_realm), ("https://kc.example.org/auth", "Dev Realm"))
        self.assertEqual((account.kc_client_id, account.kc_client_secret), ("StackV", "api key"))
        self.assertEqual((account.username, account.password), ("o'brien", "pa#ss word"))
        self.assertFalse(account.kc_insecure_tls)

    def test_tls_checks_stay_on_unless_verify_is_a_false_plain_scalar(self) -> None:
        for verify_line in ("", "verify: 'False'\n", "verify: /etc/ssl/ca.pem\n", "verify: true\n"):
            with self.subTest(verify_line=verify_line):
                self.auth_file.write_text(PY_CLIENT_FILE.replace("verify: False\n", verify_line), encoding="utf-8")
                code, _, err = self._migrate("--py-client", str(self.auth_file), "--overwrite")
                self.assertEqual(code, EXIT_OK, err)
                config = load_config(self.config_file)
                self.assertFalse(config.targets["sense-o.example.org"].insecure_tls)
                self.assertFalse(config.accounts["sense-o.example.org"].kc_insecure_tls)

    def test_invalid_files_fail_without_writing_config_or_echoing_lines(self) -> None:
        cases = (
            (PY_CLIENT_FILE.replace("USERNAME: tester\n", ""), "USERNAME and PASSWORD must both be set"),
            (PY_CLIENT_FILE.replace("PASSWORD: py-pass-1", "PASSWORD: None"), "USERNAME and PASSWORD must both be set"),
            (PY_CLIENT_FILE.replace("/protocol/openid-connect/token", ""), "AUTH_ENDPOINT is not a Keycloak token URL"),
            (PY_CLIENT_FILE.replace("API_ENDPOINT", "# API_ENDPOINT", 1), "API_ENDPOINT is not set"),
            (PY_CLIENT_FILE.replace("PASSWORD: py-pass-1", "PASSWORD py-pass-1"), "line 19 is not KEY: value"),
            (PY_CLIENT_FILE.replace("PASSWORD: py-pass-1", "PASSWORD: |\n  py-pass-1"), "PASSWORD must be a one-line"),
            (PY_CLIENT_FILE.replace("PASSWORD: py-pass-1", 'PASSWORD: "py-pass-1\\n"'), "line 19 uses a backslash"),
            ("  PASSWORD: py-pass-1\n", "line 1 is indented under no key"),
        )
        for text, message in cases:
            with self.subTest(message=message):
                self.auth_file.write_text(text, encoding="utf-8")
                code, out, err = self._migrate("--py-client", str(self.auth_file))
                self.assertEqual(code, EXIT_USAGE)
                self.assertIn(message, err)
                self.assertNotIn("py-pass-1", out + err)
                self.assertFalse(self.config_file.exists())

    def test_existing_names_skip_both_entries_unless_overwrite(self) -> None:
        save_config(
            self.config_file,
            Config(accounts={"prod": AccountConfig(grant="device", kc_url="https://keep-kc.example.org")}),
        )
        code, out, err = self._migrate("--py-client", str(self.auth_file), "--name", "prod")
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn("Imported 0, skipped 2, failed 0.", out)
        self.assertIn("account 'prod' already exists", out)
        config = load_config(self.config_file)
        self.assertEqual(list(config.targets), [])
        self.assertEqual(config.accounts["prod"].grant, "device")

        code, out, err = self._migrate("--py-client", str(self.auth_file), "--name", "prod", "--overwrite")
        self.assertEqual(code, EXIT_OK, err)
        config = load_config(self.config_file)
        self.assertEqual(config.targets["prod"].default_account, "prod")
        self.assertEqual(config.accounts["prod"].grant, "password")

    def test_discovery_uses_explicit_path_then_override_then_etc_then_home(self) -> None:
        home = self.root / "home"
        home.mkdir()
        system_file = self.root / "etc" / "sense-o-auth.yaml"
        home_file = home / ".sense-o-auth.yaml"
        home_file.write_text(PY_CLIENT_FILE, encoding="utf-8")

        def find(explicit: Optional[str] = None, env: Optional[dict[str, str]] = None) -> Path:
            return find_py_client_file(explicit, env=env or {}, home=home, system_file=system_file)

        self.assertEqual(find(), home_file)
        system_file.parent.mkdir()
        system_file.write_text(PY_CLIENT_FILE, encoding="utf-8")
        self.assertEqual(find(), system_file)
        self.assertEqual(find(env={"SENSE_AUTH_OVERRIDE": str(self.auth_file)}), self.auth_file)
        self.assertEqual(find(str(home_file), env={"SENSE_AUTH_OVERRIDE": str(self.auth_file)}), home_file)
        with self.assertRaisesRegex(Exception, "SENSE_AUTH_OVERRIDE is set"):
            find(env={"SENSE_AUTH_OVERRIDE": str(self.root / "missing.yaml")})
        system_file.unlink()
        home_file.unlink()
        with self.assertRaisesRegex(Exception, "no py-client auth file"):
            find()

        code, out, err = self._migrate("--py-client", env={"SENSE_AUTH_OVERRIDE": str(self.auth_file)})
        self.assertEqual(code, EXIT_OK, err)
        self.assertIn(f"Py-client file: {self.auth_file}", out)

    def test_py_client_options_do_not_mix_with_the_legacy_import(self) -> None:
        code, _, err = self._migrate(str(self.root), "--py-client", str(self.auth_file))
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("not both", err)
        code, _, err = self._migrate(str(self.root), "--name", "x")
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--name applies only with --py-client", err)
        self.assertFalse(self.config_file.exists())


if __name__ == "__main__":
    unittest.main()
