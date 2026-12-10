---
complexity: complex
resolution: done
---

# Check the orchestrator version in `api`

## Objective

`sensectl api` learns the target's SENSE-O version from `/system/version`, at most once an hour per target, and prints
one stderr warning when it falls outside `supported_sense_o`, while the request runs as before. The comparison, the
request, and the version marker built here are what tasks 02 and 03 call.

## Non-goals

- Any command other than `api`; tasks 02 and 03 wire the rest.
- The `doctor` check (task 03).
- Refusing the command, or a way to silence the warning (spec non-goals and open questions).

## Scope

- `sensectl/__init__.py:30`: beside `validate_supported_sense_o`, add the function that says whether a version string
  is inside a range string, as the spec's "Comparing versions" describes, returning unknown for a version that is not
  dotted integers.
- `sensectl/cache.py:115` and `:301`: a version marker at `<cache_dir>/version-check/<target>.json` following the
  Keycloak check marker pattern (`kc_check_path`, `is_kc_check_valid`, `save_kc_check`), keyed by the target's
  `config_fingerprint` and `KC_CHECK_TTL_SECONDS`, and holding the version or null. `delete_target_caches` removes it.
- A new module `sensectl/version_check.py` holding `fetch_orchestrator_version(target)`, which returns the version or
  None, and `check_orchestrator_version(cache_dir, target_name, target, *, fresh=False)`, which reads or refreshes the
  marker and writes the warning. The request goes through `http_client.resolve_api_url` and `http_request` with a 10
  second timeout, no `Authorization` header, and the target's `insecure_tls`; any `SensectlError` from it is unknown.
- `sensectl/commands/api.py:190`: call the check after `guard_write` and before the account branch, so it runs for
  `--anon` too and before `verify_target_keycloak` at `:213`.
- `tests/test_api.py:57`: `MockOrchestratorServer` serves `/StackV-web/restapi/system/version` from a settable
  version (404 when unset). Update the request counts at `:255`, `:266`, and `:320` to expect the version request.
  `MockOIDCServer` at `tests/test_keycloak.py:90` gains the same route, for tasks 02 and 03.
- `docs/usage.md`: a new `## Orchestrator version` section after `## Writes` describing the warning, the hour's cache,
  the quiet unknown case, and that `api` runs it. `CHANGELOG.md`: an `Unreleased` entry.

## Acceptance criteria

- An out-of-range version prints exactly one line on stderr in the spec's warning format, naming the target, the
  version, `SUPPORTED_SENSE_O`, and `<orch_url>/StackV-web/cli/sensectl`; stdout and the exit code match an in-range
  run (decision 1).
- `api` with an account and with `--anon` both run the check; a write refused by the write guard (exit 4) sends no
  request at all, the version request included (decision 2 for `api`).
- A second `api` call within the hour sends no version request; a cached out-of-range result still warns; a marker
  older than an hour, or written before the target's URL changed, is ignored; `target remove` deletes it (decision 3).
- An orchestrator that answers 404, non-JSON, a JSON value that is not an object, a missing `version`, or a version
  like `1.0-SNAPSHOT` produces no output and a cached null, and the next call within the hour sends no version
  request (decision 4).
- The version request carries no `Authorization` header in any test, and `26.9` against `>=26.09, <28.0` counts as in
  range while `28.0` does not.
- The marker file is mode 0600 and holds no token.

## Verification

```bash
python3 -m unittest discover -s tests -v
python3 specs/check.py specs/orchestrator-version-check
```

Passing output ends with `OK` for the tests, and the spec check prints nothing and exits 0.

## Stop conditions

- The check cannot run after `guard_write` without moving the write guard, or a test shows a refused write making any
  request.
- The marker would need a config schema change, or anything beyond the target's name and fingerprint to key it.
- A test outside `tests/test_api.py` fails because of the new request and fixing it needs more than updating an
  expected request count.

## Activity

- 2026-12-10: Done. Added `version_in_range`, the version marker in `cache.py`, `sensectl/version_check.py`, the call
  in `api` after the write guard, the `/system/version` route on both fake orchestrators, and the usage and changelog
  entries. Tests that used `/system/version` as an echo path now use `/service`. The unit tests pass (106, OK).
