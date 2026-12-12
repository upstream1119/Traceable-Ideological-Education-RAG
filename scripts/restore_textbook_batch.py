"""List textbook import batches or explicitly restore a recorded batch."""

import argparse
from uuid import UUID

from update_postgres_textbooks import HISTORY_SCHEMA, run_textbook_psql


RESTORE = """
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE zhizheng.chunks IN SHARE ROW EXCLUSIVE MODE;
SELECT set_config('zhizheng.restore_batch', :'batch_id', true);

DO $$
DECLARE
    target uuid := current_setting('zhizheng.restore_batch')::uuid;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM zhizheng.import_batches WHERE batch_id = target AND restored_at IS NULL) THEN
        RAISE EXCEPTION '批次不存在或已经恢复';
    END IF;
    IF EXISTS (
        SELECT 1 FROM zhizheng.import_changes h
        LEFT JOIN zhizheng.chunks c USING (chunk_id)
        WHERE h.batch_id = target AND to_jsonb(c) IS DISTINCT FROM h.imported_row
    ) THEN
        RAISE EXCEPTION '批次包含后续已修改的片段，恢复已取消';
    END IF;
END $$;

UPDATE zhizheng.chunks c SET
    chapter_id = p.chapter_id, title = p.title, body = p.body,
    section_path = p.section_path, pdf_page = p.pdf_page,
    embedding_snapshot = p.embedding_snapshot, embedding_input_sha256 = p.embedding_input_sha256,
    embedding = p.embedding
FROM zhizheng.import_changes h
CROSS JOIN LATERAL jsonb_populate_record(NULL::zhizheng.chunks, h.previous_row) p
WHERE h.batch_id = :'batch_id'::uuid AND h.previous_row IS NOT NULL AND c.chunk_id = h.chunk_id;

DELETE FROM zhizheng.chunks c
USING zhizheng.import_changes h
WHERE h.batch_id = :'batch_id'::uuid AND h.previous_row IS NULL AND h.chunk_id = c.chunk_id;

DELETE FROM zhizheng.chapters s
USING zhizheng.import_batches b
WHERE b.batch_id = :'batch_id'::uuid AND b.created_chapters ? s.chapter_id
  AND NOT EXISTS (SELECT 1 FROM zhizheng.chunks c WHERE c.chapter_id = s.chapter_id);

DELETE FROM zhizheng.textbooks t
USING zhizheng.import_batches b
WHERE b.batch_id = :'batch_id'::uuid AND b.created_textbooks ? t.textbook_id
  AND NOT EXISTS (SELECT 1 FROM zhizheng.chapters s WHERE s.textbook_id = t.textbook_id);

UPDATE zhizheng.import_batches SET restored_at = clock_timestamp() WHERE batch_id = :'batch_id'::uuid;
COMMIT;
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore", type=UUID, help="恢复指定批次，移除该批次新增且未发生后续变更的片段")
    args = parser.parse_args()
    if args.restore:
        run_textbook_psql(RESTORE, batch_id=str(args.restore), timeout=30)
        print(f"已恢复教材批次 {args.restore}")
    else:
        print(run_textbook_psql(HISTORY_SCHEMA.read_text(encoding="utf-8") + """
            SELECT COALESCE(json_agg(b ORDER BY committed_at DESC), '[]') FROM zhizheng.import_batches b;
        """).strip())


if __name__ == "__main__":
    main()
