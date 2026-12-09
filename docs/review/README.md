# Code review

How a change is reviewed before merge, by an agent or a person. Each lane has its own checklist and reports on its
own, because a change can pass one lane and fail another, and ranking findings across lanes lets one hide another.

| Lane                            | Asks                                                        | Run by         | When                         |
|---------------------------------|-------------------------------------------------------------|----------------|------------------------------|
| [standards](standards.md)       | Does the change follow the house rules?                     | The author     | Every change                 |
| [security](security.md)         | Does it introduce a bug, a regression, or a security risk?  | A fresh reader | Beyond docs and agent files  |
| [economy](economy.md)           | Does it carry code it does not need?                        | A fresh reader | Beyond docs and agent files  |
| [tests](tests.md)               | Would its tests catch what it could break, and only that?   | A fresh reader | Beyond docs and agent files  |
| [spec](spec.md)                 | Does it do what its spec or task asked, and nothing else?   | A fresh reader | A spec or task exists        |
| [instructions](instructions.md) | Does a cold agent read it as meant, each rule said once?    | A fresh reader | An agent-facing file changes |

Standards is a self-check because its rules are lookups the author can make with the diff in hand. The other lanes
look for what the author's own reasoning missed, so a fresh reader runs them: in an agent harness, a subagent or a new
session starting from the checklist rather than from the author's conversation. Security, economy, and tests are
skipped when the range touches only Markdown files, `agents/openai.yaml`, or agent wrappers under `.agents/agents/`,
`.claude/agents/`, and `.codex/agents/`, and instructions runs on the paths [instructions.md](instructions.md) lists.
The `sense-review` skill, where installed, runs every lane that applies.

## Scope

Review the range you were given: `git diff <base>...HEAD`, or `git diff HEAD` plus untracked files for a working tree.
Pre-existing code is out of scope unless the change makes it newly reachable or duplicates it. If there is a spec or
task, read it before the diff; its non-goals and acceptance criteria decide what the change has to carry.

A review is read-only and leaves the working tree exactly as it found it. It reads git history, searches, and runs
focused tests (`python3 -m unittest tests.test_<module> -v`), then reports, and the author fixes.

Each lane's report uses its checklist's template exactly, in a code block per finding, because the requester collects
the lanes side by side.

## Evidence

A finding names what triggers it and what follows, and it has been confirmed by tracing the code path or by running a
test. Anything short of that goes under open questions after the findings, so the author knows what the review did
not settle. A false alarm costs the author more time than a missed nit, so favor precision over coverage.
