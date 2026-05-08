-- Music Lineage — database schema (Postgres 15+ with pgvector)
-- This is the canonical schema. Phase 0 generates Alembic migrations from these tables.
--
-- Conventions:
--   - All ids are bigserial. Public-facing references should use the `slug` column where present.
--   - Timestamps are timestamptz, default now().
--   - Soft deletes are not used; submissions/edges that get rejected stay in the DB with status fields.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;  -- for fuzzy text matching on element names

-- ─────────────────────────────────────────────────────────────────────────────
-- songs
-- A song or release. Some "songs" are actually instruments / pieces of gear
-- (e.g. Roland TR-808) — these are origin nodes with kind='instrument'.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE songs (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,             -- e.g. "kraftwerk-numbers-1981"
    title           TEXT NOT NULL,
    artist          TEXT NOT NULL,
    year            INT,                              -- release year, nullable for unknown
    album           TEXT,
    kind            TEXT NOT NULL DEFAULT 'song'
                    CHECK (kind IN ('song', 'instrument', 'album')),
    genres          TEXT[],                           -- e.g. ARRAY['hip-hop', 'soul'] — optional, for UI filtering
    notes           TEXT,                             -- editorial notes, optional
    media_url       TEXT,                             -- canonical "listen here" link (typically YouTube)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX songs_artist_title_idx ON songs (artist, title);
CREATE INDEX songs_year_idx ON songs (year);

-- ─────────────────────────────────────────────────────────────────────────────
-- elements
-- The musical/technical building blocks. "TR-808 kick", "Auto-Tune snap onset",
-- "Funky Drummer break", "808 sub-bass slide". Specificity matters — "drums"
-- is too vague to research.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE elements (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,                    -- e.g. "TR-808 kick drum"
    category        TEXT NOT NULL
                    CHECK (category IN (
                        'rhythm', 'melody', 'harmony', 'timbre',
                        'production', 'vocal', 'arrangement', 'lyric_motif',
                        'instrument', 'sample'
                    )),
    description     TEXT,                             -- 1-2 sentence definition
    embedding       vector(1536),                     -- for fuzzy match during integration
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX elements_name_trgm_idx ON elements USING gin (name gin_trgm_ops);
CREATE INDEX elements_embedding_idx ON elements USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
CREATE INDEX elements_category_idx ON elements (category);

-- ─────────────────────────────────────────────────────────────────────────────
-- song_elements
-- Which elements appear in which songs. A song typically has 4-8 elements.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE song_elements (
    song_id         BIGINT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    element_id      BIGINT NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    role            TEXT,                             -- e.g. "central", "background", "feature"
    notes           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (song_id, element_id)
);
CREATE INDEX song_elements_element_idx ON song_elements (element_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- submissions
-- One row per "user submitted a song; run the pipeline." Tracks pipeline
-- state, costs, and the final diff. This is also the audit log.
-- Declared before lineage_edges because lineage_edges.submission_id references it.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE submissions (
    id              BIGSERIAL PRIMARY KEY,
    song_title      TEXT NOT NULL,
    song_artist     TEXT NOT NULL,
    song_year_hint  INT,                              -- user can hint
    submitter       TEXT,                             -- email or anon, optional
    status          TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN (
                        'queued',
                        'decomposing', 'researching', 'validating',
                        'integrating', 'reviewing',
                        'awaiting_human', 'auto_approved', 'applied',
                        'rejected', 'failed'
                    )),
    -- per-stage outputs, stored as JSON for traceability
    decomposer_output  JSONB,
    researcher_output  JSONB,
    validator_output   JSONB,
    integrator_diff    JSONB,        -- the structured diff (what would be applied)
    editor_verdict     JSONB,        -- approve/reject + reasons
    -- cost tracking
    cost_usd_total     NUMERIC(8, 4) NOT NULL DEFAULT 0,
    cost_usd_by_agent  JSONB,        -- {"decomposer": 0.01, "researcher": 0.18, ...}
    -- failure handling
    error_message      TEXT,
    failed_stage       TEXT,
    -- timestamps
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ
);
CREATE INDEX submissions_status_idx ON submissions (status);
CREATE INDEX submissions_created_at_idx ON submissions (created_at DESC);

-- ─────────────────────────────────────────────────────────────────────────────
-- lineage_edges
-- Directed edge from a "child" use of an element to its "parent" use.
-- The edge says: "the use of element X in song A descends from the use of
-- element Y in song B."
--
-- from_/to_ refer to time direction: from = earlier (parent), to = later (child).
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE lineage_edges (
    id              BIGSERIAL PRIMARY KEY,
    from_song_id    BIGINT NOT NULL REFERENCES songs(id) ON DELETE RESTRICT,
    from_element_id BIGINT NOT NULL REFERENCES elements(id) ON DELETE RESTRICT,
    to_song_id      BIGINT NOT NULL REFERENCES songs(id) ON DELETE RESTRICT,
    to_element_id   BIGINT NOT NULL REFERENCES elements(id) ON DELETE RESTRICT,
    edge_type       TEXT NOT NULL
                    CHECK (edge_type IN (
                        'direct_sample',     -- literally sampled
                        'instrument_use',    -- uses the same instrument
                        'technique_descent', -- same technique, no direct sample
                        'stylistic_homage',  -- intentional reference
                        'parallel_evolution' -- related but not descended
                    )),
    confidence      TEXT NOT NULL DEFAULT 'medium'
                    CHECK (confidence IN ('low', 'medium', 'high')),
    is_contested    BOOLEAN NOT NULL DEFAULT false,   -- when scholars/sources disagree
    rationale       TEXT,                             -- 1-3 sentence why-this-edge
    submission_id   BIGINT REFERENCES submissions(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX lineage_edges_from_idx ON lineage_edges (from_song_id, from_element_id);
CREATE INDEX lineage_edges_to_idx ON lineage_edges (to_song_id, to_element_id);
CREATE INDEX lineage_edges_submission_idx ON lineage_edges (submission_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- edge_sources
-- Citations backing each lineage edge. An edge with zero verified sources
-- should not be auto-applied (Editor agent will flag).
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE edge_sources (
    id              BIGSERIAL PRIMARY KEY,
    edge_id         BIGINT NOT NULL REFERENCES lineage_edges(id) ON DELETE CASCADE,
    url             TEXT NOT NULL,
    source_type     TEXT NOT NULL
                    CHECK (source_type IN (
                        'interview', 'academic', 'journalism', 'documentary',
                        'liner_notes', 'wikipedia', 'fan_wiki', 'forum',
                        'video', 'other'
                    )),
    quote           TEXT,                             -- supporting excerpt
    author          TEXT,
    publication     TEXT,
    published_year  INT,
    -- Validator output
    validator_status TEXT NOT NULL DEFAULT 'unverified'
                    CHECK (validator_status IN (
                        'unverified',         -- not yet checked
                        'verified',           -- URL fetched, claim supported
                        'partial',            -- URL fetched, claim partially supported
                        'claim_not_found',    -- URL fetched, claim not present
                        'url_dead',           -- URL 404 / unreachable
                        'paywalled'           -- URL exists but unfetchable
                    )),
    validator_notes TEXT,
    validated_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX edge_sources_edge_idx ON edge_sources (edge_id);
CREATE INDEX edge_sources_status_idx ON edge_sources (validator_status);

-- ─────────────────────────────────────────────────────────────────────────────
-- agent_runs
-- Per-agent-call log. One submission triggers many agent_runs (one decomposer,
-- N researchers, N validators, etc.). Useful for debugging and cost analysis.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE agent_runs (
    id              BIGSERIAL PRIMARY KEY,
    submission_id   BIGINT REFERENCES submissions(id) ON DELETE CASCADE,
    agent_name      TEXT NOT NULL,                    -- 'decomposer', 'researcher', etc.
    model           TEXT NOT NULL,                    -- 'claude-sonnet-4-6', 'gemini-2.5-pro'
    input_summary   TEXT,                             -- short human-readable input
    output_json     JSONB,
    prompt_tokens   INT,
    completion_tokens INT,
    cost_usd        NUMERIC(8, 4),
    duration_ms     INT,
    error           TEXT,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at    TIMESTAMPTZ
);
CREATE INDEX agent_runs_submission_idx ON agent_runs (submission_id);
CREATE INDEX agent_runs_agent_idx ON agent_runs (agent_name);
