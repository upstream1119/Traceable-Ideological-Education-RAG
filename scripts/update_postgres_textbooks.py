"""Apply a batch of complete textbook chunk records to the local PostgreSQL library."""

import argparse
from base64 import b64encode
import json
from pathlib import Path
import sys
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

import numpy as np

from prepare_postgres_textbooks import ROOT, build_embedding_text, build_row, digest, import_sql
from src.retriever.postgres_textbooks import TextbookStoreUnavailable, run_textbook_psql


ENCODER = "http://127.0.0.1:18196"
FIELDS = ("chapter_id", "title", "body", "section_path", "pdf_page",
          "embedding_snapshot", "embedding_input_sha256")

# Recheck revisions under a write lock. Encoding happens outside the transaction.
CHECK_REVISIONS = """
SET LOCAL lock_timeout = '5s';
LOCK TABLE zhizheng.chunks IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM textbook_rows r
        LEFT JOIN zhizheng.chunks saved ON saved.chunk_id = r.d->>'chunk_id'
        WHERE saved.xmin::text IS DISTINCT FROM r.d->>'expected_revision'
    ) THEN
        RAISE EXCEPTION 'Textbook chunk changed during preparation; retry the batch';
    END IF;
    IF EXISTS (
        SELECT 1 FROM zhizheng.chunks saved
        WHERE saved.embedding_snapshot <> (SELECT d->>'embedding_snapshot' FROM textbook_rows LIMIT 1)
    ) THEN
        RAISE EXCEPTION 'Incompatible textbook embedding snapshot';
    END IF;
END $$;
"""

HISTORY_SCHEMA = ROOT / "data/postgres/02_import_history.sql"

SAVE_BEFORE = """
CREATE TEMP TABLE history_before ON COMMIT DROP AS
SELECT r.d->>'chunk_id' AS chunk_id, to_jsonb(saved) AS previous_row
FROM textbook_rows r LEFT JOIN zhizheng.chunks saved ON saved.chunk_id = r.d->>'chunk_id';
CREATE TEMP TABLE history_catalog ON COMMIT DROP AS
SELECT
    COALESCE(jsonb_agg(DISTINCT r.d->>'chapter_id') FILTER (WHERE s.chapter_id IS NULL), '[]') AS chapters,
    COALESCE(jsonb_agg(DISTINCT r.d->>'textbook_id') FILTER (WHERE t.textbook_id IS NULL), '[]') AS textbooks
FROM textbook_rows r
LEFT JOIN zhizheng.chapters s ON s.chapter_id = r.d->>'chapter_id'
LEFT JOIN zhizheng.textbooks t ON t.textbook_id = r.d->>'textbook_id';
"""

SAVE_AFTER = """
INSERT INTO zhizheng.import_batches (batch_id, source_sha256, counts, created_chapters, created_textbooks)
SELECT :'batch_id'::uuid, :'source_sha256',
       convert_from(decode(:'counts_b64', 'base64'), 'UTF8')::jsonb, chapters, textbooks
FROM history_catalog;
INSERT INTO zhizheng.import_changes
SELECT :'batch_id'::uuid, previous.chunk_id, previous.previous_row, to_jsonb(saved)
FROM history_before previous JOIN zhizheng.chunks saved USING (chunk_id);
"""


def read_batch(raw):
    chunks = {}
    for line_no, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        chunk = json.loads(line)
        if not isinstance(chunk, dict) or any(
            not isinstance(chunk.get(key), str) or not chunk[key].strip()
            for key in ("id", "title", "text")
        ):
            raise ValueError(f"第 {line_no} 行缺少有效的 id、title 或 text")
        citation = chunk.get("citation")
        if (not isinstance(citation, dict)
                or any(not isinstance(citation.get(key), str) or not citation[key].strip()
                       for key in ("doc", "section"))
                or "page" not in citation
                or (citation["page"] is not None and type(citation["page"]) not in (int, str))):
            raise ValueError(f"第 {line_no} 行缺少有效的教材、章节或 PDF 页码字段")
        if chunk["id"] != chunk["id"].strip() or chunk["id"] in chunks:
            raise ValueError(f"第 {line_no} 行片段 ID 重复或含首尾空格")
        chunks[chunk["id"]] = chunk
    if not chunks:
        raise ValueError("更新批次为空")
    return chunks


