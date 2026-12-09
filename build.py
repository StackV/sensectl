#!/usr/bin/env python3
"""Build a standalone executable sensectl zipapp and its SHA256SUMS file."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from typing import Optional, Sequence
import zipfile

CLI_DIR = Path(__file__).resolve().parent
PACKAGE_DIR = CLI_DIR / "sensectl"
RELEASE_FILE = PACKAGE_DIR / "release.json"
LICENSE_FILE = CLI_DIR / "LICENSE"
DEFAULT_OUTPUT_DIR = CLI_DIR / "dist"

SHEBANG = b"#!/usr/bin/env python3\n"
MAIN_PY = "import sensectl.__main__\nsensectl.__main__.entrypoint()\n"
# The earliest time a zip entry can record; any fixed value would do.
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)

# Importing the package from the source tree must not leave __pycache__ in the checkout.
sys.dont_write_bytecode = True
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

from sensectl import load_release_metadata


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _archive_members() -> list[tuple[str, bytes]]:
    """Return the zipapp's (name, content) pairs, sorted by name."""
    members = [
        # The MIT license requires its notice in every copy, and the zipapp is the copy most people get.
        ("LICENSE", LICENSE_FILE.read_bytes()),
        ("__main__.py", MAIN_PY.encode("utf-8")),
    ]
    for path in PACKAGE_DIR.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
            continue
        if path.name == ".DS_Store":
            continue
        members.append((path.relative_to(CLI_DIR).as_posix(), path.read_bytes()))
    return sorted(members)


def build_zipapp(output_dir: Path) -> tuple[Path, Path]:
    """Package the sensectl package, its release.json, and LICENSE into output_dir/sensectl and SHA256SUMS.

    The same source builds the same bytes on any machine: entries are sorted and stored uncompressed, and each gets
    the same timestamp, mode, and creating system whatever the checkout's file times, umask, or platform.
    """
    # Validated here so a bad release.json fails the build rather than the first run.
    load_release_metadata(RELEASE_FILE)

    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / "sensectl"
    checksums_file = output_dir / "SHA256SUMS"

    fd, tmp_name = tempfile.mkstemp(prefix=".sensectl.", suffix=".tmp", dir=str(output_dir))
    tmp_artifact = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(SHEBANG)
            with zipfile.ZipFile(handle, "w") as archive:
                for name, content in _archive_members():
                    info = zipfile.ZipInfo(name, date_time=ZIP_TIMESTAMP)
                    # Deflate output depends on the zlib build; Fedora's zlib-ng compresses differently than zlib.
                    info.compress_type = zipfile.ZIP_STORED
                    info.create_system = 3  # Unix; ZipInfo defaults to 0 on Windows.
                    info.external_attr = 0o100644 << 16
                    archive.writestr(info, content)
        os.chmod(tmp_artifact, 0o755)
        os.replace(str(tmp_artifact), str(artifact))
    except BaseException:
        try:
            tmp_artifact.unlink()
        except OSError:
            pass
        raise

    digest = _sha256_file(artifact)
    checksums_file.write_text(f"{digest}  sensectl\n", encoding="utf-8")
    return artifact, checksums_file


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone sensectl zipapp and SHA256SUMS.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write sensectl and SHA256SUMS into.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    artifact, checksums_file = build_zipapp(args.output_dir)
    sys.stdout.write(f"Built {artifact} and {checksums_file}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
