"""Tests for build.py zipapp packaging, SHA256SUMS, CLI release metadata, and bin/sensectl."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from build import LICENSE_FILE, RELEASE_FILE, build_zipapp
from sensectl import load_release_metadata, validate_supported_sense_o


class BuildAndLauncherTests(unittest.TestCase):
    def test_build_zipapp_produces_runnable_artifact_and_checksum(self) -> None:
        cli_version, supported_sense_o = load_release_metadata(RELEASE_FILE)

        expected_output = f"sensectl {cli_version}\nsupported SENSE-O: {supported_sense_o}"

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            artifact, checksums_file = build_zipapp(out_dir)

            self.assertEqual(artifact, out_dir / "sensectl")
            self.assertEqual(checksums_file, out_dir / "SHA256SUMS")
            self.assertTrue(artifact.is_file())
            self.assertTrue(checksums_file.is_file())

            # Check shebang and mode 0755
            first_line = artifact.read_bytes().splitlines()[0]
            self.assertEqual(first_line, b"#!/usr/bin/env python3")
            self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o755)

            with zipfile.ZipFile(artifact) as archive:
                self.assertEqual(archive.read("LICENSE"), LICENSE_FILE.read_bytes())

            # Verify SHA256SUMS matches artifact
            expected_digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            self.assertEqual(checksums_file.read_text(encoding="utf-8"), f"{expected_digest}  sensectl\n")

            # Run the zipapp outside the repo checkout with clean PYTHONPATH
            clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            proc = subprocess.run(
                [str(artifact), "version"],
                cwd=tmp,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), expected_output)

            json_proc = subprocess.run(
                [str(artifact), "version", "--json"],
                cwd=tmp,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(json_proc.returncode, 0, json_proc.stderr)
            self.assertEqual(
                json.loads(json_proc.stdout),
                {"cli_version": cli_version, "supported_sense_o": supported_sense_o},
            )

            # Verify non-zero exit codes propagate from the zipapp
            bad_proc = subprocess.run(
                [str(artifact), "--config-dir", str(Path(tmp) / "cfg"), "target", "show", "missing"],
                cwd=tmp,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_proc.returncode, 2, bad_proc.stderr)

    def test_build_zipapp_is_reproducible(self) -> None:
        # Two builds on one machine match even when timestamps leak or deflate varies by zlib, so the metadata that
        # keeps other machines' builds identical is checked as well.
        with tempfile.TemporaryDirectory() as tmp:
            first, _ = build_zipapp(Path(tmp) / "first")
            second, _ = build_zipapp(Path(tmp) / "second")
            self.assertEqual(first.read_bytes(), second.read_bytes())

            with zipfile.ZipFile(first) as archive:
                entries = archive.infolist()
        names = [entry.filename for entry in entries]
        self.assertEqual(names, sorted(names))
        for entry in entries:
            self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0), entry.filename)
            self.assertEqual(entry.external_attr, 0o100644 << 16, entry.filename)
            self.assertEqual(entry.create_system, 3, entry.filename)
            self.assertEqual(entry.compress_type, zipfile.ZIP_STORED, entry.filename)

    def test_launcher_runs_through_a_symlink_and_reports_release_metadata(self) -> None:
        cli_version, supported_sense_o = load_release_metadata(RELEASE_FILE)
        expected_output = f"sensectl {cli_version}\nsupported SENSE-O: {supported_sense_o}"

        launcher = REPO_ROOT / "bin" / "sensectl"
        self.assertTrue(os.access(launcher, os.X_OK), "bin/sensectl must be executable")
        clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "sensectl"
            link.symlink_to(launcher)
            proc = subprocess.run(
                [str(link), "version"],
                cwd=tmp,
                env=clean_env,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), expected_output)

    def test_release_metadata_rejects_unbounded_supported_sense_o(self) -> None:
        with self.assertRaises(ValueError):
            validate_supported_sense_o(">=26.09")


if __name__ == "__main__":
    unittest.main()
