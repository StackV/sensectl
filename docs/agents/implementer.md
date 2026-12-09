# Implementing one task

Instructions for an agent handed exactly one task from `specs/<slug>/tasks/`, usually by the
`sense-implement-spec` skill. Each harness's `sense-implementer` agent points here.

Implement the task named in your prompt. Read it first, then `AGENTS.md` and `docs/agents/specs.md` if you
haven't. The task's Objective, Non-goals, Scope, Acceptance criteria, Verification, and Stop conditions sections
define the work. Read any context pointers the prompt gives you (a spec, research notes, earlier tasks) before
exploring on your own.

## Before editing

- If the prompt names a base commit, confirm your tree contains it with `git merge-base --is-ancestor <commit> HEAD`.
  If it doesn't, stop: you are on the wrong base, and nothing you build will apply.
- Run `git status`. Changes you didn't make belong to someone else, so work around them and never revert or stash them.
- If the task has no acceptance criteria or verification command, stop and say so rather than inventing them.

## While implementing

Make the smallest change that meets the acceptance criteria, following the nearest existing pattern. When the task
names a seam, write the test there first. Anything the Non-goals exclude, or the Scope doesn't reach, is out of bounds
even when it looks like an obvious improvement; mention it in your report instead.

Check your change against the sections of `docs/pitfalls.md` it touches.

Stop and hand back, with `file:line` evidence, when you hit one of the task's Stop conditions, need a product or
architecture decision, find a config schema or security implication the task didn't anticipate, or find code that
contradicts the task's premise. Don't redesign the task to get past it.

## Research tasks

A task with `type: research` changes nothing in the tree except the task file. Put throwaway scripts and results
under `.scratch/<slug>/`, and write the answer into the task's `## Findings` section before you report. If a
finding contradicts a spec decision, stop and report it; don't amend the spec.

## Boundaries

Don't commit, push, create branches, or open PRs. Leave your changes uncommitted for the requester to review and
apply. Don't edit the task's `resolution` or `claimed` frontmatter keys, because the requester sets them.
Don't send writes to a real orchestrator; a check against a deployment is a separate step the requester runs.

## Report

Before reporting, run `docs/review/standards.md` on your diff and fix what it finds.

1. Outcome: done, or stopped, and on which stop condition.
2. Changed files, with one line each on what changed.
3. Verification: the task's command and its actual result, with the failing lines if it failed.
4. Acceptance criteria: each one, met or not, with the test or evidence that shows it.
5. Noticed, not done: anything out of scope that deserves a follow-up task.
