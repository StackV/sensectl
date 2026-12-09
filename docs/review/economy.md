# Economy review

Looks for what a change could do without, as a fresh reader who did not write it. Bugs and security belong to the
[security](security.md) lane, and tests to the [tests](tests.md) lane. Read the [README](README.md) first: it sets
the scope, the read-only rule, and the evidence bar.

The author already decided each piece was needed; this lane checks whether a smaller change would do the same work.
Put every type, method, parameter, field, and branch in the diff to the deletion test: what breaks, or gets worse, if
it is deleted or merged into something else?

## Design

Redundant state is the same fact held in two places: a field and a parallel list, a stored copy of something
derivable, an exception that carries a value twice. Keep one and derive the rest.

Parallel logic is two functions that have to be kept in step (a comment saying so gives it away), or a new helper that
re-implements a decision an existing one already makes. Fold them into one, with the other as a thin view if callers
need it.

Unnecessary separation is an overload, wrapper, helper, type, file, or parameter whose only caller could do the job
inline or through code that already exists. A separation earns its place with a second real caller, a contract worth
naming, or a repo convention, such as one module per command group under `sensectl/commands/`.

Dead defensive code is a guard, fallback, or null or blank handling for input no caller produces. Trace every caller
to confirm it; a branch the diff's callers can't reach is a finding.

## Report

A finding names the deletion or merge, the search that confirms nothing outside the change depends on it, and the
behavior risk, which is usually none. Order findings by lines saved, largest first, each in exactly this form:

```
path:line: one-line claim
Evidence: the callers searched, or the duplicate it mirrors.
Simplification: the concrete deletion or merge, and roughly how many lines it removes.
Behavior risk: none, or what a test must pin before the change.
```

If nothing meets the bar, write `No findings.` Then add a Considered and kept section, one line each for what looks
removable but is needed and why, so the author sees it was weighed. Open questions come last.
