# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Agent-driven music lineage graph. Songs are decomposed into elements (specific timbres, samples, techniques, vocal styles), and each element is traced backward through the web by an LLM pipeline to a documented origin. Origins can be songs, artists (who invented a technique), or instruments (like the TR-808). The graph supports four node types: **song**, **album**, **artist**, and **instrument**. The output is a graph in Postgres with verified source citations on every edge.

The full plan lives in [music-lineage-implementation-v2.md](music-lineage-implementation-v2.md) — read this for phase ordering and decision points. Agent I/O contracts live in [docs/agent-specs.md](docs/agent-specs.md). The schema is authoritative in [db/init.sql](db/init.sql).

## Architecture: 5-agent pipeline + orchestrator

| Agent | Model | Role | Tools |
|---|---|---|---|
| Decomposer | Haiku (Sonnet fallback) | Identify 1–6 elements that characterize a song | web_search + web_fetch (prefetch context) |
| Researcher | **Gemini 2.5 Pro** (default) or Sonnet (`--sonnet-researcher`) | Trace each element back to an origin | Google Search grounding + url_context (Gemini) or `web_search`+`web_fetch` (Sonnet) |
| Validator | **Gemini 2.5 Flash** (default) or Sonnet (`--sonnet-validator`) | Verify every URL and quote the Researcher cited | url_context (Gemini) or `web_fetch` (Sonnet) |
| Integrator | Haiku | Match candidates against existing DB nodes; produce graph diff | none (orchestrator pre-fetches candidates) |
| Editor | Sonnet (hostile prompt) | Reject diffs with weak sources, duplicate entities, contested claims | none |
| Orchestrator | **no LLM** | Plain Python; coordinates pipeline, tracks cost, manages submission state | n/a |

**Gemini for web-grounded agents, Claude for structured reasoning.** Researcher and Validator both use Gemini because they need Google's infrastructure (Search grounding, url_context for paywall bypass). Decomposer, Integrator, and Editor stay on Claude for stronger structured output guarantees and adversarial prompt adherence. `--sonnet-researcher` and `--sonnet-validator` flags allow switching individual agents to Claude for comparison runs.

Cost cap: $3/submission (`MAX_COST_PER_SUBMISSION_USD` in `.env`). Orchestrator aborts if exceeded. Actual cost: ~$0.55-0.70/song (3 elements, past free grounding tier).

## Current phase status (as of 2026-05-07)

| Phase | Status | Notes |
|---|---|---|
| 0 — Infrastructure | done | Postgres + pgvector, schema, seed loader |
| 1 — Seed corpus | done | Seeds loaded (deleted after multi-type pivot; pipeline creates nodes now) |
| 2 — Decomposer | done | Smoke tested; decision point passed |
| 3 — Researcher | done | `web_search` + `web_fetch` server-side tools; tested on heartless-ammonia-avenue-loop |
| 4 — Validator | done | Gemini 2.5 Flash, url_context tool; caught Researcher quote fabrication on first smoke test |
| 5 — Integrator | done | Haiku model; pg_trgm node matching + Gemini embedding element matching; YouTube media_url auto-population |
| 6 — Editor | done | Sonnet hostile prompt; rejects diffs with weak sources, duplicates, contested claims |
| 7 — Orchestrator | done | Plain Python; coordinates full pipeline, tracks cost, manages submission state |
| 8 — Validate at scale | done | 68% element approval rate across ~70 songs; 0% rejection; $0.55-0.70/song |
| 9 — TypeScript API | done | Express + TypeScript API; 5 routes; typed queries; `tsc --noEmit` clean |
| **10 — React frontend** | **next** | React + Vite + TypeScript; talks to Express API; graph visualization |
| 9.5 — Recursive expansion | later | Auto-expand graph backward from new nodes; `--recursive` flag; after frontend |

## Phase methodology — agent-first

The plan validates AI quality risk first. **Phases 0–8 = no UI, no FastAPI**, just CLI scripts and the agent pipeline. Phase 9 built the Express/TypeScript API. Phase 10 adds the React frontend. The frontend folder does not exist until phase 10 — do not create it earlier.

