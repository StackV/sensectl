# sensectl

`sensectl` is the command-line client for the SENSE Orchestrator. It handles signs in to Keycloak authentication
servers, manages named targets and accounts, and serves as a toolkit for SENSE-O operations and support. It uses only
the Python 3.9 standard library, so it runs anywhere a `python3` does, with zero-dependencies and nothing to install.

How to use it (targets, accounts, grants, the write guard, exit codes, and `doctor`) is in
[`docs/usage.md`](docs/usage.md). `sensectl --help` and `sensectl COMMAND --help` are the full reference.

## Installing

Every orchestrator serves the copy it bundles at `/StackV-web/cli/sensectl`, with its checksum at
`/StackV-web/cli/SHA256SUMS` and setup instructions for people at `/StackV-web/cli/` and for agents at
`/StackV-web/cli/SKILL.md`. That copy is the one matched to the deployment it came from.

Each GitHub release attaches the same single-file executable and its `SHA256SUMS`:

```bash
curl -fLO https://github.com/StackV/sensectl/releases/download/v0.3.1/sensectl
curl -fLO https://github.com/StackV/sensectl/releases/download/v0.3.1/SHA256SUMS
shasum -a 256 -c SHA256SUMS && chmod +x sensectl && mv sensectl ~/.local/bin/
```

`pipx install git+https://github.com/StackV/sensectl@v0.3.1` installs it as a package with a `sensectl` command.

From a checkout, `bin/sensectl` runs the package in place with no build step. Link it onto your `PATH` and it follows
whatever branch the checkout has:

```bash
ln -s "$PWD/bin/sensectl" ~/.local/bin/sensectl
```

## Building

```bash
python3 build.py                      # writes dist/sensectl and dist/SHA256SUMS
python3 build.py --output-dir DIR
```

`build.py` checks `release.json`, then packs the `sensectl/` package, that file included, into a zipapp with
`#!/usr/bin/env python3`.

## Versioning

`sensectl/release.json` holds both values `sensectl version` prints:

```json
{
  "cli_version": "0.3.1",
  "supported_sense_o": ">=26.09, <28.0"
}
```

`supported_sense_o` is the range of orchestrator releases this CLI works with, and it must have both a lower and an
upper bound; `build.py` refuses an open-ended range. An agent following a deployment's `SKILL.md` reuses an installed
copy only when its `cli_version` is the one the deployment bundles and its range includes the deployment's version.

`release.json` sits inside the package and is read as package data, so a checkout, the executable, and a pip install
all report the same two values. How a release is cut is in [`docs/releasing.md`](docs/releasing.md).

## Layout

| Path                      | Holds                                                                           |
|---------------------------|---------------------------------------------------------------------------------|
| `sensectl/cli.py`         | The argument parser and command dispatch                                        |
| `sensectl/commands/`      | One module per command group: `api`, `target`, `account`, `auth`, and so on     |
| `sensectl/config.py`      | Config file paths, the schema, and atomic 0600 writes                           |
| `sensectl/cache.py`       | The token cache, the per-account renewal lock, and Keycloak check markers       |
| `sensectl/keycloak.py`    | The four grants, token renewal, logout, and the issuer check                    |
| `sensectl/http_client.py` | HTTP over `urllib`, and the rule that keeps API paths on the target             |
| `sensectl/release.json`   | The CLI version and supported orchestrator range                                |
| `bin/sensectl`            | The launcher that runs the package from a checkout                              |
| `build.py`                | The zipapp build                                                                |
| `tests/`                  | Unit tests against a local server standing in for the orchestrator and Keycloak |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

CI runs them on Python 3.9, the oldest version the package supports, and on the newest. They include a zipapp build.

## License

See [`LICENSE`](LICENSE).
