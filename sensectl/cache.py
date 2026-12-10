"""Atomic 0600 token cache, Keycloak verification markers, and orchestrator version markers."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Iterator, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no fcntl; locking is best effort there
    fcntl = None  # type: ignore[assignment]

from sensectl import EXIT_AUTH, SensectlError
from sensectl.config import AccountConfig, TargetConfig, atomic_write_json, validate_name

REFRESH_LEEWAY_SECONDS = 30.0
KC_CHECK_TTL_SECONDS = 3600.0
_MAX_FUTURE_SKEW_SECONDS = 60.0


@dataclass(frozen=True)
class TokenCacheEntry:
    """Cached OAuth/OIDC tokens for one account, bound to its config fingerprint."""

    access_token: str
    expires_at: float
    fingerprint: str
    refresh_token: Optional[str] = None
    refresh_expires_at: Optional[float] = None
    logout_client: Optional[AccountConfig] = None

    def is_access_valid(self, now: Optional[float] = None, leeway: float = REFRESH_LEEWAY_SECONDS) -> bool:
        """Return True when the cached access token is outside the refresh leeway window."""
        ts = time.time() if now is None else now
        return bool(self.access_token) and (self.expires_at - leeway) > ts

    def is_refresh_valid(self, now: Optional[float] = None) -> bool:
        """Return True when a non-expired refresh token is cached (None expiry means offline)."""
        if not self.refresh_token:
            return False
        ts = time.time() if now is None else now
        return self.refresh_expires_at is None or self.refresh_expires_at > ts

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "fingerprint": self.fingerprint,
            "access_token": self.access_token,
            "expires_at": self.expires_at,
        }
        if self.refresh_token:
            if self.logout_client is not None:
                payload["logout_client"] = self.logout_client.to_dict()
            payload["refresh_token"] = self.refresh_token
            payload["refresh_expires_at"] = self.refresh_expires_at
        return payload


def config_fingerprint(config: AccountConfig | TargetConfig) -> str:
    """Return a SHA-256 fingerprint of an account's or target's stored configuration."""
    canonical = json.dumps(config.to_dict(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def tokens_dir(cache_dir: Path) -> Path:
    return cache_dir / "tokens"


def token_cache_path(cache_dir: Path, account_name: str) -> Path:
    validate_name("account", account_name)
    return tokens_dir(cache_dir) / f"{account_name}.json"


def token_lock_path(cache_dir: Path, account_name: str) -> Path:
    validate_name("account", account_name)
    return tokens_dir(cache_dir) / f"{account_name}.lock"


@contextlib.contextmanager
def account_token_lock(cache_dir: Path, account_name: str) -> Iterator[None]:
    """Hold an exclusive per-account lock so concurrent processes renew a token once, not in a race.

    Without it, two processes can both spend the same rotating refresh token; Keycloak rejects the
    second, and the loser would discard the winner's fresh session.
    """
    path = token_lock_path(cache_dir, account_name)
    if fcntl is None:
        yield
        return
    try:
        _ensure_private_dir(cache_dir)
        _ensure_private_dir(path.parent)
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise SensectlError(f"account '{account_name}': could not open token lock: {exc}", EXIT_AUTH) from exc
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def kc_check_dir(cache_dir: Path) -> Path:
    return cache_dir / "kc-check"


def kc_check_path(cache_dir: Path, account_name: str, target_name: str) -> Path:
    validate_name("account", account_name)
    validate_name("target", target_name)
    return kc_check_dir(cache_dir) / f"{account_name}@{target_name}.json"


def version_check_path(cache_dir: Path, target_name: str) -> Path:
    validate_name("target", target_name)
    return cache_dir / "version-check" / f"{target_name}.json"


def _ensure_private_dir(directory: Path) -> None:
    if not directory.exists():
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_token_cache(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
) -> Optional[TokenCacheEntry]:
    """Load an account's token cache if present, valid JSON, and matching its config fingerprint."""
    entry = read_cached_session(cache_dir, account_name)
    if entry is None or entry.fingerprint != config_fingerprint(account):
        return None
    return entry


def read_cached_session(cache_dir: Path, account_name: str) -> Optional[TokenCacheEntry]:
    """Read the saved session. Only logout may use it after the account changes."""
    path = token_cache_path(cache_dir, account_name)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None

    fingerprint = raw.get("fingerprint")
    if not isinstance(fingerprint, str):
        return None

    access_token = raw.get("access_token")
    expires_at = raw.get("expires_at")
    if not isinstance(access_token, str) or not access_token or not _is_number(expires_at):
        return None

    raw_refresh = raw.get("refresh_token")
    refresh_token: Optional[str] = raw_refresh if isinstance(raw_refresh, str) and raw_refresh else None

    raw_refresh_exp = raw.get("refresh_expires_at")
    refresh_expires_at: Optional[float]
    if refresh_token is None:
        refresh_expires_at = None
    elif raw_refresh_exp is None:
        refresh_expires_at = None
    elif _is_number(raw_refresh_exp):
        refresh_expires_at = float(raw_refresh_exp)
    else:
        return None

    logout_client = None
    if "logout_client" in raw:
        try:
            logout_client = AccountConfig.from_dict(account_name, raw["logout_client"])
        except SensectlError:
            pass

    return TokenCacheEntry(
        access_token=access_token,
        expires_at=float(expires_at),
        fingerprint=fingerprint,
        logout_client=logout_client,
        refresh_token=refresh_token,
        refresh_expires_at=refresh_expires_at,
    )


