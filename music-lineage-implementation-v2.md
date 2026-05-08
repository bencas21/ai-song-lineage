# Music Lineage Web — Implementation Plan & Agent Specs (Agent-First Version)

This is the build plan, restructured to validate the AI risk first. Build the agents and orchestration before any UI. If the agents can't produce good output, you find out in 2-3 weeks instead of 2-3 months.

This document assumes you've read the rough draft plan already.

---

## AI Tooling Decisions

### What model to use for what

There are three different uses of AI in this project, and they need different tools.

**For the agents (the production system):** Claude Sonnet for serious reasoning agents, Claude Haiku for cheap structural agents, with a different model family for the Researcher/Validator pair. Specifically:

| Agent | Model | Why |
|-------|-------|-----|
| Element Decomposer | Claude Haiku (with Sonnet fallback) | Extraction task with pre-fetched context; Haiku is sufficient when grounded by Wikipedia/Genius data |
| Lineage Researcher | **Gemini 2.5 Pro** (default) or Claude Sonnet (`--sonnet-researcher`) | Hardest task; Gemini's Google Search grounding is free (≤1500/day) and effective; 2× cheaper than Sonnet |
| Source Validator | **Gemini 2.5 Flash** (default) or Claude Sonnet (`--sonnet-validator`) | Gemini's url_context tool bypasses paywalls; Flash is cheapest option for fetch+verify |
| Graph Integrator | Claude Haiku | Pure structural/entity-resolution task; cheap |
| Editor / Critic | Claude Sonnet with hostile prompt | Needs strong reasoning to find subtle problems |
| Orchestrator | No LLM — plain code | Coordination, not reasoning |

The Researcher and Validator both use Gemini for web grounding (Google Search, url_context). Claude handles structured reasoning (Decomposer, Integrator, Editor). `--sonnet-researcher` and `--sonnet-validator` flags allow switching individual agents to Claude for comparison runs.

**For coding assistance (your dev workflow):**

- **Claude Code** — best for substantial codebase work. Lives in your terminal, can read your whole project, makes coordinated changes across multiple files. This is your primary daily driver.
- **Cursor** — Claude or GPT-5 powered IDE. Better for in-editor work — autocomplete, inline edits, quick file-level changes. Good complement to Claude Code.
- **Claude.ai or ChatGPT** — for architecture discussions, debugging stuck problems, learning concepts, planning. Not for writing code that goes into the project.

A reasonable workflow: use Claude Code for actual implementation. Use Cursor for fast inline edits. Use the web Claude or ChatGPT for planning conversations.

### API access setup

You'll need:

1. **Anthropic API key** — for Claude Sonnet and Haiku in the agents. Get from console.anthropic.com.
2. **Google API key** — for Gemini 2.5 Pro (Researcher or Validator, depending on mode) and Gemini embedding API (element matching). Get from aistudio.google.com.
3. **Web search** — Gemini uses Google Search grounding (free). Anthropic's web_search tool is built into the API ($0.01/request). No separate keys needed for either.

Set up a billing alert at a reasonable threshold (start with $100/month). API costs sneak up.

---

## Tech Stack — Final Decisions

```
Agent pipeline:   Python 3.11+ (stays Python — LLM SDKs are Python-native)
API layer:        Express + TypeScript (Node.js) — added in later phases
Database:         Postgres 15+ (with pgvector for embedding similarity)
Frontend:         React + Vite + TypeScript (added in later phases)
Graph viz:        Sigma.js or d3-force (added in later phases)
LLM SDKs:         anthropic-python, google-generativeai (Python, agent pipeline only)
Web research:     Anthropic web_search + web_fetch tools
Hosting (dev):    Local Postgres, Python scripts
Hosting (prod):   Railway or Render for backend+db, Vercel for frontend (later)
Queue:            Postgres-based job queue for now (don't add Redis yet)
```

**Key choices explained:**

- **Two backends, one database.** The Python agent pipeline writes to Postgres (decompose, research, validate, integrate). The TypeScript Express API reads from the same Postgres and serves data to the frontend. They share the DB, not code.
- **TypeScript API instead of FastAPI.** A secondary goal of this project is learning TypeScript fullstack (async/await, types, Express patterns, React). The API layer is where that learning happens. The Python pipeline doesn't change.
- Postgres over Neo4j. The graph is small enough that Postgres handles it fine. Avoiding a second database keeps complexity down.
- pgvector for element similarity. Used to dedupe similar element names without a separate vector store.
- Don't add Redis or background job systems. Postgres-based queue is enough for v1.

