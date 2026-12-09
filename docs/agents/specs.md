# Specs and tasks

Specs and their work breakdowns are committed Markdown under `specs/` at the repository root. A spec is the shared
record of a design, and a task is the unit of delegable work. GitHub issues are the team's tracker; a spec links to its
issues and an issue links to its spec.

## Layout

One effort is one directory, `specs/<slug>/`, in the Spec Kit layout without its templates:

```text
specs/
  drop-config-migrate/
    spec.md          entry point, required
    plan.md          optional
    research.md      optional
    tasks/
      01-remove-the-migrate-command.md
      02-retire-the-legacy-paths.md
```

- The slug is plain kebab-case and is never renamed, so links from issues and PRs keep working. Link GitHub issues
  through the spec's `issues:` frontmatter list, added whenever an issue exists, and do not put a number in the slug.
- Every effort opens on a `spec.md`, which may be a short draft. Standalone research, triage notes, and reviews with no
  spec stay in `.scratch/` or become a GitHub issue.
- `research.md` holds research behind the spec, when it is worth keeping.
- `plan.md` holds the spec's `## Design` when that section passes about 100 lines, or when the spec is reviewed before
  the design exists. Otherwise the design stays in `spec.md`, beside the decisions it implements.
- A task is one file, `tasks/NN-<slug>.md`, numbered from `01`. Never write a single combined tasks file, and keep no
  `## Tickets` index in the spec: the `tasks/` folder is the index.
- A spec or task ends with `## Activity`, its history: one dated bullet per event, oldest first, a line or two each
  (`- 2026-12-07: Tasks 01 to 03 done in #12.`). Record what happened and link the commit, PR, or issue; how the
  work was done belongs in the PR. A spec opens on its title and `## Problem`, with no progress line between them.

`.scratch/` is gitignored private scratch: workshop scripts and results, reviews of other people's PRs, notes,
transcripts, and drafts of GitHub issues or future specs (see Where an effort lives). No tracked file (a doc,
docstring, a comment, a commit message) cites a `.scratch/` path, whereas a tracked file may cite a
`specs/` path.

## Where an effort lives

An effort starts in `.scratch/<slug>/` while its author is the only reader. It moves to `specs/<slug>/` once someone
else needs to read it: when work starts on a branch, or when the team should review the design first. Only `spec.md`,
`research.md`, `plan.md`, and the tasks move; working material stays in `.scratch/`. Once in `specs/`, an effort stays
there and closes in place, even when withdrawn. Research, reviews, and notes that never become an effort stay in
`.scratch/` or become a GitHub issue.

On the branch, commit the spec with or before the first code commit, put each task's `resolution` and `## Activity`
entry in the commit that holds its work, and close the effort in the branch's last commit, so it reaches `main` in one
pull request. A design for review before any code goes in a spec-only pull request.

A spec describing a security weakness not yet fixed stays in `.scratch/` or a private GitHub security advisory until
the fix is ready, and moves into `specs/` in the commit that carries the fix, since a pushed branch stays in every clone
that fetched it.

## Frontmatter

Metadata is YAML frontmatter at the top of `spec.md` and of each task. Keys are flat, and a value is a scalar or a list
of integers. `specs/check.py` enforces this table in CI and owns the detailed rules, so run it rather than restating
them. `python3 specs/check.py .scratch/<slug>` checks a draft that has not moved into `specs/` yet.

| File      | Key          | Values                                       | Required                    |
|-----------|--------------|----------------------------------------------|-----------------------------|
| `spec.md` | `status`     | `draft`, `approved`, or a closed status      | yes                         |
| `spec.md` | `issues`     | list of GitHub issue numbers                 | no                          |
| task      | `type`       | `task`, `research`                           | no; `task` when absent      |
| task      | `complexity` | `routine`, `complex`                         | open, unless `owner: human` |
| task      | `blocked_by` | list of task numbers, unpadded               | no                          |
| task      | `owner`      | `human`                                      | no                          |
| task      | `resolution` | `done`, `wontfix`, `superseded`, `duplicate` | absent until closed         |
| task      | `claimed`    | who holds it                                 | never committed             |

A spec is closed once its status is `implemented`, `deferred`, or `withdrawn`, the terminal states of a Kubernetes
KEP. It has no in-progress status; progress shows in its tasks and its `## Activity`.

A task has no triage state. A task is written only when it is ready for work, so anything untriaged is an open question
in the spec or a GitHub issue. `owner: human` marks a task an agent must not take; without it an agent may.

A task with no `resolution` is open. Do not write `resolution: open` or `resolution: in-progress`. Put nuance in
`## Activity`.

## Spec anatomy

A spec is the shared record of a design: what is wrong, what was decided, and what is out of scope. How its author
reached those decisions is up to them. It opens with the title, then:

| Section             | Required               | Holds                                                                         |
|---------------------|------------------------|-------------------------------------------------------------------------------|
| `## Problem`        | yes                    | What is wrong or missing and who it affects, with evidence: classes, commits. |
| `## Decisions`      | yes                    | Numbered settled decisions, each with its reason.                             |
| `## Design`         | when decisions need it | How the decisions land, cut by area, naming the classes and endpoints.        |
| `## Non-goals`      | yes                    | What is excluded, so tasks inherit the boundary.                              |
| `## Open questions` | until resolved         | Each one with who decides it, or why it can wait.                             |
| `## Closure`        | once closed            | How it closed and where promoted knowledge went.                              |
| `## Activity`       | yes, last              | Dated events: opened, approved, amended, tasks cut, work merged, closed.      |

