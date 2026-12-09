---
name: sense-review
description: Review a sensectl change before merge along the lanes in docs/review/ (standards, security, economy, tests, spec, instructions), each reported separately. Use instead of code-review in this repo, for a branch, a diff range, or the working tree, and as the final check on a finished task, phase, or spec. Pass lane names to run only those.
argument-hint: "[lanes...] [base ref | working tree] [spec path]"
---

# SENSE review

Runs the lanes defined in `docs/review/README.md`: standards inline, then security, economy, tests, spec, and
instructions by fresh readers in parallel. Read that README before the first step.

## 1. Pin the range

Use the base the user gave. Otherwise review the working tree (`git diff HEAD` plus untracked files) when it has
changes, and `origin/main...HEAD` when it does not. Confirm the range resolves and is non-empty before going further; a
bad ref or an empty diff stops here. Record `git status --porcelain` for step 6.

## 2. Find the spec

Take the path the user gave. Otherwise look for a `specs/<slug>/` whose spec or tasks match the branch name or
the commit messages. If nothing turns up, ask once; "none" means the spec lane is skipped.

## 3. Pick the lanes

Lane names in the arguments choose the lanes. Otherwise run every lane that applies per `docs/review/README.md` and
the trigger paths in `docs/review/instructions.md`.

## 4. Standards, inline

Run `docs/review/standards.md` yourself, on the pinned range. When you wrote the change, fix what you find now, so
the fresh readers see the corrected diff. When you did not, start step 5 first, then record the breaches for the
report while the readers work.

## 5. Fresh readers, in parallel

Start one `sense-reviewer` agent per remaining lane, all at once. Each prompt holds three things and nothing that
restates them: the lane's checklist path (`docs/review/<lane>.md`), the range command from step 1, and the spec path.
Where the harness sets reasoning effort per agent call, start each lane at this effort; elsewhere the agent's own
default applies.

| Lane         | Effort | Why                                                                                   |
|--------------|--------|---------------------------------------------------------------------------------------|
| security     | high   | A miss can be an outage or a hole, and the pitfalls it hunts pass local tests         |
| tests        | high   | Telling a weak test from a covering one is the judgment a lighter pass gets wrong     |
| economy      | medium | The author applies only findings with no behavior risk and dismisses the rest cheaply |
| spec         | medium | The task bounds the work to accounting for each criterion                             |
| instructions | medium | The diff is short prose; the legwork is reading the files around it, not tracing code |

Where the harness has no subagents, run each lane in a new session with that same prompt; a lane run inline by the
author is not a fresh read, so say so in the report.

## 6. Report

Compare `git status --porcelain` with step 1's, and report any change a lane left behind.

Open the report with a header line naming the full head commit and the base:

```
**sense-review** of `<40-character HEAD SHA>` against `<base>`
```

The header stays verbatim when an engineer rewrites the report for a pull request, so the commit it covers can be
matched against the pull request's head.

Then one heading per lane, in the order standards, security, economy, tests, spec, instructions, holding that lane's
report as returned. Keep the lanes apart: ranking findings across them lets one lane hide another. Close with one line
per lane giving its finding count and its worst finding, and a line for every lane skipped and why.

The review is done when every lane is accounted for, as reported or as skipped with a reason.