All three decision points passed:
- End of phase 2: Decomposer producing usable output? **Yes — passed.**
- End of phase 5: Pipeline producing approvable diffs >50% of the time? **Yes — passed.**
- End of phase 8: 60%+ approval rate on real submissions? **Yes — 68%. Passed.**

The agents work. The remaining phases are execution (API, frontend, polish).

## Common commands

All Python commands run from `backend/` with the venv activated. The venv is at `backend/.venv` (Windows; activate with `. .venv/Scripts/activate`).

```bash
# Database
docker compose up -d                              # start Postgres + pgvector
docker compose logs postgres                      # check init progress
python scripts/test_db.py                         # verify connection + extensions
python scripts/inspect_db.py                      # pretty-print full graph
python scripts/inspect_db.py --node <slug>        # one node's neighborhood (--song also works)

# Seed loading (idempotent — safe to re-run)
python scripts/add_seed_song.py ../seed/songs/    # load all seed JSONs
python scripts/add_seed_song.py ../seed/songs/tr-808.json   # one file

# LLM smoke test
python scripts/test_llm.py "describe the TR-808"

# Run agents
python scripts/run_decomposer.py "Heartless" "Kanye West" --year 2008
python scripts/run_decomposer.py "..." "..." --json   # raw JSON instead of pretty table

# Researcher (one element at a time — traces element back to origin)
python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop
python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop --save-researcher out.json
python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop --json

# Validator (verify Researcher sources via Gemini URL-context)
python scripts/run_validator.py --input heartless_ammonia_chain.json   # re-validate saved output (no Researcher cost)
python scripts/run_validator.py --song heartless --element heartless-ammonia-avenue-loop   # end-to-end
python scripts/run_validator.py --song heartless --element heartless-ammonia-avenue-loop --save-researcher /tmp/r.json

# Integrator (match chain against DB, produce graph diff)
python scripts/run_integrator.py --researcher-input heartless_ammonia_chain.json   # Researcher fixture → run Validator inline → Integrator
python scripts/run_integrator.py --researcher-input r.json --validator-input v.json   # both pre-saved (free)
python scripts/run_integrator.py --song heartless --element heartless-ammonia-avenue-loop   # full end-to-end
python scripts/run_integrator.py --researcher-input heartless_ammonia_chain.json --json   # raw diff JSON

# Editor (hostile critic — approve | needs_review | reject)
python scripts/run_editor.py --researcher-input heartless_ammonia_chain.json   # fixture → Validator + Integrator + Editor
python scripts/run_editor.py --researcher-input heartless_ammonia_chain.json --validator-input v.json --diff-input d.json   # all pre-saved (cheapest)
python scripts/run_editor.py --song heartless --element heartless-ammonia-avenue-loop   # full end-to-end
python scripts/run_editor.py --researcher-input heartless_ammonia_chain.json --save-diff d.json --save-editor e.json

# Full pipeline (Orchestrator — all agents end-to-end)
# Default: Gemini researcher + Gemini validator
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008
python scripts/run_pipeline.py "Believe" "Cher" --year 1998 --max-elements 2   # limit elements for testing
python scripts/run_pipeline.py "Planet Rock" "Afrika Bambaataa" --cost-cap 1.00
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008 --max-parallel 5   # more parallel workers
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008 --verbose           # per-step detail
# Switch individual agents to Claude Sonnet for comparison
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008 --sonnet-researcher
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008 --sonnet-validator

# Apply a saved diff manually (after human review of output/diffs/)
python scripts/apply_diff.py output/diffs/42-ammonia-avenue-sample.json --submission-id 42

# Pipeline stats (approval rate, cost, editor verdict breakdown)
python scripts/pipeline_stats.py                      # all submissions
python scripts/pipeline_stats.py --last 10            # most recent 10
python scripts/pipeline_stats.py --since 2026-05-01   # after a date (for before/after prompt comparisons)
python scripts/pipeline_stats.py --failed             # include error details

# Clear submissions for a fresh accuracy baseline (graph data is preserved)
python scripts/clear_submissions.py          # asks for confirmation
python scripts/clear_submissions.py --yes --clear-diffs   # wipe diffs too

# Schema reset (see GOTCHA below — `down -v` is NOT enough)
docker compose down && rm -rf db/data && docker compose up -d
```

