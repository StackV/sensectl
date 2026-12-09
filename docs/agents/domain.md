# Domain docs

The repo has one context: a root `CONTEXT.md` for the domain language, and `docs/adr/` for decisions.

## Before exploring, read these

Read `CONTEXT.md`, and the ADRs in `docs/adr/` that touch the area you are about to work in.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the
term as `CONTEXT.md` defines it, and not a synonym its `_Avoid_` line lists. A concept missing from the glossary means
either you are inventing language the project does not use, so reconsider, or the glossary has a gap worth filling.

## Flag ADR conflicts

If your output contradicts an existing ADR, say so explicitly rather than silently overriding it:

> _Contradicts ADR-0001 (standard library only), but worth reopening because…_

## Writing a glossary entry

A term belongs in `CONTEXT.md` when it is specific to sensectl or SENSE: a general programming concept does not,
however often the code uses it. Each entry is the term in bold, then a definition of one or two sentences saying what
the thing is rather than what it does. Where several words exist for one concept, pick one and list the others on an
`_Avoid_:` line with the reason. Link another term as `[[Term]]`, and point at the ADR or doc that owns the rules
around it. Group entries under the existing subheadings, adding one when a new cluster appears.

ADR conventions, including when one is warranted, are in `docs/adr/README.md`.
