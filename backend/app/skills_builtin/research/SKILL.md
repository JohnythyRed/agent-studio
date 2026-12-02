---
name: research
description: Investigate a question against high-trust primary sources and capture the findings as a Markdown file in the repo. Use when the user wants a topic researched, docs or API facts gathered, or reading legwork delegated to a background agent.
---

> From Matt Pocock's skills (https://github.com/mattpocock/skills, `engineering/research`), MIT licence. The notes for Agent Studio are at the end.

Spin up a **background agent** to do the research, so you keep working while it reads. Start it with a fresh context window.

Its job:

1. Investigate the question against **primary sources** (official docs, source code, specs, first-party APIs), not a secondary write-up of them. Follow every claim back to the source that owns it.
2. Write the findings to a single Markdown file, citing each claim's source.
3. Save it where the repo already keeps such notes; match the existing convention, and if there is none, put it somewhere sensible and say where.

## In Agent Studio

- Ignore references to `/setup-matt-pocock-skills`, issue-tracker config files and GitHub/Linear: the issue tracker here is this room's **task board** (tools task_create, task_list, task_get, task_update). Triage roles and states are task **labels**.
- "The repo" or "the codebase" means this room's workspace files (list_files, read_file, write_file), unless the user connected something else (an MCP server, a connector).
- "The Skill tool" is use_skill. A "sub-agent" or "background agent" with a fresh context is a fitting team member you delegate to, if you have one; otherwise do that part yourself, step by step.
- If something the skill relies on is missing (git, a shell, web access), say so plainly and ask the user for what you need instead of pretending.
- Use web_search / fetch_url (or a knowledge base search) if you have them, and write the findings to `research/<topic-slug>.md` in the workspace. Without web tools, say what you could not check.

Language: always talk to the user in the language they write in (e.g. Czech), even though this skill is written in English. Keep code, identifiers and file names as they are.
