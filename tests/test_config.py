"""Unit tests for XDG paths, schema-v1 config store, atomic 0600 writes, and `config path`."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

from sensectl import EXIT_OK, EXIT_USAGE, SensectlError
from sensectl.cli import main
from sensectl.config import (
    AccountConfig,
    Config,
    TargetConfig,
    load_config,
    normalize_orch_url,
    resolve_account_name,
    resolve_paths,
    resolve_target_name,
    save_config,
    validate_name,
)
from sensectl.http_client import url_origin


def _environ(values: dict[str, str]) -> "mock._patch_dict":
    """Replaces the whole process environment with the given variables for the duration of a with block."""
    return mock.patch.dict(os.environ, values, clear=True)


class PathResolutionTests(unittest.TestCase):
    def test_defaults_use_home_xdg_locations(self) -> None:
        with _environ({"HOME": "/tmp/fakehome"}):
            paths = resolve_paths()
        self.assertEqual(paths.config_dir, Path("/tmp/fakehome/.config/sensectl"))
        self.assertEqual(paths.config_file, Path("/tmp/fakehome/.config/sensectl/config.json"))
        self.assertEqual(paths.cache_dir, Path("/tmp/fakehome/.cache/sensectl"))

    def test_xdg_env_vars_override_defaults(self) -> None:
        env = {
            "HOME": "/tmp/fakehome",
            "XDG_CONFIG_HOME": "/tmp/xdg-cfg",
            "XDG_CACHE_HOME": "/tmp/xdg-cache",
        }
        with _environ(env):
            paths = resolve_paths()
        self.assertEqual(paths.config_file, Path("/tmp/xdg-cfg/sensectl/config.json"))
        self.assertEqual(paths.cache_dir, Path("/tmp/xdg-cache/sensectl"))

    def test_sensectl_env_vars_override_xdg(self) -> None:
        env = {
            "HOME": "/tmp/fakehome",
            "XDG_CONFIG_HOME": "/tmp/xdg-cfg",
            "XDG_CACHE_HOME": "/tmp/xdg-cache",
            "SENSECTL_CONFIG_DIR": "/tmp/custom-cfg",
            "SENSECTL_CACHE_DIR": "/tmp/custom-cache",
        }
        with _environ(env):
            paths = resolve_paths()
        self.assertEqual(paths.config_dir, Path("/tmp/custom-cfg"))
        self.assertEqual(paths.config_file, Path("/tmp/custom-cfg/config.json"))
        self.assertEqual(paths.cache_dir, Path("/tmp/custom-cache"))

    def test_cli_flags_override_env_vars(self) -> None:
        env = {
            "SENSECTL_CONFIG_DIR": "/tmp/env-cfg",
            "SENSECTL_CACHE_DIR": "/tmp/env-cache",
        }
        with _environ(env):
            paths = resolve_paths(config_dir="/tmp/flag-cfg", cache_dir="/tmp/flag-cache")
        self.assertEqual(paths.config_file, Path("/tmp/flag-cfg/config.json"))
        self.assertEqual(paths.cache_dir, Path("/tmp/flag-cache"))

    def test_empty_env_vars_fall_back_to_defaults(self) -> None:
        env = {
            "HOME": "/tmp/fakehome",
            "XDG_CONFIG_HOME": "",
            "XDG_CACHE_HOME": "",
            "SENSECTL_CONFIG_DIR": "",
            "SENSECTL_CACHE_DIR": "",
        }
        with _environ(env):
            paths = resolve_paths()
        self.assertEqual(paths.config_file, Path("/tmp/fakehome/.config/sensectl/config.json"))
        self.assertEqual(paths.cache_dir, Path("/tmp/fakehome/.cache/sensectl"))


class ValidationTests(unittest.TestCase):
    def test_valid_names_accepted(self) -> None:
        for name in ("prod", "local-1", "a_b.c", "_dev", "-stage", "A0.9_-z"):
            self.assertEqual(validate_name("target", name), name)

    def test_invalid_names_rejected_with_exit_usage(self) -> None:
        invalid = ("", ".", "..", ".hidden", "../ro", "a/b", "has space", "bad:char", "line\n")
        for bad in invalid:
            with self.subTest(name=bad):
                with self.assertRaises(SensectlError) as ctx:
                    validate_name("target", bad)
                self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)

    def test_normalize_orch_url(self) -> None:
        self.assertEqual(normalize_orch_url("https://orch.example.org:8443/"), "https://orch.example.org:8443")
        self.assertEqual(
            normalize_orch_url("https://orch.example.org:8443/StackV-web"),
            "https://orch.example.org:8443",
        )
        self.assertEqual(
            normalize_orch_url("https://orch.example.org:8443/StackV-web/"),
            "https://orch.example.org:8443",
        )
        self.assertEqual(
            normalize_orch_url("http://localhost:8080/StackV-web///"),
            "http://localhost:8080",
        )

    def test_normalize_orch_url_rejects_invalid_urls(self) -> None:
        for bad in ("", "orch.example.org", "ftp://orch.example.org", "https://", "https://orch.example.org?a=1"):
            with self.subTest(url=bad):
                with self.assertRaises(SensectlError) as ctx:
                    normalize_orch_url(bad)
                self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)

    def test_url_origin_normalization(self) -> None:
        self.assertEqual(url_origin("https://KC.Example.org:443/realms/StackV"), "https://kc.example.org")
        self.assertEqual(url_origin("http://KC.Example.org:80/auth"), "http://kc.example.org")
        self.assertEqual(url_origin("kc.example.org:8543/auth"), "https://kc.example.org:8543")
        self.assertEqual(url_origin("kc.example.org"), "https://kc.example.org")
        self.assertEqual(url_origin("https://[::1]:8443/StackV-web"), "https://[::1]:8443")
        self.assertEqual(url_origin("https://[::1]:443/StackV-web"), "https://[::1]")


class ConfigStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.tmp.name) / "cfg"
        self.config_file = self.config_dir / "config.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_load_missing_config_returns_empty_v1(self) -> None:
        cfg = load_config(self.config_file)
        self.assertEqual(cfg.version, 1)
        self.assertIsNone(cfg.default_target)
        self.assertIsNone(cfg.default_account)
        self.assertEqual(cfg.targets, {})
        self.assertEqual(cfg.accounts, {})

    def test_save_and_load_round_trip_with_0600_mode(self) -> None:
        cfg = Config(
            default_target="prod",
            default_account="alice",
            targets={
                "prod": TargetConfig(
                    orch_url="https://orch.example.org:8443",
                    default_account="alice",
                    allow_writes=False,
                    insecure_tls=False,
                    kc_check=True,
                    deployment_name="ESnet-Prod",
                )
            },
            accounts={
                "alice": AccountConfig(
                    grant="pkce",
                    kc_url="https://kc.example.org:8543",
                    kc_realm="StackV",
                    kc_client_id="Portal",
                    kc_scope="offline_access",
                    kc_insecure_tls=False,
                    redirect_port=8989,
                ),
                "bot": AccountConfig(
                    grant="client_credentials",
                    kc_url="https://kc.example.org:8543",
                    kc_client_id="sense-bot",
                    kc_client_secret_env="SENSE_BOT_SECRET",
                ),
            },
        )
        save_config(self.config_file, cfg)

        file_mode = stat.S_IMODE(self.config_file.stat().st_mode)
        self.assertEqual(file_mode, 0o600)
        leftovers = [p.name for p in self.config_dir.iterdir() if p.name != "config.json"]
        self.assertEqual(leftovers, [])

        loaded = load_config(self.config_file)
        self.assertEqual(loaded, cfg)

    def test_atomic_write_preserves_existing_file_on_replace_failure(self) -> None:
        initial = Config(default_target="prod", targets={"prod": TargetConfig(orch_url="https://orch.example.org")})
        save_config(self.config_file, initial)

        updated = Config(default_target="dev", targets={"dev": TargetConfig(orch_url="https://dev.example.org")})
        with mock.patch("sensectl.config.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(SensectlError) as ctx:
                save_config(self.config_file, updated)
        self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)

        # Original file stays intact and temp file was cleaned up.
        self.assertEqual(load_config(self.config_file), initial)
        leftovers = [p.name for p in self.config_dir.iterdir() if p.name != "config.json"]
        self.assertEqual(leftovers, [])

    def test_invalid_schema_rejected(self) -> None:
        cases = [
            "not json",
            "[]",
            json.dumps({"version": 2}),
            json.dumps({"version": True}),
            json.dumps({"version": 1, "unknown_key": 123}),
            json.dumps({"version": 1, "targets": {".bad": {"orch_url": "https://a.example.org"}}}),
            json.dumps({"version": 1, "targets": {"ok": {"orch_url": "https://a.example.org", "allow_writes": "yes"}}}),
            json.dumps({"version": 1, "accounts": {"bot": {"grant": "unknown", "kc_url": "https://kc.example.org"}}}),
        ]
        self.config_dir.mkdir(parents=True, exist_ok=True)
        for content in cases:
            with self.subTest(content=content):
                self.config_file.write_text(content, encoding="utf-8")
                with self.assertRaises(SensectlError) as ctx:
                    load_config(self.config_file)
                self.assertEqual(ctx.exception.exit_code, EXIT_USAGE)

    def test_resolution_precedence(self) -> None:
        cfg = Config(
            default_target="cfg-target",
            default_account="cfg-acct",
            targets={
                "cfg-target": TargetConfig(orch_url="https://a.example.org", default_account="target-acct"),
                "other": TargetConfig(orch_url="https://b.example.org"),
            },
        )
        with _environ({"SENSECTL_TARGET": "env-t", "SENSECTL_ACCOUNT": "env-a"}):
            self.assertEqual(resolve_target_name(cfg, flag_value="flag-t"), "flag-t")
            self.assertEqual(resolve_target_name(cfg), "env-t")
            self.assertEqual(resolve_account_name(cfg, flag_value="flag-a", target_name="cfg-target"), "flag-a")
            self.assertEqual(resolve_account_name(cfg, target_name="cfg-target"), "env-a")
        with _environ({}):
            self.assertEqual(resolve_target_name(cfg), "cfg-target")
            self.assertEqual(resolve_account_name(cfg, target_name="cfg-target"), "target-acct")
            self.assertEqual(resolve_account_name(cfg, target_name="other"), "cfg-acct")


class ConfigPathCommandTests(unittest.TestCase):
    def test_config_path_prints_resolved_paths(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["--config-dir", "/tmp/sc-cfg", "--cache-dir", "/tmp/sc-cache", "config", "path"])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn("config: /tmp/sc-cfg/config.json", stdout.getvalue())
        self.assertIn("cache: /tmp/sc-cache", stdout.getvalue())

    def test_config_path_accepts_global_flags_after_subcommand_and_json(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["config", "path", "--json", "--config-dir", "/tmp/sc-cfg2", "--cache-dir", "/tmp/sc-cache2"])
        self.assertEqual(code, EXIT_OK)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["config_file"], "/tmp/sc-cfg2/config.json")
        self.assertEqual(payload["cache_dir"], "/tmp/sc-cache2")


if __name__ == "__main__":
    unittest.main()
