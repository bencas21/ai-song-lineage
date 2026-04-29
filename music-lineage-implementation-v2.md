# Music Lineage Web — Implementation Plan & Agent Specs (Agent-First Version)

This is the build plan, restructured to validate the AI risk first. Build the agents and orchestration before any UI. If the agents can't produce good output, you find out in 2-3 weeks instead of 2-3 months.

This document assumes you've read the rough draft plan already.

---

## AI Tooling Decisions

### What model to use for what

There are three different uses of AI in this project, and they need different tools.

**For the agents (the production system):** Claude Sonnet for serious reasoning agents, Claude Haiku for cheap structural agents, with a different family for the validator. Specifically:

| Agent | Model | Why |
|-------|-------|-----|
| Element Decomposer | Claude Sonnet | Needs music knowledge + structured output; Sonnet is reliable on this |
| Lineage Researcher | Claude Sonnet with extended thinking + web search | Hardest task; needs synthesis across many sources |
| Source Validator | GPT-5 or Gemini 2.5 Pro | Different family from researcher to break shared bias; needs real web fetching |
| Graph Integrator | Claude Haiku | Pure structural/entity-resolution task; cheap |
| Editor / Critic | Claude Sonnet with hostile prompt | Needs strong reasoning to find subtle problems |
| Orchestrator | No LLM — plain code | Coordination, not reasoning |

The Validator using a different model family is genuinely important. If Researcher and Validator are both Claude, they share biases and the Validator will rubber-stamp what looks plausible to the Researcher. Cross-model validation is more rigorous.

**For coding assistance (your dev workflow):**

- **Claude Code** — best for substantial codebase work. Lives in your terminal, can read your whole project, makes coordinated changes across multiple files. This is your primary daily driver.
- **Cursor** — Claude or GPT-5 powered IDE. Better for in-editor work — autocomplete, inline edits, quick file-level changes. Good complement to Claude Code.
- **Claude.ai or ChatGPT** — for architecture discussions, debugging stuck problems, learning concepts, planning. Not for writing code that goes into the project.

A reasonable workflow: use Claude Code for actual implementation. Use Cursor for fast inline edits. Use the web Claude or ChatGPT for planning conversations.

### API access setup

You'll need:

1. **Anthropic API key** — for Claude Sonnet and Haiku in the agents. Get from console.anthropic.com.
2. **OpenAI or Google API key** — for the cross-model validator. Get from platform.openai.com or aistudio.google.com.
3. **Web search** — Anthropic's web search tool is built into the API. No separate key needed.

Set up a billing alert at a reasonable threshold (start with $100/month). API costs sneak up.

---

## Tech Stack — Final Decisions

```
Language:         Python 3.11+
Backend:          FastAPI (added in later phases)
Database:         Postgres 15+ (with pgvector for embedding similarity)
Frontend:         React + Vite + TypeScript (added in later phases)
Graph viz:        Sigma.js (added in later phases)
Styling:          Tailwind CSS (added in later phases)
LLM SDKs:         anthropic-python, openai-python
Web research:     Anthropic web_search + web_fetch tools
Hosting (dev):    Local Postgres, Python scripts
Hosting (prod):   Railway or Render for backend+db, Vercel for frontend (later)
Queue:            Postgres-based job queue for now (don't add Redis yet)
```

**Key choices explained:**

- Postgres over Neo4j. The graph is small enough that Postgres handles it fine. Avoiding a second database keeps complexity down.
- pgvector for element similarity. Used to dedupe similar element names without a separate vector store.
- Sigma.js over D3. Purpose-built for graph rendering. Defer this until you need it.
- Don't add Redis or background job systems. Postgres-based queue is enough for v1.

---

## Repository Structure

```
music-lineage/
├── backend/
│   ├── pyproject.toml
│   ├── src/
│   │   ├── config.py            # env vars, settings
│   │   ├── db/
│   │   │   ├── models.py        # SQLAlchemy models
│   │   │   ├── migrations/      # Alembic migrations
│   │   │   └── session.py
│   │   ├── agents/
│   │   │   ├── base.py          # base agent class, common helpers
│   │   │   ├── decomposer.py    # ElementDecomposer
│   │   │   ├── researcher.py    # LineageResearcher
│   │   │   ├── validator.py     # SourceValidator
│   │   │   ├── integrator.py    # GraphIntegrator
│   │   │   ├── editor.py        # EditorCritic
│   │   │   └── orchestrator.py  # Pipeline coordinator
│   │   ├── prompts/             # markdown prompt files
│   │   │   ├── decomposer.md
│   │   │   ├── researcher.md
│   │   │   ├── validator.md
│   │   │   ├── integrator.md
│   │   │   └── editor.md
│   │   ├── services/
│   │   │   ├── llm.py           # LLM client wrappers, cost tracking
│   │   │   ├── search.py        # web search helpers
│   │   │   └── graph_ops.py     # graph manipulation
│   │   └── main.py              # FastAPI app entry (added later)
│   ├── scripts/
│   │   ├── run_pipeline.py      # CLI to run the agent pipeline on a song
│   │   ├── add_seed_song.py     # CLI for manually adding seed entries
│   │   └── inspect_db.py        # CLI to inspect graph state
│   └── tests/
├── frontend/                    # NOT BUILT UNTIL PHASE 4
├── seed/
│   ├── songs/                   # one JSON per seed song
│   └── README.md
├── docs/
│   ├── architecture.md
│   ├── agent-specs.md
│   └── prompts/                 # prompt iteration history
└── README.md
```

