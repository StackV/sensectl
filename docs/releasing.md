# Releasing

A release is a `vX.Y.Z` tag on `main` whose GitHub release carries three files: the `sensectl` zipapp, its
`SHA256SUMS`, and `release.json`. The same version's sdist and wheel go to PyPI. The orchestrator pins one release by
version and checksum and serves it as its bundled copy.

## Versions

`cli_version` in `sensectl/release.json` follows semantic versioning. A change to a command, an option, an exit code,
or the config schema that breaks an existing script or config is a major bump once the CLI reaches 1.0, and a minor bump
before then. `supported_sense_o` names the orchestrator releases this version works with, with both bounds. Move or
widen it when the orchestrator API the CLI depends on changes, and in time for each orchestrator release that reaches
the upper bound: the orchestrator's build refuses a pinned CLI whose range leaves out its own version.

## Cutting a release

1. In a pull request into `main`, set `cli_version` (and `supported_sense_o` if it moves) and turn the `Unreleased`
   heading of `CHANGELOG.md` into `## X.Y.Z - YYYY-MM-DD`.
2. Once it merges, tag the merge commit and push the tag:

   ```bash
   git fetch origin && git tag vX.Y.Z origin/main && git push origin vX.Y.Z
   ```

3. The `release` workflow fails unless the tag matches `cli_version`, runs the tests, builds the zipapp, the sdist, and
   the wheel, and publishes the GitHub release with the three files and the changelog section as its notes. Its `pypi`
   job then uploads the sdist and wheel. If only that upload fails, re-run the `pypi` job alone.
4. To ship it in the orchestrator, open a StackV pull request that bumps the pinned version and its SHA-256, taken from
   the release's `SHA256SUMS`.

A published version is never rebuilt or retagged. A fix is a new patch release.

## PyPI

The `sensectl` project on PyPI accepts uploads only through trusted publishing, so no API token is stored anywhere.
PyPI trusts the `pypi` job of `.github/workflows/release.yml` in `StackV/sensectl` when it runs in the repository's
`pypi` environment. Setting that up is done once, by a PyPI owner of the project:

1. On PyPI, add a trusted publisher with owner `StackV`, repository `sensectl`, workflow `release.yml`, and
   environment `pypi`. Before the first upload this is a pending publisher, which does not reserve the name.
2. In the repository's settings, create the `pypi` environment. A required reviewer on it makes each upload wait for
   approval.

PyPI never accepts the same version twice, which matches the rule above.

## Checking a release

Building a release's tag gives the same bytes as its published `sensectl`, whatever the platform, Python version, or
file times of the checkout; `build.build_zipapp` says what keeps them stable. To check a release, rebuild it and compare
the checksums:

```bash
git checkout vX.Y.Z && python3 build.py
gh release download vX.Y.Z --repo StackV/sensectl --pattern SHA256SUMS --output - | diff - dist/SHA256SUMS
```

0.3.1 predates the reproducible build and is the one release this check fails for.
