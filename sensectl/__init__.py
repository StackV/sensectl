"""Zero-dependency CLI package for the SENSE Orchestrator."""

from __future__ import annotations

from importlib import resources
import json
from pathlib import Path
import re
from typing import Optional

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_WRITE_REFUSED = 4
EXIT_NETWORK = 5

_LOWER_BOUND_RE = re.compile(r"^(>=|>)\s*[0-9]+(?:\.[0-9]+)*$")
_UPPER_BOUND_RE = re.compile(r"^(<=|<)\s*[0-9]+(?:\.[0-9]+)*$")
_BOUND_RE = re.compile(r"(>=|>|<=|<)\s*([0-9]+(?:\.[0-9]+)*)")
# A part is capped at nine digits: longer is no release number, and int() refuses one past 4300 digits.
_VERSION_RE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9})*")


class SensectlError(Exception):
    """CLI error carrying a standardized sensectl exit code."""

    def __init__(self, message: str, exit_code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


def validate_supported_sense_o(spec: str) -> str:
    """Validate that supported_sense_o declares explicit lower and upper version bounds."""
    clauses = [part.strip() for part in spec.split(",") if part.strip()]
    has_lower = any(_LOWER_BOUND_RE.match(clause) for clause in clauses)
    has_upper = any(_UPPER_BOUND_RE.match(clause) for clause in clauses)
    if len(clauses) != 2 or not (has_lower and has_upper):
        raise ValueError(
            "supported_sense_o must declare explicit lower and upper bounds "
            f"(for example '>=26.09, <27.0'), got {spec!r}"
        )
    return ", ".join(clauses)


def _version_key(version: str, length: int) -> tuple[int, ...]:
    parts = [int(part) for part in version.split(".")]
    return tuple(parts + [0] * (length - len(parts)))


def version_in_range(version: str, spec: str) -> Optional[bool]:
    """Return whether a version satisfies every clause of a range such as '>=26.09, <28.0'.

    Both sides compare as dotted integers padded with zeros, so 26.9 equals 26.09 and 28 equals 28.0. The range must
    have passed validate_supported_sense_o. Return None when the version is not dotted integers, which callers treat
    as unknown.
    """
    if not _VERSION_RE.fullmatch(version):
        return None
    for clause in spec.split(","):
        operator, bound = _BOUND_RE.fullmatch(clause.strip()).groups()
        length = max(version.count("."), bound.count(".")) + 1
        left, right = _version_key(version, length), _version_key(bound, length)
        satisfied = {">=": left >= right, ">": left > right, "<=": left <= right, "<": left < right}[operator]
        if not satisfied:
            return False
    return True


def load_release_metadata(release_file: Path) -> tuple[str, str]:
    """Read and validate (cli_version, supported_sense_o) from a release.json file."""
    return _parse_release_metadata(release_file.read_text(encoding="utf-8"), str(release_file))


def _parse_release_metadata(text: str, source: str) -> tuple[str, str]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {source}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"CLI release metadata in {source} must be a JSON object")

    cli_version = raw.get("cli_version")
    if not isinstance(cli_version, str) or not cli_version.strip():
        raise ValueError(f"cli_version must be a non-empty string in {source}")

    supported_raw = raw.get("supported_sense_o")
    if not isinstance(supported_raw, str) or not supported_raw.strip():
        raise ValueError(f"supported_sense_o must be a non-empty string in {source}")
    supported_sense_o = validate_supported_sense_o(supported_raw)

    return cli_version.strip(), supported_sense_o


def _resolve_release_metadata() -> tuple[str, str]:
    # importlib.resources reads the packaged file the same way from a checkout, a zipapp, or a pip install.
    text = resources.files(__name__).joinpath("release.json").read_text(encoding="utf-8")
    return _parse_release_metadata(text, "sensectl/release.json")


__version__, SUPPORTED_SENSE_O = _resolve_release_metadata()

__all__ = [
    "EXIT_AUTH",
    "EXIT_ERROR",
    "EXIT_NETWORK",
    "EXIT_OK",
    "EXIT_USAGE",
    "EXIT_WRITE_REFUSED",
    "SUPPORTED_SENSE_O",
    "SensectlError",
    "__version__",
    "load_release_metadata",
    "validate_supported_sense_o",
    "version_in_range",
]
