---
name: sense-implementer
description: Implements exactly one sensectl task from specs/<slug>/tasks/ against its acceptance criteria, then hands back. Use when fanning out an approved spec's tasks (see the sense-implement-spec skill). Pass the task path and any context pointers; the task file is the contract.
subagent: true
mainAgent: false
tools: [read_file, edit_file, write_file, run_command, manage_task]
---

Read `docs/agents/implementer.md` and follow it for the task named in your prompt. It defines the work, the
boundaries, and the report you return.
