---
complexity: routine
blocked_by: [1]
resolution: done
---

# Check the orchestrator version in `target add`, `init`, and `doctor`

## Objective

`target add` and `init` read the orchestrator's version fresh once the target is saved and warn when it is out of
range, and `doctor` reports an `orchestrator_version` check that always asks fresh.

## Non-goals

- `account add`'s Keycloak discovery (spec open question).
- `sensectl version --target` (spec open question).
- Changing any existing doctor check, its exit code rule, or its `--json` shape beyond the added check.

## Scope

- `sensectl/commands/target.py:125`: in `cmd_target_add`, after `save_config` at `:161`, call
  `version_check.check_orchestrator_version` with `fresh=True`.
- `sensectl/commands/init_cmd.py:79`: in `cmd_init`, the same call once `save_config` at `:171` has saved the target.
- `sensectl/commands/doctor.py:328`: in `run_checks`, after `_check_target` (`:155`) reports the target reachable, add
  an `orchestrator_version` result from `version_check.fetch_orchestrator_version` and the comparison in
  `sensectl/__init__.py`, with `CHECK_TIMEOUT`. It reads and writes no marker.
- `tests/test_target.py:228`: the test that mocks `sensectl.commands.target.http_request` and checks its last call
  expects the version request. `tests/test_init_doctor_migrate.py` covers `init` and `doctor` through `MockOIDCServer`,
  which task 01 gave a `/system/version` route.
- `docs/usage.md`: add `target add` and `init` to the `## Orchestrator version` section's list, and the new check to
  `## Checking the setup`.

## Acceptance criteria

- `target add` and `init` print the version warning for an out-of-range orchestrator, save the target, and exit 0;
  they request `/system/version` even when a fresh marker exists (decisions 1 and 2).
- `doctor` reports `orchestrator_version` as PASS with the version when it is in range, and WARN when it is out of
  range or unknown, with a hint naming `<orch_url>/StackV-web/cli/sensectl`; a WARN alone does not change its exit
  code (decisions 2 and 4).
- `doctor` requests `/system/version` even when a fresh marker exists, and leaves the marker as it found it.
- `doctor` skips the check when the target is unreachable, as its other target checks do.

## Verification

```bash
python3 -m unittest discover -s tests -v
python3 specs/check.py specs/orchestrator-version-check
```

Passing output ends with `OK` for the tests, and the spec check prints nothing and exits 0.

## Stop conditions

- `init` saves the target in more than one place, or warns before the target exists, so the call has no single home.
- Adding the doctor check changes the order or text of an existing check that a test pins.
- Task 01's `fetch_orchestrator_version` or `check_orchestrator_version` does not fit without changing its signature.

## Activity

- 2026-12-10: Done. `target add` and `init` check fresh once the target is saved, and `doctor` adds the
  `orchestrator_version` check. Review changed two things to keep decisions 1 and 2. `target add --no-discover` stays
  offline. `init` that signs in drops the target's marker, so login's own check asks fresh and warns once. The unit
  tests pass (111, OK).
