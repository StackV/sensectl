---
name: sense-to-tasks
description: Break an approved sensectl spec into tracer-bullet tasks under specs/<slug>/tasks/, each a complete delegation contract with its blocking edges and complexity, agreed with the user before any file is written. Use after sense-to-spec, or to add or re-cut tasks for an existing spec.
argument-hint: "Path to the spec, e.g. specs/<slug>/spec.md"
---

# Spec to tasks

Turns a spec into the task graph that `sense-implement-spec` works. A task is the delegation contract, so its format
is the task anatomy and frontmatter in `docs/agents/specs.md`, `complexity` included. Read that file before the first
step.

## 1. Read the spec

Read the spec in full, with its `research.md` and `plan.md` when they exist. Its numbered decisions and non-goals are
the input, and step 5 accounts for each decision. An open question that would change a task is settled with the user
before going further.

## 2. Establish the change surface

Read the code each decision touches, far enough to name the real files and methods a task's Scope will cite.
Look for a prefactor that would make the change easy, and for the existing pattern each piece should follow. Use the
domain vocabulary of `CONTEXT.md` and respect the ADRs in `docs/adr/` that cover the area.

## 3. Draft tracer bullets

Cut the work into tracer bullets: each task is a narrow but complete path through every layer it needs (the command and
its options, the config or cache, the HTTP or Keycloak call, the docs, the tests), verifiable on its own, and small
enough for one fresh context. A prefactor comes first, as its own task.

A wide refactor, one mechanical change whose blast radius breaks callers across the codebase, cannot land as a vertical
slice. Sequence it as expand–contract instead: add the new form beside the old, migrate callers in batches that each
stay green, then remove the old form in a task blocked by every batch.

Cut a `type: research` task when a question blocks a decision and needs investigation before the work can be
specified. This may block other tasks that depend on its answer.

Give each task its blocking edges, the tasks that must be done before it can start, and its complexity.

## 4. Agree the breakdown

Show the user a numbered list: title, blocked by, complexity, and what the task makes work. Ask whether the
granularity is right, whether each edge is a real dependency, and whether any task should merge or split. Iterate
until the user approves.

## 5. Write the tasks

Write one file per task at `specs/<slug>/tasks/<NN>-<slug>.md`, numbered from `01` with blockers first. Each opens
with frontmatter holding `complexity` and `blocked_by` as plain integers (omit that key when nothing blocks it) and no
`resolution`, then every section the anatomy requires, Stop conditions included, since these tasks go to agents. Scope
cites real files from step 2, acceptance criteria cite the decisions they carry by number, and Verification gives the
exact command with what passing output looks like.

The `tasks/` folder is the index, so the spec gets no task list, only an `## Activity` entry recording the tasks cut.

The tasks are done when every decision lands in exactly one task's acceptance criteria or in a stated non-goal, and
every task has every required section, and `python3 specs/check.py <effort dir>` passes.
