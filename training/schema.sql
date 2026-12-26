-- Mana Custom LLM Training Dataset & Runs Schema (PostgreSQL `mana` database)
-- Strictly separated from `eval_cases` to prevent train/eval data leakage.

CREATE TABLE IF NOT EXISTS training_examples (
    id              SERIAL PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE,
    category        TEXT NOT NULL CHECK (
                        category IN (
                            'single_tool',
                            'whisper_asr',
                            'multi_step_react',
                            'sensitive_confirm',
                            'gui_vision',
                            'prompt_injection_defense',
                            'persian_chat'
                        )
                    ),
    split           TEXT NOT NULL CHECK (split IN ('train', 'val')),
    user_text       TEXT NOT NULL,
    messages        JSONB NOT NULL,
    source          TEXT NOT NULL DEFAULT 'mana_generator_v1',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_training_examples_split ON training_examples (split);
CREATE INDEX IF NOT EXISTS idx_training_examples_category ON training_examples (category);

CREATE TABLE IF NOT EXISTS training_runs (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,
    base_model      TEXT NOT NULL,
    lora_r          INTEGER NOT NULL DEFAULT 16,
    epochs          DOUBLE PRECISION NOT NULL DEFAULT 3.0,
    train_samples   INTEGER NOT NULL DEFAULT 0,
    val_samples     INTEGER NOT NULL DEFAULT 0,
    final_loss      DOUBLE PRECISION,
    eval_run_id     INTEGER REFERENCES eval_runs(id) ON DELETE SET NULL,
    output_dir      TEXT NOT NULL DEFAULT '',
    output_gguf     TEXT NOT NULL DEFAULT '',
    notes           TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
