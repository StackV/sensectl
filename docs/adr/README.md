# Architecture Decision Records

An ADR records that a decision was made and why. Most decisions do not need one, as the PR description, underlying code,
and external documentation are enough.

## When to Write

Write an ADR only when all three hold:

1. It is hard to reverse: changing course later costs real work, a migration, or a broken client.
2. It is surprising without context: a reader of the code would wonder why, or would "fix" it.
3. It came from a real trade-off: there were genuine alternatives, and one was picked for specific reasons.

The decisions that usually qualify are the shape of the config and token cache, how the CLI and the orchestrator
agree on what it may call, technology choices that would be costly to replace, boundaries and the explicit refusals that
draw them, deliberate departures from the obvious path, constraints the code cannot show, and rejected alternatives a
reasonable reader would propose again.

A decision that is cheap to reverse or that the code makes obvious needs no ADR. Neither does a rule that one function
enforces (which belongs in a comment on that function), nor a term (which belongs in `CONTEXT.md`).

## Format

Files are numbered in sequence, `NNNN-slug.md`, one above the highest existing number. The title states the decision as
a claim ("The CLI uses only the Python standard library"). The body opens with the context, the decision, and the
reason, often in a single paragraph.

Add sections only when they carry something. `## Considered options` holds an alternative whose rejection is not
obvious. A decision with several moving parts may take sections of its own. Cite other ADRs as `ADR-0001`, and name
modules, functions, and commands in backticks, per `docs/writing-style.md`.

## Changing a decision

An ADR is not rewritten to say something different. A reversal is a new ADR that names the one it replaces, and the old
one gains a `Superseded by ADR-NNNN.` line under its title. Correcting a fact, a function name, or a typo is an ordinary
edit.
