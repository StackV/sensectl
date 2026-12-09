#!/usr/bin/env python3
"""Build a standalone executable sensectl zipapp and its SHA256SUMS file."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Optional, Sequence
import zipapp

CLI_DIR = Path(__file__).resolve().parent
PACKAGE_DIR = CLI_DIR / "sensectl"
RELEASE_FILE = PACKAGE_DIR / "release.json"
LICENSE_FILE = CLI_DIR / "LICENSE"
DEFAULT_OUTPUT_DIR = CLI_DIR / "dist"

# Importing the package from the source tree must not leave __pycache__ there during a Maven build.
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


def build_zipapp(output_dir: Path) -> tuple[Path, Path]:
    """Package the sensectl package, its release.json, and LICENSE into output_dir/sensectl and SHA256SUMS."""
    # Validated here so a bad release.json fails the build rather than the first run.
    load_release_metadata(RELEASE_FILE)

    output_dir.mkdir(parents=True, exist_ok=True)
    artifact = output_dir / "sensectl"
    checksums_file = output_dir / "SHA256SUMS"

    with tempfile.TemporaryDirectory(prefix="sensectl-build-") as stage_root:
        stage_path = Path(stage_root)
        shutil.copytree(
            PACKAGE_DIR,
            stage_path / "sensectl",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store"),
        )
        # The MIT license requires its notice in every copy, and the zipapp is the copy most people get.
        shutil.copyfile(LICENSE_FILE, stage_path / "LICENSE")
        fd, tmp_name = tempfile.mkstemp(prefix=".sensectl.", suffix=".tmp", dir=str(output_dir))
        os.close(fd)
        tmp_artifact = Path(tmp_name)
        try:
            zipapp.create_archive(
                stage_path,
                target=str(tmp_artifact),
                interpreter="/usr/bin/env python3",
                main="sensectl.__main__:entrypoint",
                compressed=True,
            )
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
