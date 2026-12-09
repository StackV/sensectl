# Standards review

Checks a change against the house rules. The author runs it on their own diff before handing the change off, because
the rules are lookups that need no fresh eyes, and fixes what it finds. Anyone else running it reports instead. The
rules live in the documents below; this file routes each kind of change to them.

## What to check

For each changed file, find every row that matches and apply each rule in the section it names:

| The diff touches                                   | Check against                                                                    |
|----------------------------------------------------|----------------------------------------------------------------------------------|
| Python under `sensectl/`, `build.py`, or `bin/`    | `AGENTS.md` Code Rules: standard library only, Python 3.9, secrets, release.json |
| A user-visible behavior, option, or exit code      | `AGENTS.md` Code Rules: the `CHANGELOG.md` entry; `docs/usage.md` stays true     |
| Any test                                           | `AGENTS.md` Tests                                                                |
| `.github/workflows/`                               | `docs/releasing.md`, and the Python 3.9 job in `docs/pitfalls.md`                |
| Markdown, a docstring, `--help` text, or a comment | `docs/writing-style.md`, ending with its Before you finish section               |

Bugs and pitfalls belong to the [security](security.md) lane, unneeded code to [economy](economy.md), and whether the
tests are enough, along with tests left over from development, to [tests](tests.md). Whether a change to an
agent-facing file reads as meant belongs to [instructions](instructions.md).

## Report

The check is done when every changed file has been matched against the table and every rule in each matching section
applied. Report the rows that applied, what was fixed, and any deliberate deviation with its reason. A reviewer who is
not the author lists each breach as `path:line: rule (source section)`.