The frontend folder doesn't exist until phase 4. Don't create it earlier or you'll be tempted to work on it.

---

## Database Schema

Same as before — see the implementation doc. Build this in phase 0 because the agents need it for entity resolution.

```sql
-- (full schema from previous doc)
-- songs, elements, song_elements, lineage_edges, edge_sources, submissions
-- See music-lineage-implementation.md for the complete SQL
```

---

## Build Phases (Agent-First Order)

### Phase 0 — Foundation (3-5 days)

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

### Phase 1 — Manual Seed via Scripts (3-5 days)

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

### Phase 2 — Element Decomposer Agent (1 week)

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

### Phase 3 — Lineage Researcher Agent (1-2 weeks)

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

### Phase 4 — Source Validator Agent (1 week)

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

### Phase 5 — Graph Integrator + Orchestrator (1 week)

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

### Phase 6 — Editor / Critic Agent (3-5 days)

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

### Phase 7 — Validate the Whole System with Real Submissions (1-2 weeks)

Goal: Stress-test the agent pipeline on a wide variety of songs to find failure modes before building UI on top of it.

Tasks:
1. Pick 30-50 real songs across different eras, genres, and complexity levels
2. Run the pipeline on each via the CLI
3. Track:
   - How many succeeded?
   - How many produced approvable output?
   - What were the common failure modes?
   - What's the actual cost per submission?
4. Iterate on prompts and orchestration based on findings
5. By end of phase, you should be able to claim: "X% of submitted songs produce approvable lineage chains."

Verification:
- 60%+ of submissions produce approvable diffs
- Cost per submission is sustainable for your budget
- Common failure modes are identified and documented

**This is the real test of feasibility.** If you make it through phase 7 with good numbers, the project works. The remaining phases are execution. If phase 7 reveals that the agents fundamentally can't produce good output at scale, you've spent ~6 weeks finding out instead of 6 months. That's the right outcome.

---

### Phase 8 — Backend API + Submission Pipeline (1 week)

Goal: Wrap the working agent pipeline in a real API. No frontend yet.

Tasks:
1. Add FastAPI to the project
2. Create `api/submissions.py` with `POST /submissions` (accepts song title + artist, kicks off pipeline as background job)
3. Create `api/submissions.py` with `GET /submissions/{id}` (returns pipeline status and result)
4. Create `api/graph.py` with endpoints for graph queries:
   - `GET /graph/full` — returns nodes + edges for visualization
   - `GET /songs/{id}` — song detail with elements and edges
   - `GET /elements/{id}` — element detail with lineage tree
5. Wire submissions to run the pipeline async via Postgres-based queue
6. Test all endpoints with curl

Verification:
- POST a song to /submissions, get a submission ID
- Poll GET /submissions/{id}, see status progression
- After completion, GET /graph/full returns the updated graph

---

### Phase 9 — Frontend Visualization (2-3 weeks)

Goal: Now that the backend works, build the user-facing graph experience.

Tasks:
1. Create the `frontend/` folder, set up React + Vite + TypeScript + Tailwind
2. Build the API client (`frontend/src/api/client.ts`)
3. Implement the main Sigma.js graph component
4. Build the song detail panel
5. Build the element view (follow one element's lineage)
6. Build the source citation popups
7. Build the submission form
8. Build the progress UI (shows pipeline stages in real time)

Verification:
- Visit the frontend, see the seed graph
- Submit a song, watch the pipeline progress, see it appear in the graph
- Click around — songs, elements, sources all explorable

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

Realistic time estimate part-time (10-15 hours/week):

- Phases 0-7 (agent pipeline validated): 6-8 weeks
- Phases 8-11 (full product launch): another 6-8 weeks
- Total to public launch: 12-16 weeks

Realistic budget:
- Phases 0-7: $200-400 in API costs (lots of iteration)
- Phases 8+: $50-150/month after launch

The hardest moments will be:
- Phase 2 — when the Decomposer's first outputs are mediocre and you doubt the project
- Phase 4 — when the Validator either rubber-stamps or rejects everything
- Phase 7 — when you stress-test and find unexpected failure modes

If you make it through phase 7 with good numbers, the rest is execution. The unknowns are mostly in agent quality, which you'll have answered by then.

Good luck. This is the right way to de-risk it.