def save_token_cache(cache_dir: Path, account_name: str, entry: TokenCacheEntry) -> Path:
    """Atomically write an account's token cache with mode 0600."""
    path = token_cache_path(cache_dir, account_name)
    try:
        _ensure_private_dir(cache_dir)
        atomic_write_json(path, entry.to_dict(), mode=0o600)
    except OSError as exc:
        raise SensectlError(f"account '{account_name}': could not write token cache: {exc}", EXIT_AUTH) from exc
    return path


def delete_token_cache(cache_dir: Path, account_name: str) -> None:
    """Delete an account's token cache file if it exists."""
    with contextlib.suppress(OSError):
        token_cache_path(cache_dir, account_name).unlink()


def is_kc_check_valid(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    target_name: str,
    target: TargetConfig,
    *,
    now: Optional[float] = None,
    ttl: float = KC_CHECK_TTL_SECONDS,
) -> bool:
    """Return True when a fresh, fingerprint-matching Keycloak check marker exists."""
    path = kc_check_path(cache_dir, account_name, target_name)
    if not path.is_file():
        return False
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(raw, dict):
        return False

    if raw.get("account_fingerprint") != config_fingerprint(account):
        return False
    if raw.get("target_fingerprint") != config_fingerprint(target):
        return False

    checked_at = raw.get("checked_at")
    if not _is_number(checked_at):
        return False

    ts = time.time() if now is None else now
    age = ts - float(checked_at)
    return -_MAX_FUTURE_SKEW_SECONDS <= age < ttl


def save_kc_check(
    cache_dir: Path,
    account_name: str,
    account: AccountConfig,
    target_name: str,
    target: TargetConfig,
    *,
    now: Optional[float] = None,
) -> Path:
    """Atomically write a 0600 Keycloak verification marker bound to account and target fingerprints."""
    path = kc_check_path(cache_dir, account_name, target_name)
    ts = time.time() if now is None else now
    payload = {
        "account_fingerprint": config_fingerprint(account),
        "target_fingerprint": config_fingerprint(target),
        "checked_at": ts,
    }
    try:
        _ensure_private_dir(cache_dir)
        atomic_write_json(path, payload, mode=0o600)
    except OSError as exc:
        raise SensectlError(f"could not write Keycloak verification cache: {exc}", EXIT_AUTH) from exc
    return path


def load_version_check(
    cache_dir: Path,
    target_name: str,
    target: TargetConfig,
) -> tuple[bool, Optional[str]]:
    """Return (found, version) from a fresh, fingerprint-matching version marker.

    found is False when there is no usable marker; a found marker's version is None when the check came back unknown.
    """
    try:
        raw = json.loads(version_check_path(cache_dir, target_name).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, None
    if not isinstance(raw, dict) or raw.get("target_fingerprint") != config_fingerprint(target):
        return False, None

    version = raw.get("version")
    checked_at = raw.get("checked_at")
    if not (version is None or isinstance(version, str)) or not _is_number(checked_at):
        return False, None

    age = time.time() - float(checked_at)
    if not -_MAX_FUTURE_SKEW_SECONDS <= age < KC_CHECK_TTL_SECONDS:
        return False, None
    return True, version


def save_version_check(
    cache_dir: Path,
    target_name: str,
    target: TargetConfig,
    version: Optional[str],
) -> None:
    """Atomically write a 0600 version marker bound to the target's fingerprint, None recording an unknown version.

    A marker that cannot be written is skipped, so the next command asks the orchestrator again.
    """
    payload = {"target_fingerprint": config_fingerprint(target), "checked_at": time.time(), "version": version}
    with contextlib.suppress(OSError):
        _ensure_private_dir(cache_dir)
        atomic_write_json(version_check_path(cache_dir, target_name), payload, mode=0o600)


def delete_version_check(cache_dir: Path, target_name: str) -> None:
    """Remove a target's version marker, so the next check asks the orchestrator."""
    with contextlib.suppress(OSError):
        version_check_path(cache_dir, target_name).unlink()


def _delete_kc_checks(cache_dir: Path, matches: Any) -> None:
    check_dir = kc_check_dir(cache_dir)
    if not check_dir.is_dir():
        return
    try:
        for entry in check_dir.iterdir():
            if entry.is_file() and entry.name.endswith(".json") and matches(entry.name[: -len(".json")]):
                try:
                    entry.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def delete_account_caches(cache_dir: Path, account_name: str) -> None:
    """Remove the token cache, token lock, and Keycloak check markers for a deleted account."""
    delete_token_cache(cache_dir, account_name)
    try:
        token_lock_path(cache_dir, account_name).unlink()
    except OSError:
        pass
    prefix = f"{account_name}@"
    _delete_kc_checks(cache_dir, lambda stem: stem.startswith(prefix))


def delete_target_caches(cache_dir: Path, target_name: str) -> None:
    """Remove the Keycloak check markers and the version marker for a deleted target."""
    delete_version_check(cache_dir, target_name)
    suffix = f"@{target_name}"
    _delete_kc_checks(cache_dir, lambda stem: stem.endswith(suffix))
