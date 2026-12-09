"""XDG path resolution, schema-v1 JSON config store, and input validation."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

from sensectl import EXIT_USAGE, SensectlError

SCHEMA_VERSION = 1
DEFAULT_KC_REALM = "StackV"
DEFAULT_KC_CLIENT_ID = "sense-ctl"
VALID_GRANTS = ("pkce", "device", "password", "client_credentials")

_NAME_RE = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*\Z")
_CONFIG_KEYS = frozenset({"version", "default_target", "default_account", "targets", "accounts"})
_TARGET_KEYS = frozenset(
    {"orch_url", "default_account", "allow_writes", "insecure_tls", "kc_check", "deployment_name"}
)
_ACCOUNT_KEYS = frozenset(
    {
        "grant",
        "kc_url",
        "kc_realm",
        "kc_client_id",
        "kc_client_secret",
        "kc_client_secret_env",
        "username",
        "password",
        "password_env",
        "kc_scope",
        "kc_insecure_tls",
        "redirect_port",
    }
)


@dataclass(frozen=True)
class AppPaths:
    """Resolved filesystem paths for sensectl configuration and caches."""

    config_dir: Path
    config_file: Path
    cache_dir: Path


@dataclass
class TargetConfig:
    """Stored configuration for one orchestrator target."""

    orch_url: str
    default_account: Optional[str] = None
    allow_writes: bool = False
    insecure_tls: bool = False
    kc_check: bool = True
    deployment_name: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "orch_url": self.orch_url,
            "allow_writes": self.allow_writes,
            "insecure_tls": self.insecure_tls,
            "kc_check": self.kc_check,
        }
        if self.default_account is not None:
            data["default_account"] = self.default_account
        if self.deployment_name is not None:
            data["deployment_name"] = self.deployment_name
        return data

    @classmethod
    def from_dict(cls, name: str, raw: Any) -> TargetConfig:
        if not isinstance(raw, dict):
            raise SensectlError(f"target '{name}' configuration must be a JSON object", EXIT_USAGE)
        _reject_unknown_keys(raw, _TARGET_KEYS, f"target '{name}'")
        orch_url = _require_non_empty_str(raw, "orch_url", f"target '{name}'")
        default_account = _optional_str(raw, "default_account", f"target '{name}'")
        if default_account is not None:
            validate_name("account", default_account)
        return cls(
            orch_url=normalize_orch_url(orch_url),
            default_account=default_account,
            allow_writes=_optional_bool(raw, "allow_writes", False, f"target '{name}'"),
            insecure_tls=_optional_bool(raw, "insecure_tls", False, f"target '{name}'"),
            kc_check=_optional_bool(raw, "kc_check", True, f"target '{name}'"),
            deployment_name=_optional_str(raw, "deployment_name", f"target '{name}'"),
        )


@dataclass
class AccountConfig:
    """Stored configuration for one Keycloak account."""

    grant: str
    kc_url: str
    kc_realm: str = DEFAULT_KC_REALM
    kc_client_id: str = DEFAULT_KC_CLIENT_ID
    kc_client_secret: Optional[str] = None
    kc_client_secret_env: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    password_env: Optional[str] = None
    kc_scope: Optional[str] = None
    kc_insecure_tls: bool = False
    redirect_port: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "grant": self.grant,
            "kc_url": self.kc_url,
            "kc_realm": self.kc_realm,
            "kc_client_id": self.kc_client_id,
            "kc_insecure_tls": self.kc_insecure_tls,
        }
        optional_fields = (
            ("kc_client_secret", self.kc_client_secret),
            ("kc_client_secret_env", self.kc_client_secret_env),
            ("username", self.username),
            ("password", self.password),
            ("password_env", self.password_env),
            ("kc_scope", self.kc_scope),
            ("redirect_port", self.redirect_port),
        )
        for key, value in optional_fields:
            if value is not None:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, name: str, raw: Any) -> AccountConfig:
        if not isinstance(raw, dict):
            raise SensectlError(f"account '{name}' configuration must be a JSON object", EXIT_USAGE)
        _reject_unknown_keys(raw, _ACCOUNT_KEYS, f"account '{name}'")
        grant = _require_non_empty_str(raw, "grant", f"account '{name}'")
        if grant not in VALID_GRANTS:
            allowed = ", ".join(VALID_GRANTS)
            raise SensectlError(f"account '{name}': grant must be one of {allowed}, got '{grant}'", EXIT_USAGE)
        kc_url = _require_non_empty_str(raw, "kc_url", f"account '{name}'")
        kc_realm = _optional_str(raw, "kc_realm", f"account '{name}'") or DEFAULT_KC_REALM
        kc_client_id = _optional_str(raw, "kc_client_id", f"account '{name}'") or DEFAULT_KC_CLIENT_ID
        redirect_port = _optional_port(raw, "redirect_port", f"account '{name}'")
        return cls(
            grant=grant,
            kc_url=kc_url.strip().rstrip("/"),
            kc_realm=kc_realm,
            kc_client_id=kc_client_id,
            kc_client_secret=_optional_str(raw, "kc_client_secret", f"account '{name}'"),
            kc_client_secret_env=_optional_str(raw, "kc_client_secret_env", f"account '{name}'"),
            username=_optional_str(raw, "username", f"account '{name}'"),
            password=_optional_str(raw, "password", f"account '{name}'"),
            password_env=_optional_str(raw, "password_env", f"account '{name}'"),
            kc_scope=_optional_str(raw, "kc_scope", f"account '{name}'"),
            kc_insecure_tls=_optional_bool(raw, "kc_insecure_tls", False, f"account '{name}'"),
            redirect_port=redirect_port,
        )


@dataclass
class Config:
    """Top-level schema-v1 sensectl configuration."""

    version: int = SCHEMA_VERSION
    default_target: Optional[str] = None
    default_account: Optional[str] = None
    targets: dict[str, TargetConfig] = field(default_factory=dict)
    accounts: dict[str, AccountConfig] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "default_target": self.default_target,
            "default_account": self.default_account,
            "targets": {name: target.to_dict() for name, target in sorted(self.targets.items())},
            "accounts": {name: account.to_dict() for name, account in sorted(self.accounts.items())},
        }

    @classmethod
    def from_dict(cls, raw: Any) -> Config:
        if not isinstance(raw, dict):
            raise SensectlError("configuration file must contain a JSON object", EXIT_USAGE)
        _reject_unknown_keys(raw, _CONFIG_KEYS, "configuration")

        version = raw.get("version")
        if isinstance(version, bool) or not isinstance(version, int):
            raise SensectlError("configuration 'version' must be integer 1", EXIT_USAGE)
        if version != SCHEMA_VERSION:
            raise SensectlError(
                f"unsupported configuration schema version {version} (expected {SCHEMA_VERSION})",
                EXIT_USAGE,
            )

        default_target = _optional_str(raw, "default_target", "configuration")
        if default_target is not None:
            validate_name("target", default_target)

        default_account = _optional_str(raw, "default_account", "configuration")
        if default_account is not None:
            validate_name("account", default_account)

        raw_targets = raw.get("targets", {})
        if not isinstance(raw_targets, dict):
            raise SensectlError("configuration 'targets' must be a JSON object", EXIT_USAGE)
        targets: dict[str, TargetConfig] = {}
        for name, target_data in raw_targets.items():
            validate_name("target", name)
            targets[name] = TargetConfig.from_dict(name, target_data)

        raw_accounts = raw.get("accounts", {})
        if not isinstance(raw_accounts, dict):
            raise SensectlError("configuration 'accounts' must be a JSON object", EXIT_USAGE)
        accounts: dict[str, AccountConfig] = {}
        for name, account_data in raw_accounts.items():
            validate_name("account", name)
            accounts[name] = AccountConfig.from_dict(name, account_data)

        return cls(
            version=version,
            default_target=default_target,
            default_account=default_account,
            targets=targets,
            accounts=accounts,
        )


def validate_name(kind: str, name: str) -> str:
    """Validate a target or account name against the allowed identifier set."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise SensectlError(
            f"invalid {kind} name '{name}' (letters, digits, '.', '_', '-'; no leading '.')",
            EXIT_USAGE,
        )
    return name


