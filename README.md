# Music Lineage

Agent-driven graph of musical lineage — songs decomposed into elements, elements traced back to origin nodes (TR-808, "Funky Drummer", etc.) by an LLM pipeline with cross-model source validation.

Plan: [music-lineage-implementation-v2.md](music-lineage-implementation-v2.md). Schema: [docs/schema.sql](docs/schema.sql). Agent specs: [docs/agent-specs.md](docs/agent-specs.md).

## Phase 0 setup

Prerequisites: Docker Desktop, Python 3.11+, an Anthropic API key.

```bash
# 1. Configure env
cp .env.example .env
# edit .env and paste your ANTHROPIC_API_KEY

# 2. Start Postgres + pgvector
docker compose up -d
docker compose logs postgres   # confirm "database system is ready to accept connections"

# 3. Install Python deps (from the backend/ dir)
cd backend
python -m venv .venv
. .venv/Scripts/activate        # Windows bash; on PowerShell: .venv\Scripts\Activate.ps1
pip install -e .

# 4. Run the two phase 0 verification scripts
python scripts/test_db.py
python scripts/test_llm.py "describe the TR-808 in two sentences"
```

`test_db.py` should print connection info, both extensions present, and a successful insert/read/delete cycle.
`test_llm.py` should print a Sonnet response plus token + cost line.

## Resetting the database during phase 0

Schema lives in [db/init.sql](db/init.sql) and is applied **once** by Postgres on first container init. To reset after schema edits during phase 0:

```bash
docker compose down -v   # destroys the data volume
docker compose up -d     # next start re-runs init.sql
```

Once the schema stabilizes (phase 1+), this gets replaced with Alembic migrations.

## Repo structure

```
.
├── docker-compose.yml         # Postgres 15 + pgvector
├── db/init.sql                # phase-0 schema, mounted into Postgres on first init
├── docs/
│   ├── schema.sql             # canonical schema (kept in sync with db/init.sql)
│   └── agent-specs.md         # I/O contracts for the 5 agents
├── backend/
│   ├── pyproject.toml
│   ├── src/
│   │   ├── config.py          # env var loader (pydantic-settings)
│   │   ├── db/
│   │   │   ├── session.py     # SQLAlchemy engine + session factory
│   │   │   └── models.py      # ORM models for every table
│   │   └── services/
│   │       └── llm.py         # Anthropic + Gemini wrappers with cost tracking
│   └── scripts/
│       ├── test_llm.py        # phase 0 LLM smoke test
│       └── test_db.py         # phase 0 DB smoke test
├── seed/songs/                # phase 1 seed JSONs go here
└── music-lineage-implementation-v2.md
```

The frontend folder is intentionally absent until phase 9 — see the plan.
