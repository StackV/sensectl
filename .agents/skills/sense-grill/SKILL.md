---
name: sense-grill
description: Interview the user to stress-test a plan or design until every decision is settled, before sense-to-spec records it. Use when the user asks to be grilled or wants a design pressure-tested; run it only when invoked by name.
argument-hint: "[plan, design, or topic to grill]"
disable-model-invocation: true
---

# Grill a design

Settles a design by interview so that `sense-to-spec` can record it or the user gains more insight. Read `CONTEXT.md`,
`docs/agents/domain.md`, and the ADRs in `docs/adr/` that touch the topic before the first round. Change no files while
the interview runs.

## 1. Map the decisions

List the decisions the design needs as a tree: each decision branches into the ones that depend on its answer. Look up
every fact the repository, the docs, or tools can answer instead of asking; dispatch a subagent for a wide search. A
lookup that is still running holds back only the questions downstream of it.

The map is done when every branch is named and every fact has been looked up or has a lookup running.

## 2. Ask a round

Ask every question whose prerequisites are settled, in one numbered list. Each question has a bold title, a
recommended answer, and the options considered with the cost of each. A question that depends on one still open waits
for a later round. Use the vocabulary of `CONTEXT.md`, never a synonym on an `_Avoid_` line.

Wait for the answers. The round is done when the user has answered or deferred each question.

## 3. Recompute

Fold the answers into the map: close the settled decisions, add the ones an answer opens, and move the questions it
unblocked into the next round. Flag an answer that contradicts an ADR, naming it, and say when a settled answer looks
like a glossary term or an ADR worth writing, without writing it. Return to step 2 while any question is open.

## 4. Confirm and hand off

Done means no question is open and nothing is silently assumed. Restate the shared understanding as numbered decisions,
each with its reason, and ask the user to confirm it. Once confirmed, offer `sense-to-spec`, handing it that list, the
form the spec anatomy in `docs/agents/specs.md` needs.
