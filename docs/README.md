# Knowledge Map

Each kind of project knowledge has one home. Before writing something down, decide whether it needs writing at all:
would someone reading the code a year from now get it wrong, undo it, or ask why without it? If not, the PR
description may be enough. If so, document it in the proper location.

| Knowledge                                                            | Home                                                           |
|----------------------------------------------------------------------|----------------------------------------------------------------|
| A decision that is hard to reverse, surprising, and a real trade-off | An ADR, per `adr/README.md`                                    |
| A term specific to sensectl or SENSE                                 | `CONTEXT.md` at the repo root, per `agents/domain.md`          |
| How to use the CLI                                                   | `usage.md`, and the command's `--help`                         |
| An invariant one function or module keeps                            | A docstring or comment on that code                            |
| A trap that cost a debugging session                                 | `pitfalls.md`                                                  |
| How to install, build, or test it                                    | The root `README.md`                                           |
| How a release is versioned, cut, and published                       | `releasing.md`                                                 |
| What a release changed, for the people upgrading to it               | `CHANGELOG.md` at the repo root                                |
| How to write or review something                                     | `writing-style.md`, `review/`                                  |
| A rule every agent needs on every task                               | `AGENTS.md`, rarely; the rest of agent tooling is in `agents/` |
| A design and its work breakdown                                      | `specs/<slug>/`, per `agents/specs.md`                         |
| Why a change was made, and what it changed                           | The PR description and commits                                 |
| Deferred work, follow-ups, and open questions                        | A GitHub issue                                                 |

Most decisions fail the ADR test. One the code makes obvious, or one that is cheap to reverse, needs no record beyond
the PR. A rejected alternative is worth keeping only where a reasonable reader would propose it again, and then it goes
in the ADR's considered options or the comment beside the code that rejects it.

Specs are committed under `specs/`. A developer's `.scratch/` is private and gitignored, so nothing tracked cites a path
in it.
