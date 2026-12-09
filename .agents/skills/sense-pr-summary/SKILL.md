---
name: sense-pr-summary
description: Draft the summary for a sensectl pull request from a branch's commits, diff, and spec. Use when opening or updating a PR, or when asked to summarize a branch for review.
argument-hint: "[base ref]"
---

# SENSE PR summary

Drafts the `## Summary` block of a pull request description, in the sections of `.github/pull_request_template.md`.
A summary tells a reviewer what the PR changes and what merging it means: the notable changes, each in a line. Release
notes carry the fuller account and are written separately.

## 1. Gather

Use the base the user gave, otherwise `origin/main`. Read `git log <base>..HEAD` with full messages and
`git diff --stat <base>...HEAD`, then the diff itself wherever a commit subject does not say what changed. Find the
effort's spec in `specs/<slug>/` by branch name or commit messages: its amendments name accepted scope and upgrade
impacts, and the issue number becomes the `Closes #` line.

## 2. Account for every change

Sort each change into a section of the template. A change to how contributors work, such as agent skills and
instructions, a convention, or a CI gate, goes in Workflow. Internal holds what nobody outside the team would notice,
such as tests and refactors. The diff surfaces the lines that are easiest to miss, so check each of these for a change:

- Commands and options in `sensectl/cli.py` and `sensectl/commands/`: a new or removed option, a changed default, or
  a changed exit code (written as "exit 4 (was 1)").
- Token, secret, and write-guard handling in `keycloak.py`, `cache.py`, and `http_client.py`: Security.
- `release.json` (the supported orchestrator range), `requires-python`, and `SCHEMA_VERSION` or a config field in
  `config.py`: Compatibility.
- `docs/usage.md` and `CHANGELOG.md`: whether the user-visible change is described in both.

This step is done when every file in the diff stat is behind a line or deliberately in Internal.

## 3. Write

Write one line per change, from the side of the user, client, or operator who meets it. Lead with the notable detail
in plain words, and add context only where a reader needs it, in a short clause. An exit-code change always gets
a line, written as "exit 4 (was 1)". Merge lines that describe one change from the reader's side, even when
several commits made it, and leave out empty sections.

## 4. Hand back

Return the block in a code fence, ready to paste, followed by any change whose section or visibility you could not
settle. The author edits it from there; update a PR body with `gh pr edit` only when asked.
