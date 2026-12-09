# Security review

Looks for bugs, regressions, and security risk in a change, as a fresh reader who did not write it. Judge the code as
written rather than as intended, and don't soften a finding because the intent is clear. Style belongs to the
[standards](standards.md) lane, code the change does not need to [economy](economy.md), and whether its tests would
catch a regression to [tests](tests.md). Read the [README](README.md) first: it sets the scope, the read-only rule, and
the evidence bar.

## What to check

Check the diff against every section of [pitfalls.md](../pitfalls.md) that applies. That file holds the mistakes that
pass local tests, then fail in CI, on another platform, or against a real deployment.

The CLI holds credentials for people and bots, so trace every path a secret or token takes through the diff. It may
reach the 0600 config file, the 0600 token cache, an HTTP request to the account's own Keycloak, and (for a token) the
`Authorization` header of a request to the account's target, and nowhere else: not process arguments, an error message,
a log line, stdout, or a request to another origin. Confirm that the write guard still refuses before any Keycloak
check or token request, that a request path cannot leave the target's origin, and that the issuer check still runs
before a token goes to a target.

## Report

Findings first, most severe first, each in this form:

```
[S1|S2|S3] path:line: one-line claim
Trigger → failure: the concrete input or state, and what goes wrong.
Verified by: the code path traced or the command run.
Fix direction: one sentence, not a patch.
```

S1 is a leaked credential, a write that bypasses the guard, or a token sent to an origin that should not see it. S2 is
wrong behavior a user or agent will hit. S3 is a real but narrow correctness risk. If nothing meets the bar, write
`No findings.` Then list open questions and what the review could not verify, such as behavior only a real Keycloak
shows. End with an `Applied:` line naming each `pitfalls.md` section you checked the diff against.
