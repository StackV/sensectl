# sensectl

`sensectl` is the command-line client for the SENSE Orchestrator (SENSE-O). It signs in to Keycloak, manages named
targets and accounts, and calls the orchestrator's REST API through a write guard. It runs on Python 3.9+ with no
third-party dependencies.

How to use it (targets, accounts, grants, the write guard, exit codes, and `doctor`) is in
[`docs/usage.md`](https://github.com/StackV/sensectl/blob/main/docs/usage.md). `sensectl --help` and
`sensectl COMMAND --help` are the full reference.

## Installing

Every orchestrator serves its bundled copy at `/StackV-web/cli/sensectl` and its checksum at
`/StackV-web/cli/SHA256SUMS`, matched to that deployment. Setup instructions are at `/StackV-web/cli/` for people and
`/StackV-web/cli/SKILL.md` for agents.

Each GitHub release attaches the same single-file executable and its `SHA256SUMS`. These commands fetch the latest
release; replace `latest/download` with `download/vX.Y.Z` for a given one:

```bash
curl -fLO https://github.com/StackV/sensectl/releases/latest/download/sensectl
curl -fLO https://github.com/StackV/sensectl/releases/latest/download/SHA256SUMS
shasum -a 256 -c SHA256SUMS && chmod +x sensectl && mv sensectl ~/.local/bin/
```

`pipx install sensectl` installs the latest release from PyPI as a package with a `sensectl` command, and
`pipx install sensectl==X.Y.Z` installs a given one.

From a checkout, `bin/sensectl` runs the package in place with no build step. Link it onto your `PATH` and it follows
whatever branch is checked out:

```bash
ln -s "$PWD/bin/sensectl" ~/.local/bin/sensectl
```

## Building

```bash
python3 build.py                      # writes dist/sensectl and dist/SHA256SUMS
python3 build.py --output-dir DIR
```

`build.py` validates `sensectl/release.json`, then packs `sensectl/` (including `release.json`) and `LICENSE` into a
zipapp with a `#!/usr/bin/env python3` shebang.

## Versioning

[`sensectl/release.json`](https://github.com/StackV/sensectl/blob/main/sensectl/release.json) holds both values
`sensectl version` prints: `cli_version`, the release's own version, and `supported_sense_o`, the range of
orchestrator releases this CLI works with. The range must have both a lower and an upper bound; `build.py` refuses an
open-ended one. An agent following a deployment's `SKILL.md` reuses an installed copy only when `cli_version` matches
the bundled copy and `supported_sense_o` covers the deployment's version.

`release.json` sits inside the package and is read as package data, so a checkout, the executable, and a pip install all
report the same two values. How a release is cut is in
[`docs/releasing.md`](https://github.com/StackV/sensectl/blob/main/docs/releasing.md).

## Layout

| Path                      | Holds                                                                            |
|---------------------------|----------------------------------------------------------------------------------|
| `sensectl/cli.py`         | The argument parser and command dispatch                                         |
| `sensectl/commands/`      | Command handlers: `account`, `api`, `auth`, `config`, `doctor`, `init`, `target` |
| `sensectl/config.py`      | Config file paths, the schema, and atomic 0600 writes                            |
| `sensectl/cache.py`       | The token cache, the per-account renewal lock, and issuer check markers          |
| `sensectl/keycloak.py`    | The four grants, token renewal, logout, and the issuer check                     |
| `sensectl/http_client.py` | HTTP over `urllib`, and the rule that keeps API paths on the target              |
| `sensectl/release.json`   | The CLI version and supported orchestrator range                                 |
| `bin/sensectl`            | The launcher that runs the package from a checkout                               |
| `build.py`                | The zipapp build                                                                 |
| `tests/`                  | Unit tests against a local server standing in for the orchestrator and Keycloak  |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

CI runs the tests on Python 3.9 (the oldest supported version) and the latest Python 3 release. The suite includes a
zipapp build.

## License

MIT. See [`LICENSE`](https://github.com/StackV/sensectl/blob/main/LICENSE).
