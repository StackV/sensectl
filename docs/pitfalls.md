# Pitfalls

Mistakes that pass the tests on a developer's machine, then fail in CI, on another platform, or inside the zipapp.

## Python 3.9

A newer local Python accepts code that 3.9 rejects. `from __future__ import annotations` makes `X | None` legal in an
annotation only; the same expression in `isinstance`, a default value, or `typing.get_type_hints` raises on 3.9. The CI
job on 3.9 is the check, and `uv run --python 3.9 python -m unittest discover -s tests` runs it locally.

`actions/setup-python` has no Python 3.9 build for Ubuntu 26.04, which `ubuntu-latest` became in November 2026, so the
3.9 job pins `runs-on: ubuntu-24.04`. Raising the floor to 3.10 removes the pin.

## Inside the zipapp

In the zipapp, `__file__` is a path inside the archive, so `Path(__file__).parent / "release.json"` works from a
checkout and fails from the executable. Read packaged files with `importlib.resources`, as `sensectl/__init__.py` does
for `release.json`, and run the built `dist/sensectl` before trusting a change to how the package finds its files.

## Platforms

Windows has no `fcntl` and no `os.fchmod`. `cache.py` treats the renewal lock as best effort when `fcntl` is missing,
and `config.py` falls back to `os.chmod` on the temporary file. Keep both fallbacks when touching those paths: they are
cheap, and the alternative is a CLI that fails to import.