---

## Repository Structure

```
music-lineage/
├── docker-compose.yml         # Postgres 15 + pgvector
├── db/init.sql                # Canonical schema (single source of truth)
├── docs/
│   └── agent-specs.md         # I/O contracts for the 5 agents
├── backend/
│   ├── pyproject.toml
│   ├── src/
│   │   ├── config.py          # env vars, settings (pydantic-settings)
│   │   ├── db/
│   │   │   ├── session.py     # SQLAlchemy engine + session factory
│   │   │   └── models.py      # ORM models (Node, Element, NodeElement, LineageEdge, etc.)
│   │   ├── agents/
│   │   │   ├── decomposer.py
│   │   │   ├── researcher.py  # Gemini 2.5 Pro (default) or Sonnet
│   │   │   ├── validator.py   # Sonnet (default) or Gemini 2.5 Pro
│   │   │   ├── integrator.py  # Haiku + pg_trgm + embedding candidates
│   │   │   ├── editor.py
│   │   │   └── orchestrator.py
│   │   ├── prompts/             # markdown prompt files
│   │   │   ├── decomposer.md
│   │   │   ├── researcher.md
│   │   │   ├── researcher_gemini.md
│   │   │   ├── validator.md
│   │   │   ├── integrator.md
│   │   │   └── editor.md
│   │   └── services/
│   │       ├── llm.py           # Anthropic + Gemini wrappers with cost tracking
│   │       ├── embedding.py     # Gemini embedding for element matching
│   │       └── youtube.py       # YouTube Data API v3 for media_url
│   ├── scripts/
│   │   ├── run_pipeline.py      # Full orchestrator CLI (all agents end-to-end)
│   │   ├── run_decomposer.py    # Single-agent CLI
│   │   ├── run_researcher.py    # Single-agent CLI
│   │   ├── run_validator.py     # Single-agent CLI
│   │   ├── run_integrator.py    # Single-agent CLI
│   │   ├── run_editor.py        # Single-agent CLI
│   │   ├── add_seed_song.py     # Seed JSON loader (idempotent)
│   │   ├── apply_diff.py        # Apply a saved diff to the DB
│   │   ├── inspect_db.py        # Pretty-print graph state
│   │   ├── pipeline_stats.py    # Approval rate, cost, verdict breakdown
│   │   ├── clear_submissions.py # Reset submissions for fresh baseline
│   │   ├── test_llm.py          # Phase 0 LLM smoke test
│   │   └── test_db.py           # Phase 0 DB smoke test
│   └── tests/
├── api/                         # TypeScript Express API (phase 8)
│   ├── package.json
│   ├── tsconfig.json
│   └── src/
│       ├── index.ts             # Express app entry
│       ├── routes/
│       │   ├── graph.ts
│       │   ├── nodes.ts
│       │   ├── elements.ts
│       │   └── submissions.ts
│       ├── db/
│       │   └── client.ts        # Postgres connection
│       └── types/
│           └── index.ts         # TypeScript interfaces (Node, Element, Edge, etc.)
├── frontend/                    # React + Vite + TypeScript (phase 9)
│   ├── package.json
│   ├── tsconfig.json
│   └── src/
│       ├── api/
│       │   └── client.ts        # Typed API fetch calls
│       ├── components/
│       └── App.tsx
├── db/
│   └── init.sql                 # Canonical schema
├── seed/
│   └── songs/
│       └── _schema.md           # Seed JSON format docs (seeds deleted; pipeline creates nodes now)
├── output/diffs/                # Pipeline diff output (per-submission JSON)
├── docs/
│   └── agent-specs.md
└── README.md
```

The `api/` folder doesn't exist until phase 8. The `frontend/` folder doesn't exist until phase 9. Don't create them earlier.

---

## Graph Design — Multi-Type Nodes

**Decision (updated):** The graph supports four node types: **song**, **album**, **artist**, and **instrument**. This replaced the original songs-only design after phases 0–7 proved that real lineage chains naturally pass through non-song waypoints (instruments like the TR-808, artists who pioneered techniques like DJ Screw).

