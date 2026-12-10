# Changelog

User-visible changes to `sensectl`, newest first. Each release's section becomes its GitHub release notes.

## 0.4.1 - 2026-12-10

`config migrate --py-client [FILE]` imports a sense-o-py-client `sense-o-auth.yaml` as a target and a password-grant
account, found where the py-client looks for it when `FILE` is omitted.

## 0.4.0 - 2026-12-10

Releases are published to PyPI as well as GitHub, so `pipx install sensectl` installs the latest one.

`api`, `login`, `whoami`, `auth token` given a target, `target add` with discovery, and `init` warn on stderr when the
target's SENSE-O version is outside the range this release supports, and name the copy of `sensectl` bundled with that
orchestrator. `api`, `login`, `whoami`, and `auth token` ask the orchestrator at most once an hour per target, `target
add` and `init` ask every time, and the command itself runs as before. `doctor` reports the same comparison as an
`orchestrator_version` check, which is a warning and never fails the run.

## 0.3.2 - 2026-12-10

The executable builds reproducibly: building a release's tag on any platform gives the same bytes as the published
`sensectl`, so anyone can check a download against its source. To get there it stores its files uncompressed, which
grows it from about 51 KB to about 180 KB.

`auth token --json` prints the access token with its type and expiry, so a program that calls `sensectl` for tokens
can reuse one until it expires instead of asking before every request.

## 0.3.1 - 2026-12-09

The first release from this repository. The `sensectl` package is the copy bundled with the orchestrator at StackV
commit `9e49f6178390bf206802065180a27fb0899012d5`, unchanged. The launcher that runs it from a checkout is now
`bin/sensectl`.

Released under the MIT license, whose text the executable now carries as `LICENSE`.
