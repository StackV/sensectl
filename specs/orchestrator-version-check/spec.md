---
status: implemented
---

# Orchestrator version check

## Problem

`sensectl/release.json` names the orchestrator releases a CLI works with in `supported_sense_o`, but nothing compares
that range with the orchestrator a command talks to. The range only reaches the user through `sensectl version`
(`cli._cmd_version`), which runs offline. A bundled copy is matched to its orchestrator by the orchestrator's build,
so this gap was harmless while the bundled copy was the main way to get the CLI. Publishing releases to PyPI (PR #3)
changes that: `pipx install sensectl` gives the newest release, whose range can leave out the orchestrator the user
calls, and nothing tells them.

The orchestrator reports its version, unauthenticated, at `/StackV-web/restapi/system/version`, as a JSON object whose
`version` key holds the release (`"26.09"`) beside build metadata under `git.*` keys. `/system/info`, which
`target add`, `init`, `doctor`, and the issuer check already read, does not carry it.

## Decisions

1. When the target's version is outside `supported_sense_o`, the command prints one warning to stderr and runs as it
   would otherwise, with its exit code unchanged. Refusing would break scripts whenever an orchestrator upgrades ahead
   of the CLI, and a version mismatch does not mean the API call will fail.
2. The check runs on every command that already sends a request to the orchestrator: `api` (with an account or
   `--anon`), `login`, `whoami`, `auth token` when a target is resolved, `target add`, `init`, and `doctor`. Commands
   that make no request to the orchestrator today stay offline, so `version`, `config`, and the `target` and `account`
   list, show, set, use, and remove commands gain no network call.
3. A target's result is cached for one hour, the lifetime of the issuer check marker, so a command adds at most one
   request per target per hour and an orchestrator upgrade shows within the hour.
4. When the version cannot be learned (the request fails, the endpoint answers anything but HTTP 200 with a JSON
   object, or `version` is missing or not a dotted number), everyday commands say nothing and cache the unknown result
   for the same hour, so an older orchestrator without the endpoint costs one request an hour. `doctor` reports it as a
   warning.

## Design

### Comparing versions

A new function beside `validate_supported_sense_o` in `sensectl/__init__.py` decides whether a version string falls
inside a range string. Both sides are dotted integers compared as tuples, padded with zeros, so `26.9` and `26.09` are
the same release and `28` equals `28.0`. A version that is not dotted integers is unknown (decision 4).

### The request

The check sends `GET /system/version` through `resolve_api_url` and `http_request`, so it stays on the target's origin,
follows no redirect, and honors the target's `insecure_tls`. It carries no `Authorization` header in any command, `api`
included. It uses a short timeout, the 10 seconds `doctor` uses (`doctor.CHECK_TIMEOUT`), and a timeout or transport
error counts as unknown rather than as a failed command.

### The cache

The result lives in a version marker at `<cache_dir>/version-check/<target>.json`, written 0600 through
`config.atomic_write_json` like the Keycloak check markers in `cache.py`. It holds the target's config fingerprint
(`cache.config_fingerprint`), the time of the check, and the reported version or null for unknown. A marker whose
fingerprint no longer matches, such as after `target set` changes the URL, is ignored. `cache.delete_target_caches`
removes it with the target's other markers. The marker holds nothing secret.

A cached out-of-range result warns on every command until it expires, without a new request; a cached in-range or
unknown result is silent.

### Where each command runs it

In `api`, the check runs after the write guard, which keeps its place as the first check, and before the issuer
check and any token request. `login`, `whoami`, and `auth token` run it next to their `verify_target_keycloak` call,
but on its own: a target with `kc_check` off is still checked. `target add` and `init` run it after they save the
target, reading the orchestrator fresh. `doctor` always asks fresh, ignoring the marker, and adds an
`orchestrator_version` check: PASS with the version when it is in range, and WARN when it is out of range or unknown,
with the hint to use the orchestrator's bundled copy.

### The warning

The warning follows the existing `sensectl: warning:` prefix and names the target, both versions, and the matched copy:

```text
sensectl: warning: target 'prod' runs SENSE-O 28.1, outside this sensectl's supported range >=26.09, <28.0; the copy
matched to it is at https://sense-o.example.net/StackV-web/cli/sensectl
```

### Tests and docs

The fake orchestrators, `MockOrchestratorServer` in `tests/test_api.py` and `MockOIDCServer` in
`tests/test_keycloak.py`, gain a `/system/version` route, so tests can cover in-range, out-of-range, unknown, and
cached results through the commands of decision 2. Tests that count requests to the orchestrator, or check the last
call to a mocked `http_request` in `tests/test_target.py`, are updated to expect the one version request.
`docs/usage.md` describes the warning and the doctor check, and `CHANGELOG.md` gets an `Unreleased` entry.

## Non-goals

- Refusing a command because of the orchestrator's version (decision 1).
- Checking an orchestrator from commands that make no request to it today (decision 2).
- Reading the orchestrator's `git.*` build metadata.

## Open questions

- Should a user be able to silence the warning, by an environment variable or a target setting? A target setting
  changes the config schema, which is plan-first. The user decides; nothing in decision 1 to 4 waits on it.
- `account add` reads `/system/info` when it discovers Keycloak from a target, so it also calls the orchestrator but was
  not named in decision 2. The user decides whether it joins the list; the default is to leave it out.
- Should `sensectl version --target NAME` report the orchestrator's version next to the supported range? The user
  decides; it can wait, since `doctor` already shows it.

## Amendments

### 2026-12-10

Two refinements of `## Design`, found in review, both to keep decisions 1 and 2:

- `target add` runs the check only when it discovers, since `--no-discover` sends the orchestrator nothing today
  (decision 2).
- `init` that signs in removes the target's version marker instead of checking itself, so login's own check reads the
  orchestrator fresh and the warning prints once (decision 1). `init --no-login` checks fresh itself.

## Closure

Implemented on 2026-12-10 on the `pypi-publishing` branch, with tasks 01 to 03 done. The open questions above stay
with the user and block nothing here. Promoted:

- Decisions 1 to 4 for users: `docs/usage.md` `## Orchestrator version` and `## Checking the setup`, and the
  `CHANGELOG.md` `Unreleased` entry.
- The term: `CONTEXT.md` **Version check**, and the **Write guard** entry now says it comes before any request.
- Decision 1's rejected alternative, refusing the command: the docstring of `version_check.check_orchestrator_version`.
- Decision 2's offline rule for `target add --no-discover`: the comment in `cmd_target_add`.
- The marker invariants (0600, fingerprint, one hour, unknown cached as null): the docstrings of the version marker
  functions in `sensectl/cache.py` and of `check_orchestrator_version`.

## Activity

- 2026-12-10: Opened, with decisions 1 to 4 settled in conversation.
- 2026-12-10: Approved; the open questions block no task.
- 2026-12-10: Tasks 01 to 03 cut.
- 2026-12-10: Tasks 01 to 03 done. Review fixed a crash on an over-long version (now unknown), kept `target add
  --no-discover` offline, made `init` warn once, and added the tests the review named.
- 2026-12-10: Closed as implemented.