def _normalize_http_url(url: str, label: str) -> str:
    raw = url.strip()
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise SensectlError(f"invalid {label} '{url}' (expected http:// or https:// URL)", EXIT_USAGE)
    if parsed.query or parsed.fragment:
        raise SensectlError(f"{label} must not include a query or fragment: '{url}'", EXIT_USAGE)
    return raw.rstrip("/")


def normalize_kc_url(url: str) -> str:
    """Validate a Keycloak base URL and strip trailing slashes."""
    return _normalize_http_url(url, "Keycloak URL")


def normalize_orch_url(url: str) -> str:
    """Normalize an orchestrator base URL by stripping trailing slashes and /StackV-web."""
    normalized = _normalize_http_url(url, "orchestrator URL")
    if normalized.endswith("/StackV-web"):
        normalized = normalized[: -len("/StackV-web")].rstrip("/")
    return normalized


def resolve_paths(
    config_dir: Optional[str] = None,
    cache_dir: Optional[str] = None,
) -> AppPaths:
    """Resolve config file and cache directory paths from flags, env vars, and XDG defaults."""
    environ = os.environ

    if config_dir:
        resolved_config_dir = Path(config_dir).expanduser()
    elif environ.get("SENSECTL_CONFIG_DIR"):
        resolved_config_dir = Path(environ["SENSECTL_CONFIG_DIR"]).expanduser()
    else:
        xdg_config = environ.get("XDG_CONFIG_HOME")
        base_config = Path(xdg_config).expanduser() if xdg_config else Path.home() / ".config"
        resolved_config_dir = base_config / "sensectl"

    if cache_dir:
        resolved_cache_dir = Path(cache_dir).expanduser()
    elif environ.get("SENSECTL_CACHE_DIR"):
        resolved_cache_dir = Path(environ["SENSECTL_CACHE_DIR"]).expanduser()
    else:
        xdg_cache = environ.get("XDG_CACHE_HOME")
        base_cache = Path(xdg_cache).expanduser() if xdg_cache else Path.home() / ".cache"
        resolved_cache_dir = base_cache / "sensectl"

    return AppPaths(
        config_dir=resolved_config_dir,
        config_file=resolved_config_dir / "config.json",
        cache_dir=resolved_cache_dir,
    )


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    """Write text to path via a temp file in the same directory with the requested mode."""
    parent = path.parent
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(parent, 0o700)
        except OSError:
            pass

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, mode)
        except (AttributeError, OSError):
            os.chmod(tmp_path, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp_path), str(path))
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any, mode: int = 0o600) -> None:
    """Serialize payload as formatted JSON and atomically replace path with mode 0600."""
    serialized = json.dumps(payload, indent=2) + "\n"
    atomic_write_text(path, serialized, mode=mode)


