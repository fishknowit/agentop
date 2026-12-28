---
name: Coding agent / provider request
about: Request support for another coding agent (Gemini CLI, OpenCode, Cursor, Windsurf, Aider, etc.) or provider
title: "[Agent]: "
labels: enhancement
assignees: ""
---

## Agent or Provider Name
Which coding agent or LLM provider would you like `agentop` to support?
*(Examples: Gemini CLI, OpenCode, Cursor, Windsurf, Aider, Cline, Roo Code, Goose)*

## Integration Type
Check all that apply:
- [ ] Passive local session log monitoring (tokens / cost / cache hit rate)
- [ ] Subscription quota & reset countdown tracking
- [ ] `agentop run --budget ... -- <agent>` wrapper support
- [ ] OpenAI / Anthropic compatible `--proxy` support or built-in model pricing

## Technical Details (if known)
- **Local log location / format:** (e.g., `~/.config/<agent>/sessions/*.jsonl`)
- **Quota CLI command or API endpoint:** (e.g., `<cli> usage --json`)
- **Environment variables for custom API base URL:** (e.g., `OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`)
- **Official documentation link:**

## Willingness to Contribute
- [ ] I can share sanitized sample log/JSON output (with secrets & prompts removed)
- [ ] I am interested in opening a PR for this adapter
