CREATE TABLE IF NOT EXISTS zhizheng.import_batches (
    batch_id uuid PRIMARY KEY,
    source_sha256 text NOT NULL,
    committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    restored_at timestamptz,
    counts jsonb NOT NULL,
    created_chapters jsonb NOT NULL,
    created_textbooks jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS zhizheng.import_changes (
    batch_id uuid NOT NULL REFERENCES zhizheng.import_batches(batch_id),
    chunk_id text NOT NULL,
    previous_row jsonb,
    imported_row jsonb NOT NULL,
    PRIMARY KEY (batch_id, chunk_id)
);
