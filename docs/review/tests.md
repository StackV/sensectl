# Tests review

Checks that a change's tests cover the behavior it adds, changes, or deletes, with no weak or unneeded tests.

Both questions come from one map between changed behavior and the tests that pin it, so one lane answers both. Bugs
in the code itself belong to the [security](security.md) lane, as do the allowed and denied cases for an
authorization requirement. Unneeded design code belongs to [economy](economy.md), and the house rules for how a test
is written to [standards](standards.md), except tests left over from development, which this lane checks. Read the
[README](README.md) first: it sets the scope, the read-only rule, and the evidence bar.

## What to check

List every behavior the diff adds or changes, including the new outcome when a deleted branch falls through to remaining
code: a branch, an error path and its exit code, a boundary value, a field written to the config or token cache, a line
a user or agent reads on stdout or stderr. Behavior removed outright stays out of the map; check instead that its tests
and fixtures were removed with it. Code that makes no decision, such as a pass-through or a field copy, is not a
behavior of its own. Mark each behavior contract or incidental. A contract behavior is one something outside the unit
depends on: its callers, the spec or task, the command line, a documented rule, or output a user or script reads. An
incidental behavior is how the unit happens to get there when nothing outside relies on it, such as a private field, the
wording of a message nothing parses, or an internal call order that is not an invariant, and needs no test, so list one
only when a test pins it. A behavior only a real Keycloak or orchestrator shows, such as a realm's client settings, goes
under open questions instead of the map.

For each contract behavior, apply a mutation in your head: negate the condition, delete the statement, return the
default. Find the test, in the suite of the unit that owns the behavior (or its command, for a small helper), whose
assertion goes red under that mutation, and run the focused tests to confirm they pass as they stand. A behavior with no
such test is missing. A test that reaches the code but stays green under the mutation is weak, and weak counts as
missing: it asserts only that no exception was thrown, that a mock was called without checking the arguments that carry
the behavior, its own setup, or a value its mock returned.

Then read the map the other way. A test earns its place by catching a broken contract behavior no other test catches.
Look for a test or fixture left behind for deleted behavior; a tautological test, which compares the code with itself or
asserts what it set up; an assertion repeated verbatim across tests; a heavy fixture where a literal input exercises the
same unit; a test that pins a guard which is itself dead code; and a dedicated test for a small helper that the tests of
its command already cover. A test that pins a contract behavior a refactor could silently break stays, even when it
looks redundant.

Also look for tests left over from development: a test that pins an incidental behavior, a name or comment that
narrates how a bug was found instead of stating the rule the code must keep, or an opaque fixture, real-looking
identifier, or bulky payload where a minimal input states the boundary or class of inputs more clearly. A regression
test for a fix stays when it pins the rule the bug broke rather than the steps that reproduced it.

## Report

Start with the map, one row per behavior. An incidental row reads `n/a` under Mutation and in its last column, and
names the test that pins it under Test that goes red:

```
| Behavior (path:line) | Contract / Incidental | Mutation | Test that goes red | Covered / Weak / Missing |
```

Then findings, missing and weak first, ordered by how directly the broken behavior would reach a user or operator,
then remove-or-rewrite findings, each in exactly this form:

```
[M|W|R] path:line: one-line claim        (M = missing, W = weak, R = remove or rewrite)
Behavior: the mutation no test catches; for R, why it earns no place (duplicate, obsolete, incidental, tautological).
Evidence: the tests searched and run.
Test direction: the case to add or assertion to tighten; for R, the deletion or rewrite. One sentence.
```

If every behavior is covered and no test needs removal or rewrite, write `No findings.` under the map. Then add a
Considered and kept section, one line each for a test that looks redundant or development-specific but pins a contract
behavior a refactor could break. Open questions come last.