## Gotchas (the things that have burned us)

1. **`docker compose down -v` does NOT wipe the database.** The data lives in a bind mount (`./db/data`), not a Docker named volume. The `-v` flag only removes named volumes. To reset the schema after editing `db/init.sql`, you MUST `rm -rf db/data` on the host. Postgres only re-runs `/docker-entrypoint-initdb.d/01-init.sql` when its data directory is empty.

2. **Bash tool routes through cp1252 on Windows.** Scripts that print Unicode (`✓` etc.) will throw `UnicodeEncodeError`. Prefix the command with `PYTHONIOENCODING=utf-8`. PowerShell and the user's native terminal handle it fine — this is only a Bash-tool-via-Claude issue.

3. **JSON quote escaping in seed sources.** When pasting Wikipedia/journalism quotes into seed JSONs, inner double quotes (`"Jesus Walks"`) must be escaped as `\"`. The loader will fail with `JSONDecodeError` if you forget. This bites every time someone pastes a quote.

4. **Comments are not valid JSON.** Don't add `// ...` notes inside seed JSONs — the loader chokes. Use the schema's `notes` field instead.

5. **The `cd backend && ...` cwd persists across Bash tool calls.** If you `cd backend` in one call, the next call starts from `backend/` — adjust paths accordingly. This is not how a fresh shell would behave.

6. **Researcher uses server-side tools — no client loop needed.** `web_search` (type `web_search_20260209`) and `web_fetch` (type `web_fetch_20260209`) run inside Anthropic's infrastructure. A single `messages.create()` call handles the full multi-step research loop internally. `web_search` costs $0.01/request; `web_fetch` is free beyond token cost. `web_fetch` can only fetch URLs that appeared in conversation context (search results) — always search first. The `20260209` versions add `blocked_domains` (used to ban Grokipedia) and dynamic filtering.

7. **`backend/heartless_ammonia_chain.json` is a saved test fixture.** Researcher output for `heartless-ammonia-avenue-loop`. Use `--input` to re-run the Validator against it without paying Researcher costs again.

8. **Grokipedia is banned as a Validator source.** xAI's AI-generated Wikipedia clone. The Validator prompt explicitly rejects it as unreliable. Do not add it to the allowed-source list.

9. **`LLMResult` tracks `web_search_requests` and `web_fetch_requests`.** These fields on the result object count server-side tool uses for cost accounting. `web_search_requests * $0.01` is added to `cost_usd` automatically in `_anthropic_cost()`.

10. **Edge types in the graph.** The full set: `sampled`, `interpolated`, `covered`, `technique_descent`, `influenced_by`, `first_used_on`, `popularized_by`, `stylistic_homage`, `parallel_evolution`. Backward-compat aliases `direct_sample` -> `sampled`, `instrument_use` -> `technique_descent`, `cover` -> `covered` are handled by the orchestrator and seed loader.

11. **Edge confidence levels.** `high` = source directly proves node→node connection. `medium` = mixed sources. `low` = weak/unverified sources. `contextual` = source proves node↔element connection (the node is a landmark for the element), but no source directly proves node→node causation. The chain's ordering provides the lineage argument. Contextual edges require real, fetchable sources — they just prove a different thing than verified edges.

12. **Integrator element matching calls the Gemini embedding API.** The `fetch_candidates()` call in the Integrator embeds the researched element via `gemini-embedding-001` (in `src/services/embedding.py`) to find semantic matches across all DB elements. This requires `GOOGLE_API_KEY` in `.env`. On failure the orchestrator catches the exception, logs it, and continues with empty element candidates — the Integrator will then create the element as new rather than match.

11. **`--researcher-input` mode gives the Integrator an approximate element description.** The Researcher JSON doesn't store the element metadata (name/category/description). In `--researcher-input` mode, `run_integrator.py` synthesizes a fallback ("element in {song_title}") which will miss element DB matches. Use `--song/--element` mode when element matching accuracy matters.

13. **Duplicate node prevention in multi-element runs.** The orchestrator tracks `known_node_ids` across elements in a submission. When `apply_diff()` creates a node for one element's chain, subsequent elements reuse that node ID instead of creating a duplicate. This prevents the anchor song and shared intermediate nodes from appearing multiple times in the DB.

