# Spec review

Checks that a change does what its spec or task asked, and nothing else, as a fresh reader who did not write it. A
change that correctly does the wrong thing passes every other lane, so this one judges the change against the
document rather than against the code around it. Read the [README](README.md) first: it sets the scope, the read-only
rule, and the evidence bar.

## What to check

Read the spec or task in full before the diff. A task's Objective, Non-goals, and Acceptance criteria are the
contract (see `docs/agents/specs.md`); a spec's numbered decisions play the same part when there is no task.

Account for every acceptance criterion or decision: met, partial, or missing. Met means a test exercises the criterion
and asserts the outcome it names, such as the exit code, the stored config, or the message. A test that asserts only
that no exception was thrown or that a mock was called makes the row partial, and so does a test that claims a
criterion it does not exercise. A criterion no unit test can reach, such as a doc, a workflow, or behavior only a real
Keycloak shows, is met by `file:line` evidence with the reason in the row.

Run the task's `## Verification` commands and the tests the accounting cites, and compare the output with what the
task says passing looks like. A command that fails, or that passes without running a cited test, makes the criteria
it covers partial. A command that needs a real deployment goes under open questions.

Then read the diff for behavior nobody asked for. Anything a Non-goal excludes is a finding however small, and so is a
new command, option, config field, or user-visible change the document does not mention. Supporting code the
requirements need, such as a helper or a test fixture, is not scope creep.

Last, look for requirements that appear implemented but are implemented wrong: the right command with the wrong
exit code, the right check in the wrong order, the behavior the spec described for a different case.

## Report

Start with the accounting, one row per criterion:

```
| Criterion (quoted, shortened) | Met / Partial / Missing | Test method, or file:line and why no test reaches it |
```

Then findings, each in exactly this form:

```
[M|C|W] path:line: one-line claim        (M = missing or partial, C = creep, W = wrong)
Spec: the line it violates or exceeds, quoted.
Evidence: what the diff does instead.
```

If every criterion is met and nothing else turned up, write `No findings.` under the table. Open questions come last,
including any requirement too vague to check.
