# Instructions review

Checks that a change to a file agents follow still tells a cold reader what to do, says each rule once, and carries
nothing the reader will not act on. Prose style belongs to the [standards](standards.md) lane, through
`docs/writing-style.md`. Read the [README](README.md) first: it sets the scope, the read-only rule, and the evidence
bar.

The lane runs when the range touches `AGENTS.md`, `docs/README.md`, `docs/agents/`, `docs/review/`,
`docs/writing-style.md`, `docs/pitfalls.md`, `docs/releasing.md`, Markdown files or `agents/openai.yaml` under
`.agents/skills/`, or an agent wrapper under `.agents/agents/`, `.claude/agents/`, or `.codex/agents/`. Review the
changed files under those paths and leave the rest of the range to the other lanes.

## What to check

Read each changed file whole, along with the files it points to and the files that point to it.

Read each changed instruction as a cold agent would, literally and with only that file and the files it points to in
context. If two careful readings lead to different actions, it is unclear: a pronoun or "that rule" with no single
antecedent, or a term used in two senses. If the intended reader cannot verify compliance from what it can observe, it
is unclear too, such as a fresh-reader checklist keyed on how the author wrote the change. If the agent would act the
same with the sentence deleted, it is a no-op: it repeats another sentence, the agent's default behavior, or what the
environment already shows (such as a command readable from `pyproject.toml` or `--help`, with no gotcha attached). Flag
one only when the deletion clearly changes nothing.

Check consistency. Within a file, the intro's scope matches the checklist, a definition matches every later use, and a
template matches the prose that describes it. Across files, each rule has one owner, per `docs/README.md` and
`docs/agents/README.md`, and other files link to it rather than restate it. Turning a rule into the signs a reviewer
checks is not a restatement; repeating its wording is. Two files that tell an agent to check or do the same thing
conflict even when they agree, because overlap yields duplicate findings or diverging steps. A routing line ("X belongs
to the Y lane") is matched by the file it names.

When a diff rewrites, reorganizes, or deletes text, compare old and new. If a rule from the old text disappears without
moving to its owner or a stated removal in the commit, spec, or task, flag it as dropped so the author can confirm
the removal was meant.

Check what the agent will copy or run. A template in a code block is reproduced as written, so each field fits on one
line. A command names its working directory whenever it runs outside the repo root, and its paths and
flags match the repo; verify by reading, never by running a command that writes. A procedure, and any step where an
agent could stop early, ends on a condition the agent can check.

Weigh the load. `AGENTS.md`, skill descriptions, and agent wrapper descriptions load on every task, so they hold only
repo-wide conventions (per `docs/agents/README.md`) and pointers whose wording states when to load the target;
task-specific procedures sit behind those pointers. In always-loaded files, skills, and checklists, flag background,
history, or rationale that does not help the agent judge an unlisted case, and flag a prohibition when stating the
positive action would be clearer. Shared engineering references, such as `docs/pitfalls.md` and
`docs/writing-style.md`, may keep failure stories and explicit guardrails.

## Report

Findings first, unclear, conflict, and dropped before execution and load, each in exactly this form:

```
[U|C|D|E|L] path:line: one-line claim        (U = unclear, C = conflict, D = dropped, E = execution, L = load)
Reading: what a cold agent does with the text as written; for C or D, the line it collides with or lost.
Evidence: the files and lines read.
Edit direction: the rewrite, the move, or the deletion. One sentence.
```

A no-op is an L finding. If nothing meets the bar, write `No findings.` Open questions come next, including any rule
whose intent the review could not settle. End with a `Read:` line naming each changed file reviewed and each
neighboring file read against it.
