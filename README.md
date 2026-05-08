# Music Lineage

Agent-driven graph of musical lineage — songs decomposed into elements, elements traced back to origin nodes (instruments like the TR-808, artists like DJ Screw, foundational recordings like "Funky Drummer") by an LLM pipeline with cross-model source validation. The graph supports four node types: **song**, **album**, **artist**, and **instrument**.

**Status:** Pipeline complete and validated (68% auto-approval rate across ~70 songs). Next: TypeScript API layer (phase 9).

Plan: [music-lineage-implementation-v2.md](music-lineage-implementation-v2.md). Schema: [db/init.sql](db/init.sql). Agent specs: [docs/agent-specs.md](docs/agent-specs.md).

## Setup

Prerequisites: Docker Desktop, Python 3.11+, an Anthropic API key, a Google API key (for Gemini Researcher + embeddings).

```bash
# 1. Configure env
cp .env.example .env
# edit .env: paste ANTHROPIC_API_KEY, GOOGLE_API_KEY, optionally YOUTUBE_API_KEY

# 2. Start Postgres + pgvector
docker compose up -d
docker compose logs postgres   # confirm "database system is ready to accept connections"

# 3. Install Python deps (from the backend/ dir)
cd backend
python -m venv .venv
. .venv/Scripts/activate        # Windows bash; on PowerShell: .venv\Scripts\Activate.ps1
pip install -e .

# 4. Verify
python scripts/test_db.py
python scripts/test_llm.py "describe the TR-808 in two sentences"
```

`test_db.py` should print connection info, both extensions present (pg_trgm, vector), and a successful insert/read/delete cycle.
`test_llm.py` should print a Sonnet response plus token + cost line.

## Running the pipeline

```bash
cd backend
. .venv/Scripts/activate

# Full pipeline (Gemini researcher + Sonnet validator by default)
python scripts/run_pipeline.py "Heartless" "Kanye West" --year 2008
python scripts/run_pipeline.py "Believe" "Cher" --year 1998 --max-elements 2

# Individual agents
python scripts/run_decomposer.py "Heartless" "Kanye West" --year 2008
python scripts/run_researcher.py --song heartless --element heartless-ammonia-avenue-loop
python scripts/run_validator.py --input heartless_ammonia_chain.json

# Inspect the graph
python scripts/inspect_db.py                      # full graph
python scripts/inspect_db.py --node <slug>        # one node's neighborhood

# Pipeline stats
python scripts/pipeline_stats.py
```

See [CLAUDE.md](CLAUDE.md) for full command reference.

## Resetting the database

Schema lives in [db/init.sql](db/init.sql) and is applied **once** by Postgres on first container init. The data lives in a bind mount (`./db/data`), not a Docker named volume — `docker compose down -v` does NOT wipe it. To reset:

```bash
docker compose down && rm -rf db/data && docker compose up -d
```

## Repo structure

```
.
├── docker-compose.yml         # Postgres 15 + pgvector
├── db/init.sql                # Canonical schema (single source of truth)
├── docs/
│   └── agent-specs.md         # I/O contracts for the 5 agents
├── backend/
│   ├── pyproject.toml
│   ├── src/
│   │   ├── config.py          # env vars, settings
│   │   ├── db/                # SQLAlchemy models + session
│   │   ├── agents/            # decomposer, researcher, validator, integrator, editor, orchestrator
│   │   ├── prompts/           # markdown prompt files (iterate without touching code)
│   │   └── services/          # llm.py, embedding.py, youtube.py
│   └── scripts/               # CLI tools: run_pipeline, inspect_db, pipeline_stats, etc.
├── api/                       # TypeScript Express API (phase 9 — next)
├── seed/songs/                # Seed JSON format docs (seeds deleted; pipeline creates nodes now)
├── output/diffs/              # Pipeline diff output (per-submission JSON)
└── music-lineage-implementation-v2.md
```

The `api/` and `frontend/` folders don't exist until phases 8-9 — see the plan.
