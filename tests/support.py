"""Shared helper for running the sensectl CLI in-process from the tests."""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
from typing import Optional, Union
from unittest import mock

CLI_DIR = Path(__file__).resolve().parent.parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

from sensectl.cli import main  # noqa: E402


def run_cli(
    argv: list[str],
    *,
    env: Optional[dict[str, str]] = None,
    stdin: Optional[Union[str, bytes]] = None,
) -> tuple[int, str, str]:
    """Run sensectl with captured stdout and stderr, and return (exit code, stdout, stderr).

    SENSECTL_TARGET and SENSECTL_ACCOUNT are blanked unless `env` sets them, so the caller's shell cannot steer a test.
    `stdin`, when given, is what the command reads from a non-terminal stdin.
    """
    stdout = io.StringIO()
    stderr = io.StringIO()
    clean_env = {"SENSECTL_TARGET": "", "SENSECTL_ACCOUNT": ""}
    clean_env.update(env or {})
    with mock.patch.dict(os.environ, clean_env, clear=False):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            if stdin is None:
                code = main(argv)
            else:
                raw = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
                with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")):
                    code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()
