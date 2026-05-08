-- This file is executed by Postgres on first container init (docker-compose mount).
-- It is the canonical schema. This is the single source of truth.
--
-- To re-run after schema changes:
--   docker compose down && rm -rf db/data && docker compose up -d
-- WARNING: `down -v` does NOT wipe the DB (data is a bind mount, not a named volume).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- nodes (formerly "songs") ----------------------------------------------------
-- Every graph entity: songs, albums, artists, instruments.
CREATE TABLE nodes (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,          -- display name for all types
    artist          TEXT,                   -- nullable: instruments/artists don't have one
    year            INT,
    album           TEXT,
    kind            TEXT NOT NULL DEFAULT 'song'
                    CHECK (kind IN ('song', 'album', 'artist', 'instrument')),
    description     TEXT,                   -- standalone one-liner for frontend display
    metadata        JSONB,                  -- type-specific fields (producer, manufacturer, etc.)
    genres          TEXT[],
    notes           TEXT,
    media_url       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX nodes_title_trgm_idx ON nodes USING gin (title gin_trgm_ops);
CREATE INDEX nodes_artist_title_idx ON nodes (artist, title);
CREATE INDEX nodes_year_idx ON nodes (year);
CREATE INDEX nodes_kind_idx ON nodes (kind);

-- elements --------------------------------------------------------------------
CREATE TABLE elements (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,
    category        TEXT NOT NULL
                    CHECK (category IN (
                        'rhythm', 'melody', 'harmony', 'timbre',
                        'production', 'vocal', 'arrangement', 'lyric_motif',
                        'instrument', 'sample'
                    )),
    description     TEXT,
    embedding       vector(3072),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX elements_name_trgm_idx ON elements USING gin (name gin_trgm_ops);
-- Note: embedding index omitted — pgvector caps at 2000 dims for ivfflat/hnsw,
-- but gemini-embedding-001 uses 3072. Sequential scan is fine for <10k elements.
-- CREATE INDEX elements_embedding_idx ON elements USING hnsw (embedding vector_cosine_ops);
CREATE INDEX elements_category_idx ON elements (category);

-- node_elements (formerly "song_elements") ------------------------------------
-- Links songs/albums to their elements. Artists and instruments are not decomposed.
CREATE TABLE node_elements (
    node_id         BIGINT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
    element_id      BIGINT NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    role            TEXT,
    notes           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (node_id, element_id)
);
CREATE INDEX node_elements_element_idx ON node_elements (element_id);

-- submissions (declared before lineage_edges; FK target) ----------------------
CREATE TABLE submissions (
    id              BIGSERIAL PRIMARY KEY,
    song_title      TEXT NOT NULL,
    song_artist     TEXT NOT NULL,
    song_year_hint  INT,
    submitter       TEXT,
    status          TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN (
                        'queued',
                        'decomposing', 'researching', 'validating',
                        'integrating', 'reviewing',
                        'awaiting_human', 'auto_approved', 'applied',
                        'rejected', 'failed'
                    )),
    decomposer_output  JSONB,
    researcher_output  JSONB,
    validator_output   JSONB,
    integrator_diff    JSONB,
    editor_verdict     JSONB,
    research_context   JSONB,
    cost_usd_total     NUMERIC(8, 4) NOT NULL DEFAULT 0,
    cost_usd_by_agent  JSONB,
    error_message      TEXT,
    failed_stage       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at      TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ
);
CREATE INDEX submissions_status_idx ON submissions (status);
CREATE INDEX submissions_created_at_idx ON submissions (created_at DESC);

-- lineage_edges ---------------------------------------------------------------
-- Edges point from ancestor (older) to descendant (newer).
-- Element refs are nullable: artist-to-artist influence edges have no element.
CREATE TABLE lineage_edges (
    id              BIGSERIAL PRIMARY KEY,
    from_node_id    BIGINT NOT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
    from_element_id BIGINT REFERENCES elements(id) ON DELETE RESTRICT,
    to_node_id      BIGINT NOT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
    to_element_id   BIGINT REFERENCES elements(id) ON DELETE RESTRICT,
    edge_type       TEXT NOT NULL
                    CHECK (edge_type IN (
                        'sampled',
                        'interpolated',
                        'covered',
                        'technique_descent',
                        'influenced_by',
                        'first_used_on',
                        'popularized_by',
                        'stylistic_homage',
                        'parallel_evolution'
                    )),
    confidence      TEXT NOT NULL DEFAULT 'medium'
                    CHECK (confidence IN ('low', 'medium', 'high', 'contextual')),
    is_contested    BOOLEAN NOT NULL DEFAULT false,
    rationale       TEXT,
    submission_id   BIGINT REFERENCES submissions(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX lineage_edges_from_idx ON lineage_edges (from_node_id);
CREATE INDEX lineage_edges_to_idx ON lineage_edges (to_node_id);
CREATE INDEX lineage_edges_submission_idx ON lineage_edges (submission_id);

-- edge_sources ----------------------------------------------------------------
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
    quote           TEXT,
    author          TEXT,
    publication     TEXT,
    published_year  INT,
    validator_status TEXT NOT NULL DEFAULT 'unverified'
                    CHECK (validator_status IN (
                        'unverified', 'verified', 'partial',
                        'claim_not_found', 'url_dead', 'paywalled'
                    )),
    validator_notes TEXT,
    validated_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX edge_sources_edge_idx ON edge_sources (edge_id);
CREATE INDEX edge_sources_status_idx ON edge_sources (validator_status);

-- agent_runs ------------------------------------------------------------------
CREATE TABLE agent_runs (
    id              BIGSERIAL PRIMARY KEY,
    submission_id   BIGINT REFERENCES submissions(id) ON DELETE CASCADE,
    agent_name      TEXT NOT NULL,
    model           TEXT NOT NULL,
    input_summary   TEXT,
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