def encoder_json(path, texts=None):
    kwargs = {} if texts is None else {
        "data": json.dumps({"texts": texts}, ensure_ascii=False).encode("utf-8"),
        "headers": {"Content-Type": "application/json"},
    }
    with build_opener(ProxyHandler({})).open(Request(ENCODER + path, **kwargs), timeout=45) as response:
        return json.loads(response.read(1024 * 1024))


def read_saved_rows(chunks, database):
    ids = b64encode(json.dumps(list(chunks)).encode("utf-8")).decode("ascii")
    sql = f"""
        SELECT json_build_object(
            'snapshots', COALESCE((SELECT json_agg(DISTINCT embedding_snapshot) FROM zhizheng.chunks), '[]'::json),
            'rows', COALESCE(json_agg(to_jsonb(c) || jsonb_build_object('revision', c.xmin::text)), '[]'::json)
        )
        FROM zhizheng.chunks c
        JOIN jsonb_array_elements_text(convert_from(decode('{ids}', 'base64'), 'UTF8')::jsonb)
             ids(id) ON c.chunk_id = ids.id;
    """
    return json.loads(run_textbook_psql(sql, database=database, timeout=30))


def update_batch(path, database=None, *, batch_id=None):
    raw = path.read_bytes()
    chunks = read_batch(raw)
    state = read_saved_rows(chunks, database)
    saved = {row["chunk_id"]: row for row in state["rows"]}
    if len(state["snapshots"]) > 1:
        raise ValueError("教材库包含多个向量版本")
    snapshot = state["snapshots"][0] if state["snapshots"] else encoder_json("/model")["snapshot"]

    pending, to_encode = [], []
    counts = dict(added=0, updated=0, unchanged=0, reembedded=0)
    for chunk in chunks.values():
        row = build_row(chunk, snapshot)
        old = saved.get(row["chunk_id"])
        if old and all(old[field] == row[field] for field in FIELDS):
            counts["unchanged"] += 1
            continue
        row["expected_revision"] = old["revision"] if old else None
        counts["updated" if old else "added"] += 1
        if old and old["embedding_input_sha256"] == row["embedding_input_sha256"]:
            row["embedding"] = old["embedding"]
        else:
            to_encode.append((row, build_embedding_text(chunk)))
        pending.append(row)

    for start in range(0, len(to_encode), 16):
        batch = to_encode[start:start + 16]
        encoded = encoder_json("/encode-documents", [text for _, text in batch])
        vectors = np.asarray(encoded["vectors"], dtype=np.float32)
        if (encoded["snapshot"] != snapshot or vectors.shape != (len(batch), 512)
                or not np.isfinite(vectors).all()
                or not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=0.001)):
            raise ValueError("BGE 编码版本、维度或向量数值与教材库不匹配")
        for (row, _), vector in zip(batch, vectors, strict=True):
            row["embedding"] = vector.tolist()
    counts["reembedded"] = len(to_encode)
    if pending:
        schema = HISTORY_SCHEMA.read_text(encoding="utf-8")
        sql = import_sql(pending, CHECK_REVISIONS + schema + SAVE_BEFORE, SAVE_AFTER)
        run_textbook_psql(sql, database=database, timeout=60, batch_id=batch_id or str(uuid4()),
                          source_sha256=digest(raw),
                          counts_b64=b64encode(json.dumps(counts).encode("utf-8")).decode("ascii"))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path, help="完整片段记录的 UTF-8 JSONL 批次")
    args = parser.parse_args()
    try:
        batch_id = str(uuid4())
        counts = update_batch(args.batch, batch_id=batch_id)
        print(json.dumps(counts, ensure_ascii=False))
        if counts["added"] or counts["updated"]:
            print(f"已记录教材批次 {batch_id}", file=sys.stderr)
    except (OSError, ValueError, KeyError, TextbookStoreUnavailable) as exc:
        parser.exit(1, f"教材更新失败：{exc}\n")


if __name__ == "__main__":
    main()
