---
name: handoff
description: Compact the current conversation into a handoff document for another agent to pick up.
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

> From Matt Pocock's skills (https://github.com/mattpocock/skills, `productivity/handoff`), MIT licence. The notes for Agent Studio are at the end.

Write a handoff document summarising the current conversation so a fresh agent can continue the work. Save to the temporary directory of the user's OS (`$TMPDIR`, else `/tmp`; `%TEMP%` on Windows) - not the current workspace.

Include a "suggested skills" section in the document, naming which skills the next agent should call the Skill tool for.

Do not duplicate content already captured in other artifacts (specs, plans, ADRs, issues, commits, diffs). Reference them by path or URL instead.

Redact any sensitive information, such as API keys, passwords, or personally identifiable information.

If the user passed arguments, treat them as a description of what the next session will focus on and tailor the doc accordingly.

## In Agent Studio

- Ignore references to `/setup-matt-pocock-skills`, issue-tracker config files and GitHub/Linear: the issue tracker here is this room's **task board** (tools task_create, task_list, task_get, task_update). Triage roles and states are task **labels**.
- "The repo" or "the codebase" means this room's workspace files (list_files, read_file, write_file), unless the user connected something else (an MCP server, a connector).
- "The Skill tool" is use_skill. A "sub-agent" or "background agent" with a fresh context is a fitting team member you delegate to, if you have one; otherwise do that part yourself, step by step.
- If something the skill relies on is missing (git, a shell, web access), say so plainly and ask the user for what you need instead of pretending.
- Save the handoff document in this room's workspace as `handoffs/<yyyy-mm-dd>-<slug>.md` (write_file), not in a temporary folder, and tell the user its path.

Language: always talk to the user in the language they write in (e.g. Czech), even though this skill is written in English. Keep code, identifiers and file names as they are.
