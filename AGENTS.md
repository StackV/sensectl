# AGENTS.md

This file provides guidance to AI agents when working with code in this repository.

## Project Overview

`sensectl` is the command-line client for the SENSE Orchestrator (SENSE-O) REST API: Keycloak sign-in, named targets
and accounts, and REST calls with a write guard. Every orchestrator bundles a pinned release and serves it at
`/StackV-web/cli/`. The orchestrator itself lives in the StackV repository.

## Commands

```bash
python3 -m unittest discover -s tests -v    # the CLI's tests
python3 build.py                            # dist/sensectl (zipapp) and dist/SHA256SUMS
bin/sensectl --help                         # run from the checkout
python3 specs/check.py                      # spec and task frontmatter
```

To call a deployed orchestrator while working here, use `bin/sensectl` as `docs/usage.md` describes. Writes are refused
unless the target allows them; pass `--allow-write` only after the user approves that specific write.

## Code Rules

The package uses the Python standard library only and must run on Python 3.9. Every module starts with
`from __future__ import annotations`, and no code uses syntax or modules newer than 3.9 (`match`, `X | Y` outside an
annotation, `tomllib`). `pyproject.toml` declares no dependencies; adding one is a design decision, not a fix.

A password, client secret, or token never appears in process arguments, log lines, or output. `auth token` is the only
command that prints a token.

`sensectl/release.json` is the only place the version and the supported orchestrator range live. A change users will
notice gets a `CHANGELOG.md` entry under `Unreleased`. Releasing is in `docs/releasing.md`.

## Tests

Tests are unit tests: one module or boundary, with the orchestrator and Keycloak played by the local HTTP server in
`tests/support.py` and its callers. A small helper is tested through the command that uses it. Every committed test pins
a rule the code must keep. A test written to investigate a case during development is deleted, or rewritten to pin the
rule that case showed, before handing back.

## Agent Collaboration

These rules describe intent, not any particular agent framework. They hold whether you are a lone agent with no
delegation at all, or one role in a supervised pool. How the skills and agent definitions are laid out across
harnesses is in `docs/agents/README.md`.

| Task                                                                        | Route                                                   |
|-----------------------------------------------------------------------------|---------------------------------------------------------|
| Small, local, established pattern                                           | Do it directly                                          |
| Unclear but bounded                                                         | Establish the change surface first, then implement      |
| Auth flows, token or secret handling, the config schema, or the write guard | Plan first, get explicit approval, then implement fresh |
| Approved phased plan                                                        | Implement only the current phase                        |

Plan-first work runs through skills: `sense-to-spec`, then `sense-to-tasks`, then `sense-implement-spec` in a new
session, and `sense-review` before merge. The plan is the spec and its tasks under `specs/`, which any agent in any
harness can read, so plan in those files rather than in a harness's plan mode. A task file is the delegation contract;
its format is in `docs/agents/specs.md`. Do not restate a handoff contract in a prompt; write the task and point at it.

Delegation is optional in every row. Delegate when a separate context genuinely reduces risk or avoids re-deriving work,
never by default.

A separate worktree is for orchestrating several editing agents or for sensitive work such as the plan-first row above;
a doc fix or a small adjustment can work directly in checkout. Never let two editing agents share a worktree.
Parallel read-only work is safe; parallel edits need one isolated worktree per agent on its own local branch,
applied back one at a time and reviewed before cleanup. Never push a temporary branch.

Leave commits to the user unless they ask for one. Work done in a worktree comes back as uncommitted changes applied
over the checkout, after which the worktree and its branch are removed.

When a user approves a phased plan, implement only the current phase, then stop and report the behavior changed, files
modified, verification commands and outcomes, and remaining risks. Do not begin the next phase without explicit
approval.

## Writing

Before writing or editing docs, docstrings, or code comments, read `docs/writing-style.md`. Which file a piece of
knowledge belongs in is decided by `docs/README.md`.
