---
name: sense-board-sweep
description: Close sensectl efforts under specs/ whose work merged without a closure, and review stale ones, following the effort lifecycle in docs/agents/specs.md. Use when asked to close or clean up efforts, or to sweep specs for stale work.
argument-hint: "[effort ...]"
---

# SENSE spec sweep

Runs the Effort lifecycle section of `docs/agents/specs.md` over the efforts named in the arguments, or over every
open effort under `specs/` when none are named. An effort normally closes in its branch's last commit; the sweep
handles the ones that did not, and the stale ones. Read that section and `docs/README.md` before the first step; they
hold the rules, and this file holds the order of work. Everything here stays uncommitted, and GitHub issues are
drafted for the operator to file.

## 1. Survey

Run `git fetch --prune origin`, then `python3 .agents/skills/sense-board-sweep/survey.py --branches [effort ...]`. It
reads every local and origin branch and prints, for each open effort, the branch holding its newest version, any
branches holding a different one, the days since a commit last touched `specs/<slug>/` there (stale at 30), its open
tasks, its spec's `status`, and every commit and issue its files cite, with whether each commit is on `origin/main`. An
effort is open until its spec has a closed status on that branch. Run it once more without `--branches` to catch
efforts that exist only as uncommitted files in this checkout. The survey is done when every effort in scope has a
block.

## 2. Verify

The survey is a lead, not a verdict: tasks go unresolved when their work lands, and a spec's `status` can lag its
tasks. Age counts any commit under the effort's directory, so a mass rename or reformat resets it. For each effort that
might close, read its spec and open tasks and settle each one against `origin/main` and the code. An open task whose
work is on `main` is done. A cited commit that is not on `main` is unmerged work, whatever `status` says. An effort
whose newest version is on a feature branch is in flight, and closes in that branch's PR rather than in the sweep. An
effort with recent changes or work in flight is live, and leaves the sweep here.

When many efforts are in scope, read-only agents can each verify a few efforts in parallel and return facts with
commit and file evidence. Their findings are leads too; confirm each before it reaches a recommendation.

This step is done when every remaining effort has one candidate outcome (implemented, deferred, withdrawn, or keep)
resting on a commit, a file, or an issue you checked yourself.

## 3. Find promotions

For each effort that would close, list what passes the test in `docs/README.md` and is not already in a tracked file:
a decision, a term, an invariant, a pitfall. Write each one into its home, in the house style of
`docs/writing-style.md`, only after confirming every claim in it against the code. Propose a GitHub issue only for work
that is clearly live and wanted; the operator may prefer to keep deferred work as a draft spec.

The step is done when each closing effort names its promotions, or says nothing needed promoting.

## 4. Present

Show the operator one batch: per effort, the evidence, the recommended outcome, and the promotions. Keep a batch small
enough that each effort gets a real decision, about fifteen at most, and split a larger set into batches. Wait for a
decision on every effort; the operator's choice replaces your recommendation.

## 5. Apply

Carry out each decision as the lifecycle section describes:

- Each task closed by the sweep gets its `resolution` key and a dated `## Activity` entry naming the commit, issue,
  or reason.
- A kept effort gets a dated line in its spec's `## Activity` saying what it waits on.
- A closing effort closes in place, per Closing an effort; for `deferred`, the closure records the issue number once
  the operator reports it.
- Replace every tracked-file mention of a path that is going away, found with `git grep -n` on that path, and check
  the other efforts and any agent memory.

## 6. Check

Run `docs/review/standards.md` on every tracked file the sweep touched and fix what it finds, then run
`python3 specs/check.py` and the tests of any code it touched. Rerun the survey. The sweep is done when no closed
effort appears in it, the checker passes, and no tracked file cites a path that no longer exists.

## 7. Report

Report each outcome group with its efforts, the promotions and where they went, the issues the operator still has to
file, and the uncommitted files.
