---
complexity: complex
blocked_by: [1]
resolution: done
---

# Check the orchestrator version in `login`, `whoami`, and `auth token`

## Objective

`login`, `whoami`, and `auth token` run the cached version check from task 01 whenever they resolve a target, including
a target with `kc_check` off, and behave otherwise exactly as before.

## Non-goals

- Changing the issuer check, token handling, or what any of these commands print on stdout.
- `logout`, which calls Keycloak only, and commands that resolve no target.
- `target add`, `init`, and `doctor` (task 03).

## Scope

- `sensectl/commands/auth.py:67`, `:124`, `:140`: in `cmd_auth_login`, `cmd_auth_whoami`, and `cmd_auth_token`, call
  `version_check.check_orchestrator_version` when `target_name` and `target` are set, before `verify_target_keycloak`
  and outside the `kc_check` condition that function applies.
- `tests/test_keycloak.py`: the request counts that include orchestrator requests expect the version request, which
  `MockOIDCServer` serves since task 01.
- `docs/usage.md`: add these commands to the `## Orchestrator version` section's list.

## Acceptance criteria

- Each of `login`, `whoami`, and `auth token` prints the version warning for an out-of-range target and exits as it
  would for an in-range one; `auth token`'s stdout, plain and `--json`, is unchanged by the warning (decisions 1 and 2).
- With `kc_check` off on the target, the version check still runs (decision 2).
- With no target resolved, these commands send no version request.
- The version request carries no `Authorization` header, and no token appears on stderr.

## Verification

```bash
python3 -m unittest discover -s tests -v
python3 specs/check.py specs/orchestrator-version-check
```

Passing output ends with `OK` for the tests, and the spec check prints nothing and exits 0.

## Stop conditions

- Placing the check needs a change to `verify_target_keycloak`, `get_access_token`, or the token cache.
- A Keycloak test fails for a reason other than the added version request.
- Task 01's `check_orchestrator_version` does not fit these commands without changing its signature.

## Activity

- 2026-12-10: Done. `login`, `whoami`, and `auth token` run the version check before `verify_target_keycloak` when a
  target is named by `-t` or `SENSECTL_TARGET`. The new test is in `tests/test_account_auth.py`, where these commands'
  CLI tests live. `MockOIDCServer` records request headers. The usage and changelog entries list the commands. The
  unit tests pass (107, OK).