Tasks and reviews cite decisions by number ("decision 5"), so a decision keeps its number. A change after the tasks
exist goes under a dated `## Amendments` heading at the end, naming the decisions it changes. Relate one effort to
another with a link in the body, not a header line.

## Task anatomy

A task is the unit of delegable work, and its body is the delegation contract. Any agent, in any harness and with or
without a delegation mechanism, should be able to open one file and start work without further briefing. Keep the
contract here rather than restating it in `AGENTS.md` or in a prompt.

| Section                  | Required        | Holds                                                                    |
|--------------------------|-----------------|--------------------------------------------------------------------------|
| `## Objective`           | yes             | The behavior to be true when this is done. One or two sentences.         |
| `## Non-goals`           | yes             | What is explicitly out of scope, so scope creep is a contract violation. |
| `## Scope`               | yes             | The change surface, as `path` or `path:line` evidence. Name real files.  |
| `## Acceptance criteria` | yes             | Checkable statements, not intentions.                                    |
| `## Verification`        | yes             | The exact command to run, and what its passing output looks like.        |
| `## Stop conditions`     | when delegating | What ends the work and returns it to the requester unfinished.           |
| `## Findings`            | research only   | The answer to the question, written before the task is resolved.         |
| `## Activity`            | once work runs  | Dated events: work done or stopped, the verification result, resolution. |

`## Scope` may be folded into `## Objective` for a genuinely small task, but the file:line evidence itself is not
optional: a task that names no real code is a request, not a contract.

Add `## Stop conditions` whenever the work will be carried out in a context that cannot ask you a question. Typical
stops: the change needs a product or architecture decision, the surface materially exceeds `## Scope`, a config schema
or security implication appears that the task did not anticipate, or existing code contradicts the task's premise. The
correct response to a stop is to report and hand back, never to redesign.

### Type

`type: task` changes the tree. `type: research` answers a question that blocks a decision, and changes no production
code, tests, docs, or config in the tree. A prototype is research that may write throwaway code. Its scripts and results
go in `.scratch/<slug>/`, and its deliverable is a `## Findings` section in the task.

### Complexity

A task bound for an agent carries `complexity`. It is `complex` when the work touches auth flows, token or secret
handling, the config schema, or the write guard, or is otherwise high-risk (the classes `AGENTS.md` routes to plan
first), or when its stop conditions leave real design judgment to the implementer, and `routine` otherwise. Whoever
writes the task sets it, since they know the risk best; the dispatcher reads it to choose the implementer's model. The
value names the work, never a model, so the task reads the same in any harness.

### Dependencies and claims

List dependencies in `blocked_by` as plain integers (`blocked_by: [1, 3]`). A task is unblocked when all its blockers
have `resolution: done`. If a blocker closes with any other resolution, send the dependent task back to the spec's
author.

The frontier consists of open, unblocked tasks without a `claimed` key, ordered by task number. Set `claimed: <who>`
before starting work and remove it when the run ends, because a claim lasts only while an implementer works. Never
commit it.

## Effort lifecycle

The `sense-board-sweep` skill runs this section over `specs/`.

### What leaves the spec

A spec records how a change was reached. Once it merges, the code, the commits, and the PR description record what
changed. Anything a future reader needs has to reach its home before the effort closes, in the same branch as the code
so the two merge together. `docs/README.md` gives the test for what qualifies and the home for each kind of
knowledge.

Fixed review findings, task mechanics, and verification logs need no new home.

### Closing an effort

An effort closes in place, in the last commit of the branch that resolves its last open task, so the closure reaches
`main` in the same pull request as the work, as a version bump does. Set the terminal `status`, add a short
`## Closure` section to `spec.md`, and add an `## Activity` entry. Nothing moves to an archive, so every link to the
path stays valid. The closure gives the date, the branch (the merge commit records it) or the issue number, and one
line per promoted item naming where it went
(`Decision 4: docs/adr/0001-standard-library-only.md`).

- `implemented`: every task has a `resolution`, and the branch carries the rest of the work.
- `deferred`: the remaining work moved to a GitHub issue. The agent drafts the issue in `.scratch/<slug>/`, the
  operator files it by hand, and the closure records the number. Open tasks stay open, so whoever takes up the issue
  inherits their contracts.
- `withdrawn`: the effort is no longer wanted. Each open task gets `resolution: wontfix` with the reason in
  `## Activity`, and the closure says why.

`specs/check.py` rejects `implemented` or `withdrawn` while a task has no `resolution`. Promote what passes the test
above first, and replace any tracked-file mention of a path that is going away.

A task that waits on an outside event, such as a trial after a release, keeps its effort open: the effort reaches `main`
as `approved` and closes on a later branch. `sense-board-sweep` catches efforts whose work merged without a closure;
`git merge-base --is-ancestor <commit> origin/main` settles whether it did.

### Stale efforts

An open effort is stale when 30 days pass with no commit and no working-tree change touching its directory. An
effort lives on the branch that carries its work, so the sweep reads every branch and judges each effort by its newest
version. Stale efforts are reviewed when the operator asks: the agent lists each one with its open tasks, its last
change, and a recommendation. The operator keeps it, with a dated line in the spec's `## Activity` saying what
it waits on, defers it, or withdraws it.

### Reading a closed spec

A closed spec records why a change was made, as of its merge. The code and `docs/` are the current truth. Read a closed
spec only when tracing history; its `## Closure` names where lasting knowledge went. There is no `superseded_by` key, so
a later spec that replaces one links to it in its body.
