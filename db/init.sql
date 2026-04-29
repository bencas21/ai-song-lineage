-- This file is executed by Postgres on first container init (docker-compose mount).
-- It is the canonical phase-0 schema. The same DDL lives in docs/schema.sql for
-- documentation purposes — keep them in sync until Alembic is wired up in phase 1+.
--
-- To re-run after schema changes during phase 0:
--   docker compose down -v   # destroys volume, next 'up' re-runs init
--   docker compose up -d

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- songs ---------------------------------------------------------------------
CREATE TABLE songs (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    title           TEXT NOT NULL,
    artist          TEXT NOT NULL,
    year            INT,
    album           TEXT,
    kind            TEXT NOT NULL DEFAULT 'song'
                    CHECK (kind IN ('song', 'instrument', 'album', 'movement')),
    notes           TEXT,
    media_url       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX songs_artist_title_idx ON songs (artist, title);
CREATE INDEX songs_year_idx ON songs (year);

-- elements ------------------------------------------------------------------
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
    embedding       vector(1536),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX elements_name_trgm_idx ON elements USING gin (name gin_trgm_ops);
CREATE INDEX elements_embedding_idx ON elements USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
CREATE INDEX elements_category_idx ON elements (category);

-- song_elements -------------------------------------------------------------
CREATE TABLE song_elements (
    song_id         BIGINT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    element_id      BIGINT NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    role            TEXT,
    notes           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (song_id, element_id)
);
CREATE INDEX song_elements_element_idx ON song_elements (element_id);

-- submissions (declared before lineage_edges; FK target) --------------------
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

-- lineage_edges -------------------------------------------------------------
CREATE TABLE lineage_edges (
    id              BIGSERIAL PRIMARY KEY,
    from_song_id    BIGINT NOT NULL REFERENCES songs(id) ON DELETE RESTRICT,
    from_element_id BIGINT NOT NULL REFERENCES elements(id) ON DELETE RESTRICT,
    to_song_id      BIGINT NOT NULL REFERENCES songs(id) ON DELETE RESTRICT,
    to_element_id   BIGINT NOT NULL REFERENCES elements(id) ON DELETE RESTRICT,
    edge_type       TEXT NOT NULL
                    CHECK (edge_type IN (
                        'direct_sample',
                        'instrument_use',
                        'technique_descent',
                        'stylistic_homage',
                        'parallel_evolution'
                    )),
    confidence      TEXT NOT NULL DEFAULT 'medium'
                    CHECK (confidence IN ('low', 'medium', 'high')),
    is_contested    BOOLEAN NOT NULL DEFAULT false,
    rationale       TEXT,
    submission_id   BIGINT REFERENCES submissions(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX lineage_edges_from_idx ON lineage_edges (from_song_id, from_element_id);
CREATE INDEX lineage_edges_to_idx ON lineage_edges (to_song_id, to_element_id);
CREATE INDEX lineage_edges_submission_idx ON lineage_edges (submission_id);

-- edge_sources --------------------------------------------------------------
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

-- agent_runs ----------------------------------------------------------------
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
