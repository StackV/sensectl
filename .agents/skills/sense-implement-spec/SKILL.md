---
name: sense-implement-spec
description: Implement an approved sensectl spec and its task graph under specs/<slug>/ by dispatching one sense-implementer per frontier task, reviewing and applying each result, and finishing with sense-review. Use when the user asks to implement a spec, an effort, or its tasks. No pushes, no commits, no PRs.
argument-hint: "Path to the spec, e.g. specs/<slug>/spec.md"
---

# Implement a sensectl spec

## 1. Read the graph

Read the spec and every task under `specs/<slug>/tasks/`. The tasks form a graph through their `blocked_by`
frontmatter; the **frontier** is every task that is open (no `resolution`), unblocked, and without a `claimed` key, per
`docs/agents/specs.md`. Confirm each frontier task has the sections a delegated task needs, including
`## Stop conditions`, and a `complexity` key. Fix gaps in the task, with the user if they need a decision, before
dispatching it; a thin task produces a guessing implementer. A missing `complexity` is set by the Complexity rule in
`docs/agents/specs.md` and shown to the user with the other fixes.

If the effort needs shared exploration, do it once in-session, or with a read-only exploring agent. Then save the
notes in the spec's `research.md` so every implementer can read it.

## 2. Work the frontier one task at a time

This is the default, and it is not a compromise. Task N's changes stay uncommitted in the working tree until the
user commits them, so a later task can only build on N if it runs in this same tree.

For each frontier task, first by number:

1. Set its `claimed` frontmatter key to `sense-implementer` and save the file. A claim lasts only for this run, so it
   is never committed.
2. Spawn the `sense-implementer` agent with no isolation and wait for it to finish (in the foreground where supported,
   or asynchronously via reactive wakeup in Antigravity), by the task's `complexity`: `routine` on the
   definition's defaults (Antigravity: `inherit` or `flash`), `complex` on a stronger setting (Claude Code:
   `model: opus`, `effort: medium`; Codex: a higher reasoning effort; Antigravity: `pro` or `inherit`). The prompt is
   the task path plus context pointers (spec, research, tasks it builds on), and nothing that restates them.
3. When it reports back, read its diff with `git diff`. Rerun the task's `## Verification` command yourself — the
   report is a claim, the command is evidence. A `type: research` task produces no diff beyond its own file: accept
   it only once its `## Findings` section exists, and apply nothing from it.
4. If it stopped on a stop condition, or you reject its diff, remove `claimed`, leave the task open, and bring the
   finding to the user. Do not re-dispatch the same task with the stop removed.
5. When accepted, append a dated `## Activity` entry (what changed, the verification result), set its `resolution` to
   `done`, remove `claimed`, and recompute the frontier. The `resolution` belongs on the branch that holds the task's
   code, so it merges with the work.

Pause at a natural boundary so the user can commit if they want to: after a group of related tasks, or before a
task that touches a different module. Report what is uncommitted when you pause.

## 3. Parallelism, only when it pays

Two frontier tasks may run in parallel only if they are independent, touch disjoint files, and both build on
already-committed work.

Spawn `sense-implementer`, by its `complexity` as in step 2, in its own worktree, and pass the base commit
(`git rev-parse HEAD`) in the prompt; the implementer stops if its tree lacks that commit. When the spec is not yet
committed, the worktree has no copy of the task, so give the implementer the task's absolute path in the main
checkout. In Claude Code, spawn with `isolation: "worktree"`; the project settings branch it from `HEAD`. In
Antigravity, spawn with `Workspace: "share"` (or `"branch"`). Elsewhere, create the worktree first with
`git worktree add -b <local-branch> <path> <base>` and name the path in the prompt. Apply each result back with
`git -C <worktree> diff | git apply`, one at a time, verifying in between, then remove the worktree.

Never let two editing agents share a working tree, and never push a temporary branch.

## 4. Finish

When the frontier is empty:

1. Run the full verification: `python3 -m unittest discover -s tests -v`, then `python3 build.py --output-dir
   "$(mktemp -d)"` and that build's `sensectl version`.
2. Promote what passes the test in `docs/README.md` from the spec, its tasks, and the work into its home, so the
   knowledge merges with the code: a decision, a term, an invariant, a pitfall. Write each one in
   the style of `docs/writing-style.md` and confirm every claim against the code you just changed.
3. Run the `sense-review` skill over the working tree with the spec path. Treat security S1 and S2 findings and spec
   M and W findings as new tasks, or fix them directly if they are small; add the tests that tests-lane M and W
   findings name; apply economy findings and tests-lane R findings whose behavior risk is none, and bring the rest to
   the user. Then re-verify.
4. If every task now has a `resolution`, close the effort as Closing an effort in `docs/agents/specs.md` describes:
   `status: implemented`, a `## Closure` naming each promotion, and an `## Activity` entry, so the closure lands in
   the branch's last commit. A task still open, such as an `owner: human` trial after a release, keeps it `approved`.
5. Report to the user: tasks resolved, files changed, each promotion and where it went, whether the effort closed,
   verification commands and results, reviewer verdicts, and everything left uncommitted for them to
   commit.
