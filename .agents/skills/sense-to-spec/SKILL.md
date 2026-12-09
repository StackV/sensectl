---
name: sense-to-spec
description: Write or amend a sensectl spec at specs/<slug>/spec.md, recording the decisions the user has settled. Use for plan-first work (auth flows, token or secret handling, the config schema, the write guard, or other high-risk work) once the design is worked out in conversation, notes, or a prototype, and before any tasks; or to change a spec's decisions after its tasks exist.
argument-hint: "[spec slug or existing spec path] [notes or prototype paths]"
---

# Design to spec

This procedure records a design the user has worked out. The format is the spec anatomy in
`docs/agents/specs.md`; read it before the first step. When the design is not yet settled, `sense-grill` settles it
first.

## 1. Gather

Collect what has been settled: the conversation, any notes or prototype the user points to, and the effort's existing
`specs/<slug>/` if it has one. Read the code the design touches far enough to cite evidence for the problem and to name
the modules and commands the design changes. Read a closed spec only when tracing history. Use the domain vocabulary
of `CONTEXT.md`.

## 2. Sort decided from open

Sort every point into a decision (settled, with its reason), a non-goal, or an open question. A point the
conversation only leaned toward is an open question, and so is a gap the design never addressed; the spec records the
user's decisions rather than supplying its own. Bring the open questions to the user, and settle or deliberately defer
each one a task would depend on.

## 3. Write

Write `specs/<slug>/spec.md`. The slug is a short kebab-case name with no issue number; list the GitHub issue in the
`issues:` frontmatter when one exists. Number the decisions from 1. Open with the `status` key at `draft`, and set it to
`approved` once the user approves it with no open question blocking a task; otherwise name what blocks under Open
questions. End with `## Activity`, its first entry the date the spec was opened, and add an entry when it is approved.

When the spec already has tasks, record a change under a dated `## Amendments` heading instead, naming the decisions
it changes, so the numbers the tasks cite stay true, and add an `## Activity` entry pointing to it.

The spec is done when every point the user settled appears exactly once, as a numbered decision or a non-goal, every
open question names who decides it, every required section is present, and `python3 specs/check.py <effort dir>` passes.
Hand back its path for the user to review; once they approve it, `sense-to-tasks` breaks it into tasks.
