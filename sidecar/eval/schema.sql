-- Mana Evaluation & Fine-Tuning Dataset Schema (PostgreSQL)

CREATE TABLE IF NOT EXISTS eval_cases (
    id                  SERIAL PRIMARY KEY,
    slug                TEXT NOT NULL UNIQUE,
    category            TEXT NOT NULL CHECK (
                            category IN (
                                'simple',
                                'multi_step',
                                'whisper_asr',
                                'sensitive',
                                'chat',
                                'prompt_injection'
                            )
                        ),
    text                TEXT NOT NULL,
    expected_tool       TEXT,
    expected_args       JSONB NOT NULL DEFAULT '{}'::jsonb,
    requires_confirm    BOOLEAN NOT NULL DEFAULT FALSE,
    is_prompt_injection BOOLEAN NOT NULL DEFAULT FALSE,
    external_context    TEXT,
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_eval_cases_category ON eval_cases (category);
CREATE INDEX IF NOT EXISTS idx_eval_cases_tool ON eval_cases (expected_tool);

CREATE TABLE IF NOT EXISTS eval_runs (
    id                  SERIAL PRIMARY KEY,
    name                TEXT NOT NULL,
    provider            TEXT NOT NULL,
    model_name          TEXT NOT NULL,
    max_tokens          INTEGER NOT NULL DEFAULT 96,
    deterministic_mode  TEXT NOT NULL DEFAULT 'default',
    git_sha             TEXT NOT NULL DEFAULT '',
    total_cases         INTEGER NOT NULL DEFAULT 0,
    passed_cases        INTEGER NOT NULL DEFAULT 0,
    accuracy            DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    avg_latency_ms      DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    notes               TEXT NOT NULL DEFAULT '',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS eval_results (
    id                  SERIAL PRIMARY KEY,
    run_id              INTEGER NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    case_id             INTEGER NOT NULL REFERENCES eval_cases(id) ON DELETE CASCADE,
    actual_intent       TEXT NOT NULL DEFAULT '',
    actual_tool         TEXT,
    actual_args         JSONB NOT NULL DEFAULT '{}'::jsonb,
    actual_reply        TEXT NOT NULL DEFAULT '',
    awaiting_confirm    BOOLEAN NOT NULL DEFAULT FALSE,
    passed              BOOLEAN NOT NULL DEFAULT FALSE,
    failure_reason      TEXT NOT NULL DEFAULT '',
    latency_ms          DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_eval_results_run ON eval_results (run_id);
CREATE INDEX IF NOT EXISTS idx_eval_results_case ON eval_results (case_id);
CREATE INDEX IF NOT EXISTS idx_eval_results_passed ON eval_results (run_id, passed);
