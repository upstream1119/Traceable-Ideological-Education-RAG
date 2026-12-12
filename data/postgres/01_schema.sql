BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS zhizheng;

CREATE TABLE IF NOT EXISTS zhizheng.textbooks (
    textbook_id text PRIMARY KEY,
    title text NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS zhizheng.chapters (
    chapter_id text PRIMARY KEY,
    textbook_id text NOT NULL REFERENCES zhizheng.textbooks (textbook_id),
    title text NOT NULL,
    UNIQUE (textbook_id, title)
);

CREATE TABLE IF NOT EXISTS zhizheng.chunks (
    chunk_id text PRIMARY KEY,
    chapter_id text NOT NULL REFERENCES zhizheng.chapters (chapter_id),
    title text NOT NULL,
    body text NOT NULL,
    section_path text NOT NULL,
    pdf_page text,
    embedding_snapshot text NOT NULL,
    embedding_input_sha256 text NOT NULL,
    embedding vector(512) NOT NULL
);

CREATE INDEX IF NOT EXISTS chunks_chapter_idx ON zhizheng.chunks (chapter_id);
COMMIT;