| Kind | Description | `artist` field | `year` field |
|---|---|---|---|
| `song` | A specific recording (default) | Artist/band | Release year |
| `album` | Album (when one track can't represent an innovation) | Artist/band | Release year |
| `artist` | Artist/producer (influence bridges or terminals) | null | null |
| `instrument` | Physical instrument or software | null | Invention year |

**Why multi-type works better than songs-only:**

- Techniques spread through people — a `technique_descent` edge from DJ Screw → chopped-and-screwed is more accurate than inventing a "representative song" for the technique's origin.
- Instruments ARE origin nodes. The TR-808 is an instrument, not a song. Forcing it into a song node was always a hack.
- Artist-to-artist `influenced_by` edges use a **relaxed evidence bar** — a Wikipedia statement like "Metro Boomin cites Lex Luger as an influence" is sufficient. This is well-sourced but doesn't fit the song-to-song model.
- Any node type can be terminal (origin). An artist who invented a technique, an instrument whose creation marks the start of a sound, or a foundational recording — all are valid chain endpoints.

**Edge types:**

| Edge type | Typical from → to | Element refs required? |
|---|---|---|
| `sampled` | song → song | Yes |
| `interpolated` | song → song | Yes |
| `covered` | song → song | Yes |
| `technique_descent` | song → song | Yes |
| `influenced_by` | artist → artist | No |
| `first_used_on` | instrument → song/album | No |
| `popularized_by` | instrument → artist | No |
| `stylistic_homage` | any → any | Optional |
| `parallel_evolution` | any → any | Optional |

**What makes an interesting edge (prioritized):**

| Lineage type | Interesting? | Sourceable? | Priority |
|---|---|---|---|
| Specific samples/sounds | Very | Very (WhoSampled, interviews) | Highest |
| Technology/instrument adoption | High | High (gear interviews, studio docs) | High |
| Technique crossing genres | Very high | Medium (journalism, documentaries) | High |
| Producer lineage (mentor → protégé) | High | Medium-high (interviews) | Medium |
| "Movement X influenced Y" | Low | Low (contested, fuzzy) | Skip |
| Cultural events | High in theory | Low (essayistic) | Skip |

The pipeline optimizes for one question per element: **"Where did this specific sound come from, and can you prove it?"**

---

Same as before — see the implementation doc. Build this in phase 0 because the agents need it for entity resolution.

```sql
-- (full schema in db/init.sql — the single source of truth)
-- nodes (song/album/artist/instrument), elements, node_elements,
-- lineage_edges, edge_sources, submissions, agent_runs
```

---

## Build Phases (Agent-First Order)

### Phase 0 — Foundation (3-5 days) ✅ DONE

Goal: Database exists, you can call LLMs from Python, basic project structure is in place.

Tasks:
1. Create the repo structure above (no frontend folder yet)
2. Set up Postgres locally (Docker compose works fine)
3. Write Alembic migrations for all tables (full schema from the implementation doc)
4. Set up Python project with anthropic and openai SDKs
5. Implement `services/llm.py` with cost tracking wrapper
6. Write `scripts/test_llm.py` that makes a real call to Claude and prints the response
7. Write `scripts/test_db.py` that connects, inserts a row, reads it back

Verification:
- `python scripts/test_llm.py "describe the TR-808"` returns a real response with logged cost
- `python scripts/test_db.py` confirms DB connection and CRUD works

**Critical:** No FastAPI yet. No frontend. You're building tools, not a web app.

---

### Phase 1 — Manual Seed via Scripts (3-5 days) ✅ DONE

Goal: Add 10-15 seed songs to the database via CLI scripts. This gives the agents something to integrate against.

Tasks:
1. Write `scripts/add_seed_song.py` that takes a JSON file describing a song with its elements and lineage edges and writes it all to the DB
2. Create JSON files for 10-15 seed songs in `seed/songs/`. Pick foundational songs:
   - Roland TR-808 (origin node, year 1980)
   - James Brown "Funky Drummer" (1970, foundational drum break)
   - Kraftwerk "Numbers" (1981, electronic foundation)
   - Afrika Bambaataa "Planet Rock" (1982, hip-hop electronic fusion)
   - Cher "Believe" (1998, Auto-Tune popularization)
   - Kanye West "808s & Heartbreak" album-level (2008)
   - T-Pain track from 2007 era (melodic Auto-Tune)
   - 2-3 modern reference songs (current trap or pop)
3. For each seed song, manually research and document:
   - The 4-8 elements that characterize it
   - The lineage edges back to earlier seeds or to origin nodes
   - At least one source URL per edge with a real quote
4. Run the script to populate the DB
5. Write `scripts/inspect_db.py` to print the current graph (text output, not visual yet)

Verification:
- `python scripts/inspect_db.py` shows your 10-15 seed songs with their connections
- DB has ~50-80 lineage edges
- All edges have at least one source URL

**Critical:** This is editorial work, not coding. Take it seriously. The seeds are what the agents will integrate against. Bad seeds → bad agent outputs.

---

### Phase 2 — Element Decomposer Agent (1 week) ✅ DONE

Goal: Get the first agent working well on real songs.

Tasks:
1. Implement `agents/decomposer.py` according to the Agent 1 spec
2. Write the initial prompt in `prompts/decomposer.md`
3. Write `scripts/run_decomposer.py` that takes a song title + artist as CLI args and prints the decomposer output
4. Test on 5 of your seed songs (which you've already manually decomposed):
   - Run the agent
   - Compare its elements to your manual elements
   - How close is it? Where does it miss?
5. Iterate on the prompt until output is reliably good
6. Test on 5 songs NOT in the seed corpus (modern songs you know well)
7. Decision point: is the decomposer producing usable output? If not, more prompt iteration. If yes, move on.

Verification:
- Run decomposer on 10 songs (5 seed + 5 new). At least 70% of returned elements would also have appeared in your manual decomposition.
- Element names are specific enough to research (no "drums" or "vocals")
- Categories are correctly assigned

**Decision point:** if after a week of iteration the Decomposer can't reliably produce good elements, the project may not work. Reassess before continuing.

---

### Phase 3 — Lineage Researcher Agent (1-2 weeks) ✅ DONE

Goal: The hardest agent — research lineage chains for individual elements.

Tasks:
1. Implement `agents/researcher.py` according to the Agent 2 spec
2. Write the initial prompt in `prompts/researcher.md`
3. Wire up Anthropic's web_search and web_fetch tools
4. Write `scripts/run_researcher.py` that takes an element + song context and prints the lineage chain
5. Test on elements from your seed songs:
   - For an element where you know the lineage, does the agent reproduce it?
   - For an element where the lineage is contested, does the agent flag the contested nature?
6. Iterate heavily on prompts and tool use patterns
7. Pay attention to source quality — the agent should cite real URLs and the URLs should actually exist

Verification:
- Researcher produces 3-7 step chains on average
- 80%+ of cited URLs are real (don't 404)
- Chains terminate at sensible origin points
- Cost per call is in the expected range ($0.10-0.30)

**Watch for:** The Researcher will hallucinate sources. This is a major failure mode. The Validator (next phase) is what catches this, but you should still verify some sources by hand to know how often it happens.

---

### Phase 4 — Source Validator Agent (1 week) ✅ DONE

Goal: Cross-model validation that catches hallucinated sources and weak chains.

Tasks:
1. Implement `agents/validator.py` according to the Agent 3 spec
2. Use a different model family — start with GPT-5
3. Write the initial prompt in `prompts/validator.md`
4. Critical: the Validator MUST actually call web_fetch on every URL. Verify this in tests.
5. Write `scripts/run_validator.py` that takes a Researcher output and prints the validation result
6. Test cases to verify it works:
   - Feed it a chain with intentionally fake URLs → should mark them as url_dead
   - Feed it a chain where the URL exists but doesn't support the claim → should mark as claim_not_found
   - Feed it a chain with real, supporting URLs → should mark as verified
7. Run on 10-20 Researcher outputs and check the verification rate

Verification:
- Validator correctly identifies fake URLs (verify with intentional bad inputs)
- Validator catches at least 80% of weak claims
- Verification calls actually fetch URLs (check logs for real HTTP requests)

**Critical:** if the Validator just rubber-stamps things, the whole architecture falls apart. Tighten the prompt until it's actually adversarial.

---

### Phase 5 — Graph Integrator + Orchestrator (1 week) ✅ DONE

> **Note (2026-05-05):** Phase 5 was split during implementation. The Integrator (phase 5), Editor (phase 6), and Orchestrator (phase 7) are now separate phases. All complete. Additionally, the graph was expanded from songs-only to multi-type nodes (song, album, artist, instrument) during the phase 5–7 iteration cycle — see "Graph Design" section above.

Goal: Full pipeline running end-to-end via CLI. Outputs a structured diff to a file. Diff is reviewed manually before applying.

Tasks:
1. Implement `agents/integrator.py` according to the Agent 4 spec
2. Implement match-candidate fetching: given a chain, query DB for candidate matches using fuzzy text matching and pgvector similarity on element embeddings
3. Implement `agents/orchestrator.py` (plain code, no LLM)
4. Write `scripts/run_pipeline.py` that takes a song title + artist and runs the full pipeline:
   - Fetch song context
   - Decompose
   - Research (parallel for each element)
   - Validate
   - Integrate
   - Output diff to `output/diffs/{submission_id}.json`
5. Write `scripts/apply_diff.py` that takes a reviewed diff and applies it to the DB
6. Run pipeline on 5-10 new songs end-to-end

Verification:
- Pipeline runs to completion on real songs
- Diff is structurally correct (refers to existing entities by ID, new entities by reference)
- After applying diffs, the graph grows correctly
- Manual review of 5 diffs: would you have approved them? If not, what would have stopped them?

**Decision point:** if at this stage the pipeline outputs are 70%+ approvable, the project works. If the rejection rate is too high, the prompts or architecture need rethinking.

---

### Phase 6 — Editor / Critic Agent (3-5 days) ✅ DONE

Goal: Automated review that approves clean diffs and flags problematic ones.

Tasks:
1. Implement `agents/editor.py` according to the Agent 5 spec
2. Make sure the prompt is genuinely adversarial — tell it to find fault
3. Test on 10 of the diffs from phase 5 — does the Editor approve the ones you'd approve, and reject the ones you'd reject?
4. Calibrate: if the Editor approves bad diffs, tighten. If it rejects everything, loosen.
5. Wire the Editor into the orchestrator
6. The pipeline now auto-applies diffs the Editor approves and flags the rest for human review

Verification:
- Editor's approval rate matches your manual approval rate within 20%
- Editor's flagged-for-review reasons are usually legitimate concerns

**At this point: the agent pipeline is complete.** You have a system that can take a song, research its lineage, validate sources, integrate into the graph, review for quality, and apply changes — all from a CLI. No web UI yet.

---

### Phase 7 — Validate the Whole System with Real Submissions (1-2 weeks) ✅ DONE

Goal: Stress-test the agent pipeline on a wide variety of songs to find failure modes before building UI on top of it.

Results (2026-05-07): 8 batch runs across ~70 songs. Final metrics:
- **68% element auto-approval rate** (above 60% target)
- **0% rejection rate** — all needs_review items are borderline, not garbage
- **Cost: ~$0.55-0.70/song** (3 elements, past free grounding tier)
- Common failure modes identified and documented (session musician credits, generic drum patterns, music theory labels)
- Decision: **Proceed to Phase 8.** The pipeline works.

Key optimizations applied during validation:
- Gemini 2.5 Pro confirmed as Researcher (cheaper, equal quality to Sonnet)
- Gemini 2.5 Flash as Validator (url_context for paywall bypass, cheaper)
- Decomposer prefetch filters session musician credits
- Auto-approve bypass when Validator fully verifies all sources
- Editor defers to Validator on technique_descent chains
- Contextual confidence tier for landmark nodes

---

### Phase 8 — TypeScript API Layer (1-2 weeks) ⬅️ NEXT

Goal: Build the Express + TypeScript API that reads from the same Postgres the Python pipeline writes to. This is where TypeScript learning begins.

**Why TypeScript here (not Python/FastAPI):** A secondary goal of this project is learning TypeScript fundamentals — async/await, types, fullstack patterns. The API layer is the right place to learn because it's pure CRUD + graph queries, not LLM orchestration. The Python agent pipeline stays as-is.

Tasks:
1. Create `api/` folder at repo root. Set up Node.js + TypeScript + Express project (`package.json`, `tsconfig.json`)
2. Define TypeScript interfaces for songs, elements, edges, submissions (mirrors the Postgres schema)
3. Set up a Postgres client (e.g., `pg` or `postgres.js`) with typed queries
4. Create API routes:
   - `GET /api/graph` — returns nodes + edges for visualization
   - `GET /api/songs/:id` — song detail with elements and edges
   - `GET /api/elements/:id` — element detail with lineage connections
   - `POST /api/submissions` — accepts song title + artist, inserts a submission row for the Python pipeline to pick up
   - `GET /api/submissions/:id` — returns pipeline status and result
5. Learn and apply async/await patterns for all DB queries
6. Test all endpoints with curl or a REST client
7. Wire the Python orchestrator to poll for `queued` submissions (or keep using CLI — the API just inserts rows)

Verification:
- `GET /api/graph` returns the seed corpus as JSON
- `GET /api/songs/:id` returns a song with its elements and edges
- TypeScript compiler catches type errors (no `any` escape hatches)
- You understand how async/await works in Express route handlers

**Learning milestones in this phase:**
- Writing TypeScript interfaces from scratch
- Understanding `async (req, res) => {}` patterns
- Connecting to Postgres from Node.js
- Error handling with try/catch in async functions

#### Phase 8 extension — Recursive Graph Expansion

**Vision:** A submission doesn't just add one song's lineage. Every new song node the Integrator creates (a previously-unknown ancestor) becomes a candidate for its own pipeline run, expanding the tree backward automatically until all branches reach known seeds or documented origins.

**How it works:**
1. After `apply_diff()` commits a new song node that was `create_new` (not a seed), enqueue it as a candidate for recursive expansion.
2. The Orchestrator checks: is this song already a fully-researched node (has outgoing lineage edges)? If yes, skip. If no, submit it to the full Decomposer → Researcher → Validator → Integrator → Editor pipeline.
3. **Termination anchors:** Any song already in the DB (seed corpus or previously researched) stops the recursion — its lineage is already known. Songs with `song_kind = "instrument"` also terminate (instruments are origins by definition).
4. **Cost guard:** Add a `max_depth` parameter (default 3) and a `tree_budget_usd` cap per root submission. Abort recursive expansion when either limit is hit; log the cutoff in the submission record.
5. **Cycle prevention:** Track the set of song IDs touched in the current recursive run; never re-enqueue a song already in the set.

**When to build:** After phase 8 API validation — only if the single-level pipeline is hitting 60%+ approval rate. The recursive mode multiplies costs by depth, so quality must be proven first.

**CLI preview (future):**
```bash
python scripts/run_pipeline.py "Heartless" "Kanye West" --recursive --max-depth 3 --tree-budget 15.00
```

---

### Phase 9 — Frontend Visualization (2-3 weeks)

Goal: Build the React + TypeScript frontend that talks to the Express API.

Tasks:
1. Create the `frontend/` folder, set up React + Vite + TypeScript
2. Build the API client (`frontend/src/api/client.ts`) — typed fetch calls to your Express API
3. Learn React hooks: useState, useEffect for data fetching
4. Implement the main graph component (Sigma.js or d3-force)
5. Build the song detail panel (click a node → see its elements and edges)
6. Build the element view (follow one element's lineage chain)
7. Build the source citation display (show where each edge's claim comes from)
8. Build the submission form (POST to /api/submissions)
9. Build a simple progress indicator (poll GET /api/submissions/:id)

Verification:
- Visit the frontend, see the seed graph rendered
- Submit a song, watch the pipeline progress, see it appear in the graph
- Click around — songs, elements, sources all explorable
- TypeScript types flow from API response to React component props

**Learning milestones in this phase:**
- React component lifecycle (useEffect for fetching, useState for local state)
- TypeScript generics (typed API responses)
- Event handling and conditional rendering
- Graph visualization libraries (real challenge — callbacks, DOM manipulation)

---

### Phase 10 — Seed Corpus Expansion + Polish (2-3 weeks)

Goal: Bring the seed corpus to ~150 songs. Polish the UX.

Tasks:
1. Expand seed corpus across the popular music tradition (rock, soul, funk, hip-hop, electronic, R&B)
2. Refine graph visualization (force layout tuning, coloring by genre/era, filters)
3. Add chronological view toggle
4. Add element-thread highlighting
5. Performance optimization for large graphs
6. Mobile responsive layout

Verification:
- 150 seed songs in the graph
- Graph performs well at this size
- You'd be comfortable showing the URL to a music writer

---

### Phase 11 — Soft Launch (ongoing)

Goal: Real users, real feedback, real iteration.

Tasks:
1. Open to a small beta group (10-20 music nerds you know)
2. Monitor real submission failures
3. Iterate on prompts based on failure patterns
4. Add user flagging system for incorrect edges
5. Adjust rate limits based on usage
6. Decide on monetization or sustained funding

---

## Why This Phasing Is Better

The original phasing built infrastructure first (database, frontend, admin tools) before validating the AI risk. You'd spend 4-5 weeks before knowing whether the agents actually work.

This phasing tests the riskiest assumption first. By end of phase 7 (~6 weeks of part-time work), you have an answer to: "Do the agents produce good lineage chains?"

If yes → the rest is straightforward execution. Backend, frontend, polish.

If no → you stopped early and learned what's wrong before sinking more time in.

The downside: nothing visible to show until phase 9. You'll be running CLI scripts and reading JSON output for the first 6+ weeks. That's psychologically harder than seeing visual progress, but it's the right tradeoff for a project where the AI quality is the central question.

To make this less painful, do these things:

**Build the inspect_db.py script in phase 1 to be visually appealing.** Even though it's CLI, make it print the graph nicely with colors, structure, etc. Something you'd be okay looking at for weeks.

**Make scripts/run_pipeline.py have rich output.** Show each stage's progress, costs running, agent reasoning. Make the CLI itself feel like a product.

**Track metrics from phase 2 onward.** Number of seed songs, number of edges, number of successful pipeline runs, cost per run. Watching numbers go up provides progress signal even without visual UI.

**Resist the urge to start the frontend early.** It will feel like avoiding the hard problem to "just get a basic frontend up." Don't. The frontend is a 2-3 week distraction if the agents don't work.

---

## Decision Points

Three explicit decision points where you should reassess whether to continue:

**End of phase 2 (Decomposer working):** Does the Decomposer reliably produce good elements? If not after a week of iteration, this might not work.

**End of phase 5 (full CLI pipeline working):** Does the pipeline produce approvable diffs more than half the time? If not, the agent architecture has issues.

**End of phase 7 (real-world validation):** Does the system handle a wide variety of submissions well? If 60%+ of submissions produce approvable output, you're good. If <40%, there's a fundamental problem that won't be fixed by adding UI.

These decision points exist for a reason: you've been burnt by a project that didn't work, and the antidote is structured exit ramps so you find out early instead of late.

---

## Specific Instructions for Coding with AI Help

Same as before — Claude Code as primary driver, Cursor for inline edits, web Claude/ChatGPT for planning. See full guidance in the original implementation plan.

Key adjustments for this agent-first phasing:

**Have Claude Code read this entire plan before you start each phase.** When starting phase 2, tell it: "We're starting phase 2. Read docs/agent-specs.md section 'Agent 1' and implement the Element Decomposer." It does much better with this context.

**Iterate prompts in markdown files separately from code.** This becomes especially important in agent-first development because you'll be tweaking prompts a lot in phases 2-7.

**Write scripts/run_X.py for each agent as you build it.** These become your testing tools and your debugging tools throughout the rest of the project.

**Cost-track from day one.** In phases 2-7 you'll be running pipelines repeatedly to test. Easy to spend $50-100 on iteration alone if you're not watching.

---

## What You're Committing To (Revised)

**Dual goals:** Ship a working music lineage graph AND learn TypeScript fullstack development by building the API + frontend yourself.

Realistic time estimate part-time (10-15 hours/week):

- Phases 0-7 (agent pipeline validated): 6-8 weeks — Python only
- Phase 8 (TypeScript API): 1-2 weeks — first real TS code
- Phases 9-11 (frontend + launch): 5-7 weeks — React + TS
- Total to public launch: 12-17 weeks

Realistic budget:
- Phases 0-7: $200-400 in API costs (lots of iteration)
- Phases 8+: $50-150/month after launch

The hardest moments will be:
- Phase 2 — when the Decomposer's first outputs are mediocre and you doubt the project
- Phase 4 — when the Validator either rubber-stamps or rejects everything
- Phase 7 — when you stress-test and find unexpected failure modes

If you make it through phase 7 with good numbers, the rest is execution. The unknowns are mostly in agent quality, which you'll have answered by then.

Good luck. This is the right way to de-risk it.