## Researcher model choice — Gemini confirmed

A 6-song side-by-side (Gemini 2.5 Pro vs. Claude Sonnet as Researcher, with Sonnet Validator in both cases) completed 2026-04-30 showed equal approval rates (2/6 each) with Gemini running ~2× cheaper ($1.21 vs $2.43 total). **Gemini 2.5 Pro is confirmed as the default Researcher.** `--sonnet-researcher` remains available for comparison runs.

## Validator model choice — Gemini Flash confirmed

Switched Validator from Claude Sonnet to Gemini 2.5 Flash (2026-05-06). Reasons: (1) Gemini's url_context can access paywalled content through Google's infrastructure, while Claude's web_fetch gets blocked; (2) the Validator's task (fetch URL, check if quote is on page) is grounded in fetched content, not model memory, so cross-model validation isn't necessary; (3) Flash is cheapest ($0.30/M input, $2.50/M output). `--sonnet-validator` flag available for comparison.

## Phase 8 validation results (2026-05-07)

8 batch runs across ~70 songs. Final metrics:
- **68% element auto-approval rate** (above 60% decision-point target)
- **0% rejection rate** — needs_review items are borderline, not garbage
- **$0.55-0.70/song** actual cost (3 elements, past free grounding tier)
- Strongest case: documented samples (POWER 3/3, thank u next 3/3)
- Weakest case: session musician credits, generic drum patterns, music theory labels
- Key cost driver: Gemini grounding at $0.035/call (~40% of per-song cost)

Optimizations applied during validation: auto-approve bypass (skip Editor when Validator fully verifies), reduced thinking_budget for sample elements (4096 vs 8192), prefetch filters session musician credits, Editor defers on technique_descent chains.

## Conventions

**Edge direction in the graph.** Edges in `lineage_edges` point **from ancestor (older) to descendant (newer)**. So a TR-808 → Planet Rock edge means "the TR-808 sound appears in Planet Rock." Visualization can render the arrows either direction, but storage convention is chronological.

**Slugs are forever.** Once a `slug` is in the DB or referenced by another seed's edges, never rename it. Add new slugs instead.

**The "vibe purge" rule for elements.** An element should be CONCRETE, SOURCEABLE, and LINEAGE-TRACKABLE. Aesthetic observations like "sparse arrangement", "empowerment lyric", "melancholy mood" are NOT elements — they're vibes. We purged these from the seed corpus deliberately. The Decomposer prompt enforces the same rule. If a candidate element couldn't be the source or target of an edge in a future submission, drop it.

**Prompts live as markdown files in `backend/src/prompts/`.** Iterate on these without touching code. Each agent loads its prompt from this directory at construction time.

