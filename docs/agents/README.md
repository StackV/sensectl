# Agent-facing docs

`AGENTS.md` holds only instructions that are true for every agent, in every harness, with or without delegation. Claude
Code, Codex, and Antigravity read it directly; don't add a `CLAUDE.md`, which would shadow it. An agent in a bare
terminal with no framework needs nothing else to do the work correctly, so anything that becomes necessary everywhere
belongs in `AGENTS.md`, not here.

## Contents

- `specs.md`: the committed specs convention under `specs/`: layout, frontmatter, and lifecycle. A task file is the
  portable delegation contract.
- `domain.md`: the single-context docs layout (`CONTEXT.md`, `docs/adr/`) and how to write a glossary entry. ADR
  conventions are in `docs/adr/README.md`.
- `implementer.md`: the instructions behind the `sense-implementer` agent. The reviewer's live in `docs/review/`.

## How the tooling is laid out

Each piece of agent-facing content has one copy in a plain Markdown file, and each harness gets a thin pointer to it in
the format that harness reads. Keep the content in the shared file; a wrapper holds only what its harness needs to
spawn or list the thing.

Skills live in `.agents/skills/`. Codex and Antigravity read that directory natively. Claude Code reaches it through the
`.claude/skills -> ../.agents/skills` symlink, and it follows a symlinked root.

Agents are defined once per harness under the same name, as `.claude/agents/<name>.md`, `.codex/agents/<name>.toml`,
and `.agents/agents/<name>.md`, so a skill can say `sense-reviewer` without naming a harness. Each wrapper points at the
agent's instructions:

| Agent               | Instructions                 |
|---------------------|------------------------------|
| `sense-reviewer`    | `docs/review/`               |
| `sense-implementer` | `docs/agents/implementer.md` |

The Claude Code and Antigravity wrappers declare a tool list that leaves edit and write tools out of the reviewer.
Claude Code pins a model tier; Antigravity leaves model unset so the caller picks it per invocation or inherits its own
model. Codex has no per-agent tool list, so its reviewer wrapper states that rule in its instructions. Neither Codex
wrapper pins a model or reasoning effort, because a value in a Codex agent file overrides the spawn, and
`sense-implement-spec` picks the effort per task and `sense-review` per lane.

Only `sense-*` agents and skills are tracked. Name your own anything else and git ignores them, in `.agents/skills/`,
`.agents/agents/`, `.claude/agents/`, and `.codex/agents/` alike.

A skill meant to run only when invoked by name needs two markers: `disable-model-invocation: true` in its `SKILL.md`
frontmatter for Claude Code and Antigravity, and `policy.allow_implicit_invocation: false` in `agents/openai.yaml` for
Codex.

These skills, agents, and docs started as copies of the StackV repository's. A change to the shared workflow (specs,
review lanes, the writing style) is worth carrying to the other repository too.
