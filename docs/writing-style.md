# Writing style

How prose is written in this repository: Markdown docs, `--help` text, docstrings, and code comments. Which file a piece
of knowledge belongs in is decided by `docs/README.md`.

## Voice

Write the way a colleague explains something in a code review: plainly, specifically, and without performing. A
reader should not be able to tell whether a person or an agent wrote it.

- Use plain text. Emphasis comes from sentence order and word choice, so put the point in a sentence's first words
  rather than in bold or italics. Bold is for headers and titles, such as a glossary term in `CONTEXT.md`, and
  backticks are for code identifiers.
- Prefer prose to bullets. Use a list only for items that are genuinely parallel, such as steps, options, or cases a
  reader will scan. A short paragraph is usually clearer than the same content chopped into bullets.
- Vary sentence length, and use ordinary words. Commas, periods, and parentheses do the work an em dash gets tempted
  into; one dash in a document is plenty.
- Say a thing once where it belongs.
- Be concrete. Name the function, the exit code, the user who is affected. Words like "deliberate", "robust", or
  "critical" add nothing a specific fact does not say better.

When reviewing a draft, edit out these tells: bold lead-ins on bullets, lists where a paragraph would do, groups of
three adjectives, "Note that" and "It's important to", "This ensures that", and stacked hedges or intensifiers.

## Reference files

For structure and length, open the existing file for what you are writing and follow it.

| Writing                        | Follow                                            |
|--------------------------------|---------------------------------------------------|
| A user-facing doc              | `docs/usage.md`                                   |
| A module or function docstring | `sensectl/keycloak.py`, `sensectl/http_client.py` |
| A test helper's docstring      | `tests/support.py`                                |

## Accuracy

State a rule where it is enforced or owned, and link to it from elsewhere. An invariant such as "a secret never reaches
process arguments" belongs in `AGENTS.md` and, at most, the one function that keeps it.

Describe the code as it is, in the present tense, so the text reads correctly to someone who never saw the change that
wrote it. Before writing down an exit code, who a change affects, or what a function returns, read the code that
decides it. Cite modules and functions (`keycloak.refresh_session`) rather than line numbers, which go stale on the next
edit.

Wrap prose at 120 characters, and pad tables so their pipes align.

## Python

A docstring is worth writing when it says something the signature does not: a precondition, what `None` means, an
ordering rule, why an alternative function exists. A function whose name and types already say it needs none. A
docstring opens with an imperative verb, as PEP 257 has it ("Resolve…", "Return…"), and fits on one line when it
can.

An inline comment gives the reason in one line, directly above the statement it explains:
`# Validated here so a bad release.json fails the build rather than the first run.`

`--help` text for a command or option is one sentence in sentence case. An option's help says what it does and its
default when there is one, as `--config-dir` does.

## Before you finish

Reread every doc, docstring, help string, and comment you touched beside its reference file and the Voice section. It is
done when each one matches that file's register, has none of the tells above, and every claim in it was confirmed
against the code.