def load_config(config_file: Path) -> Config:
    """Load and validate config.json, returning an empty schema-v1 Config if absent."""
    if not config_file.exists():
        return Config()
    try:
        raw_text = config_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise SensectlError(f"could not read configuration file '{config_file}': {exc}", EXIT_USAGE) from exc
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise SensectlError(f"invalid JSON in '{config_file}': {exc}", EXIT_USAGE) from exc
    return Config.from_dict(parsed)


def save_config(config_file: Path, config: Config) -> None:
    """Atomically write config.json with mode 0600."""
    try:
        atomic_write_json(config_file, config.to_dict(), mode=0o600)
    except OSError as exc:
        raise SensectlError(f"could not write configuration file '{config_file}': {exc}", EXIT_USAGE) from exc


def resolve_target_name(
    config: Config,
    flag_value: Optional[str] = None,
) -> Optional[str]:
    """Resolve the active target name from flag, SENSECTL_TARGET, or config default."""
    if flag_value:
        return flag_value
    env_target = os.environ.get("SENSECTL_TARGET")
    if env_target:
        return env_target
    return config.default_target


def resolve_account_name(
    config: Config,
    flag_value: Optional[str] = None,
    target_name: Optional[str] = None,
) -> Optional[str]:
    """Resolve the active account name from flag, env, target default, or config default."""
    if flag_value:
        return flag_value
    env_account = os.environ.get("SENSECTL_ACCOUNT")
    if env_account:
        return env_account
    if target_name and target_name in config.targets:
        target_default = config.targets[target_name].default_account
        if target_default:
            return target_default
    return config.default_account


def _reject_unknown_keys(raw: Mapping[str, Any], allowed: frozenset[str], context: str) -> None:
    unknown = sorted(set(raw.keys()) - allowed)
    if unknown:
        keys = ", ".join(unknown)
        raise SensectlError(f"{context}: unknown key(s): {keys}", EXIT_USAGE)


def _require_non_empty_str(raw: Mapping[str, Any], key: str, context: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SensectlError(f"{context}: '{key}' must be a non-empty string", EXIT_USAGE)
    return value


def _optional_str(raw: Mapping[str, Any], key: str, context: str) -> Optional[str]:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SensectlError(f"{context}: '{key}' must be a string", EXIT_USAGE)
    return value if value != "" else None


def _optional_bool(raw: Mapping[str, Any], key: str, default: bool, context: str) -> bool:
    if key not in raw or raw[key] is None:
        return default
    value = raw[key]
    if not isinstance(value, bool):
        raise SensectlError(f"{context}: '{key}' must be a boolean", EXIT_USAGE)
    return value


def _optional_port(raw: Mapping[str, Any], key: str, context: str) -> Optional[int]:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 65535):
        raise SensectlError(f"{context}: '{key}' must be an integer between 1 and 65535", EXIT_USAGE)
    return value