**The seed loader is idempotent and syncs.** Re-running `add_seed_song.py` on an edited JSON:
- Upserts nodes/elements by slug
- **Removes** `node_elements` links that are no longer in the JSON (so deleting an element from a JSON deletes the link from the DB on next load)
- **Removes** `edge_sources` that are no longer in the JSON (so editing source URLs doesn't accumulate stale rows)
- Edges are deduped by `(from_node, from_element, to_node, to_element, edge_type)` tuple
- Element rows themselves are never deleted (they may be referenced elsewhere)

**Edge target resolution across files.** The loader processes ALL nodes+elements first, then ALL edges, so cross-file edge references work regardless of file order.

## `media_url` auto-population (DONE)

New song nodes created by the pipeline get `media_url` auto-populated via YouTube Data API v3 `search.list` in `apply_diff()`. Falls back to YouTube search URL on failure. See `backend/src/services/youtube.py`.

## API optimizations in use

**Gemini structured output.** `response_mime_type="application/json"` on the Gemini Researcher. Forces valid JSON — eliminates markdown fences and preamble that break parsing. The `_extract_json()` fallback is kept as a safety net. Note: cannot be combined with `url_context`, so the Validator doesn't use it.

**Gemini thinking mode.** `thinking_budget` on the Gemini Researcher: 8192 for technique elements, 4096 for sample elements (samples are straightforward "does X sample Y?" traces). Thinking tokens are billed at the output rate.

**Auto-approve bypass.** When the Validator fully verifies all sources in a chain (every source has `validator_status: "verified"` and `claim_supported: true`), the Orchestrator auto-approves without calling the Editor. Saves ~$0.02/element.

**Decomposer prefetch.** Haiku + web_search/web_fetch grabs Wikipedia/Genius context before decomposition. Filters out session musician credits, focuses on samples/gear/techniques. Allows Haiku to handle decomposition (vs expensive Sonnet) since it's now an extraction task.

**Asymmetric embedding task_type.** Element matching in the Integrator uses `RETRIEVAL_QUERY` for the search element and `RETRIEVAL_DOCUMENT` for DB candidates. This is a free accuracy boost — the embedding model optimizes for asymmetric retrieval instead of treating both sides identically.

**Claude structured outputs.** `output_config` with `json_schema` on Decomposer and Editor. Guarantees schema-compliant JSON output. Cannot be combined with tools, so Researcher and Validator (which use web_search/web_fetch/url_context) don't use it. The Integrator schema is too complex (free-form `metadata`, deeply nested edges) so it uses `json_repair` as fallback instead.

**1-hour cache TTL.** Claude system prompts use `"cache_control": {"type": "ephemeral", "ttl": "1h"}` instead of the default 5-minute TTL. This keeps cached system prompts warm across a full pipeline run (which can take 10-20 minutes).

**web_search/web_fetch 20260209.** Upgraded from `20250305`/`20250910`. Adds `blocked_domains` (used to ban Grokipedia at the tool level) and dynamic filtering.

**Gemini retry with exponential backoff.** GeminiClient retries up to 5 times on transient errors (429, 503, 400) with exponential backoff capped at 120s (15s → 30s → 60s → 120s). Handles rate limits during parallel batch runs.

## Cost breakdown (per song, 3 elements, past free grounding tier)

| Component | Cost | % |
|---|---|---|
| Gemini grounding ($0.035/call × 6) | ~$0.21 | 38% |
| Gemini tokens (Researcher Pro + Validator Flash) | ~$0.15 | 27% |
| Gemini thinking tokens (Researcher) | ~$0.08 | 15% |
| Claude tokens (Decomposer + Integrator + Editor) | ~$0.05 | 9% |
| Anthropic web_search (prefetch, $0.01×2) | ~$0.02 | 4% |
| Gemini embeddings (element matching) | ~$0.01 | 2% |
| **Total** | **~$0.55-0.70** | |

Grounding is the single largest cost and is not discountable via batching or provisioned throughput. The main cost lever is reducing the number of grounded API calls (fewer elements, skip Validator when possible).

## Where to find things

- **Schema (canonical):** [db/init.sql](db/init.sql). (`docs/schema.sql` no longer exists — `db/init.sql` is the single source of truth.)
- **Agent specs (I/O contracts, cost targets, failure modes):** [docs/agent-specs.md](docs/agent-specs.md)
- **Build plan and decision points:** [music-lineage-implementation-v2.md](music-lineage-implementation-v2.md)
- **Seed JSON schema:** [seed/songs/_schema.md](seed/songs/_schema.md)
- **LLM client + pricing:** [backend/src/services/llm.py](backend/src/services/llm.py)
- **Embedding service (Gemini, used for element candidate matching):** [backend/src/services/embedding.py](backend/src/services/embedding.py)
- **Setup/usage from a clean checkout:** [README.md](README.md)

## Phase 9 — TypeScript API (next)

See [music-lineage-implementation-v2.md](music-lineage-implementation-v2.md) → Phase 8 for the full spec. Summary:

- Create `api/` folder at repo root. Express + TypeScript.
- Reads from the same Postgres the Python pipeline writes to. Two backends, one DB.
- Routes: `GET /api/graph`, `GET /api/songs/:id`, `GET /api/elements/:id`, `POST /api/submissions`, `GET /api/submissions/:id`
- The Python pipeline stays as-is. The API just reads what the pipeline wrote.
- Secondary goal: learning TypeScript fullstack patterns (async/await, types, Express).
- The `frontend/` folder does NOT exist until phase 10.
