"""Compare the target orchestrator's SENSE-O version with the range this release supports."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

from sensectl import SUPPORTED_SENSE_O, SensectlError, version_in_range
from sensectl.cache import load_version_check, save_version_check
from sensectl.config import TargetConfig
from sensectl.http_client import http_request, resolve_api_url

# The same short wait doctor gives each probe; the check must not hold up the command it runs in.
CHECK_TIMEOUT = 10.0


def fetch_orchestrator_version(target: TargetConfig) -> Optional[str]:
    """Return the version the orchestrator reports at /system/version, or None when it cannot be learned."""
    try:
        url, _ = resolve_api_url(target.orch_url, "/system/version")
        response = http_request(
            "GET",
            url,
            headers=[("Accept", "application/json")],
            insecure_tls=target.insecure_tls,
            timeout=CHECK_TIMEOUT,
        )
    except SensectlError:
        return None
    if response.status != 200:
        return None
    try:
        payload = response.json()
    except (UnicodeDecodeError, ValueError):
        return None
    version = payload.get("version") if isinstance(payload, dict) else None
    if not isinstance(version, str) or version_in_range(version, SUPPORTED_SENSE_O) is None:
        return None
    return version


def bundled_cli_url(target: TargetConfig) -> str:
    """Return the URL of the sensectl copy the target's orchestrator bundles, which matches its release."""
    url, _ = resolve_api_url(target.orch_url, "/StackV-web/cli/sensectl")
    return url


def check_orchestrator_version(
    cache_dir: Path,
    target_name: str,
    target: TargetConfig,
    *,
    fresh: bool = False,
) -> None:
    """Learn the target's version and warn on stderr when it is outside SUPPORTED_SENSE_O.

    The version comes from the target's marker when it is under an hour old, unless fresh is set, and otherwise from
    the orchestrator, recording the result in the marker.

    It warns and never raises: refusing would break scripts whenever an orchestrator upgrades ahead of the CLI, and a
    version outside the range does not mean the call will fail.
    """
    found, version = (False, None) if fresh else load_version_check(cache_dir, target_name, target)
    if not found:
        version = fetch_orchestrator_version(target)
        save_version_check(cache_dir, target_name, target, version)
    if version is not None and version_in_range(version, SUPPORTED_SENSE_O) is False:
        sys.stderr.write(
            f"sensectl: warning: target '{target_name}' runs SENSE-O {version}, outside this sensectl's supported "
            f"range {SUPPORTED_SENSE_O}; the copy matched to it is at {bundled_cli_url(target)}\n"
        )
