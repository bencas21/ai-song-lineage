---
description: Audit and update all project .md documentation to match the current state of the codebase, agents, schema, and pipeline.
---

You are doing a documentation sync. Your job is to make every `.md` file in this repo accurately describe what the code actually does right now — not what was planned, not what was true last month.

## Step 1 — Survey what exists

Read each of these files in full before writing anything:

- `CLAUDE.md` — phase status table, commands, gotchas, conventions
- `music-lineage-implementation-v2.md` — build plan and decision points
- `docs/agent-specs.md` — agent I/O contracts
- `seed/songs/_schema.md` — seed JSON schema
- `README.md` — setup and usage

Also read the key source files that documentation describes:

- `db/init.sql` — canonical schema
- `backend/src/agents/orchestrator.py` — pipeline coordination and flags
- `backend/src/agents/researcher.py` — Researcher agent
- `backend/src/agents/validator.py` — Validator agent
- `backend/src/agents/integrator.py` — Integrator agent
- `backend/src/agents/editor.py` — Editor agent
- `backend/src/services/llm.py` — LLM client, model IDs, cost tracking
- `backend/src/services/embedding.py` — embedding service (if it exists)
- `backend/scripts/run_pipeline.py` — CLI flags

Then run: `git log --oneline -20` to see the 20 most recent commits.

## Step 2 — Identify gaps

For each doc, check:

1. **Phase status table in CLAUDE.md** — Does it match what's actually implemented? Mark phases done/in-progress/next based on what the code and scripts actually contain, not what was planned.
2. **Common commands** — Are the CLI flags and script names accurate? Do any flags mentioned not exist? Are any new flags missing?
3. **Agent table** — Are the model names correct? Do the roles match the actual agent code?
4. **Gotchas** — Are any outdated? Are any new ones worth adding based on what you see?
5. **`docs/agent-specs.md`** — Do the I/O contracts match the actual agent code? Are field names, output schemas, and cost targets still accurate?
6. **`music-lineage-implementation-v2.md`** — Does the phase status column reflect current reality?
7. **`README.md`** — Is the setup flow still correct?

## Step 3 — Update

Edit each file that has gaps. Rules:

- **Correct facts only** — do not add aspirational content. If a feature isn't coded yet, it stays in a "TODO" or "next" state, not "done".
- **Phase table dates** — use today's date (from the `currentDate` context) when updating a phase to "done".
- **Preserve existing structure** — don't reorganize sections, just update the content within them.
- **Gotchas** — only add a new gotcha if it describes something that has actually burned the project (check git log and code comments for evidence).
- **Keep it terse** — documentation in this project is deliberately concise. Don't add prose where a table row or bullet suffices.

## Step 4 — Report

After all edits, output a brief summary:

```
## Documentation sync complete

### Updated
- CLAUDE.md: <what changed>
- docs/agent-specs.md: <what changed>
- ...

### Already accurate (no changes)
- README.md
- ...

### Intentionally skipped
- <file>: <reason>
```

Do not make up changes. If a file is already accurate, say so and leave it alone.
