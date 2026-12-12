"""Read the local PostgreSQL textbook library through the lab container."""

import json
import os
from pathlib import Path
import subprocess

from src.utils.runtime_audit import record_corpus_version
from src.vector.local_bge import encode_local_bge


ROOT = Path(__file__).resolve().parents[2]
LAB_SCRIPT = ROOT / "scripts" / "run_postgres_textbook_lab.sh"
ID_PATTERN = r"^[0-9a-f]{64}$"
BGE_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


class TextbookStoreUnavailable(RuntimeError):
    pass


class TextbookScopeNotFound(ValueError):
    pass


def postgres_enabled():
    return (os.getenv("DACHUANG_RETRIEVE_MODE", "").strip().lower() == "local"
            and os.getenv("DACHUANG_RETRIEVAL_PROFILE") == "postgres")


def run_textbook_psql(sql, *, database=None, timeout=15, **parameters):
    if os.name == "nt":
        command = ["wsl.exe", "-d", "Ubuntu-26.04", "--", "bash",
                   f"/mnt/{LAB_SCRIPT.drive[0].lower()}{LAB_SCRIPT.as_posix()[2:]}"]
    else:
        command = ["bash", str(LAB_SCRIPT)]
    command.append("api-query")
    if container := os.getenv("DACHUANG_PG_CONTAINER"):
        command.extend(("--container", container))
    database = database or os.getenv("DACHUANG_PG_DATABASE")
    if database:
        command.extend(("-d", database))
    for key, value in parameters.items():
        command.extend(("-v", f"{key}={value}"))
    try:
        result = subprocess.run(command, input=sql.encode("utf-8"), capture_output=True,
                                check=True, timeout=timeout)
        return result.stdout.decode("utf-8")
    except (OSError, subprocess.SubprocessError) as exc:
        raise TextbookStoreUnavailable("PostgreSQL 教材库无法读取") from exc


def _read_json(sql, **parameters):
    try:
        return json.loads(run_textbook_psql(sql, **parameters))
    except ValueError as exc:
        raise TextbookStoreUnavailable("PostgreSQL 教材库返回的数据无效") from exc


def read_catalog():
    return _read_json("""
        SELECT json_build_object('textbooks', COALESCE(json_agg(json_build_object(
            'textbook_id', t.textbook_id, 'title', t.title, 'chapters', (
                SELECT COALESCE(json_agg(json_build_object('chapter_id', c.chapter_id,
                    'title', c.title) ORDER BY c.title, c.chapter_id), '[]'::json)
                FROM zhizheng.chapters c WHERE c.textbook_id = t.textbook_id
            )) ORDER BY t.title, t.textbook_id), '[]'::json))
        FROM zhizheng.textbooks t;
    """)


def search_textbooks(query, textbook_id, chapter_id, top_k):
    snapshot, vector = "", ""
    if query:
        snapshot, values = encode_local_bge(query, dimension=512, query_prefix=BGE_QUERY_PREFIX)
        vector = json.dumps(values.tolist(), separators=(",", ":"))

    result = _read_json("""
        WITH scope AS (
            SELECT t.textbook_id, t.title AS textbook, c.chapter_id
            FROM zhizheng.textbooks t LEFT JOIN zhizheng.chapters c USING (textbook_id)
            WHERE (NULLIF(:'book', '') IS NULL OR t.textbook_id = :'book')
              AND (NULLIF(:'chapter', '') IS NULL OR c.chapter_id = :'chapter')
        ), corpus AS MATERIALIZED (
            SELECT scope.textbook, chunks.*
            FROM scope JOIN zhizheng.chunks chunks USING (chapter_id)
        ), ranked AS (
            SELECT chunk_id, embedding <=> NULLIF(:'vector', '')::vector AS distance
            FROM corpus WHERE embedding_snapshot = :'snapshot' AND :'vector' <> ''
            ORDER BY distance, chunk_id LIMIT :'top_k'::integer
        )
        SELECT json_build_object(
            'scope_exists', EXISTS (SELECT 1 FROM scope) OR (:'book' = '' AND :'chapter' = ''),
            'compatible', :'vector' = '' OR NOT EXISTS (
                SELECT 1 FROM corpus WHERE embedding_snapshot <> :'snapshot'),
            'corpus', COALESCE((SELECT json_agg(json_build_object(
                'id', chunk_id, 'source', textbook, 'title', title, 'text', body,
                'citation', json_build_object('doc', textbook, 'section', section_path, 'page', pdf_page))
                ORDER BY chunk_id) FROM corpus), '[]'::json),
            'ranked', COALESCE((SELECT json_agg(row_to_json(ranked) ORDER BY distance, chunk_id)
                FROM ranked), '[]'::json));
    """, book=textbook_id or "", chapter=chapter_id or "", vector=vector,
         snapshot=snapshot, top_k=top_k)
    if not result["scope_exists"]:
        raise TextbookScopeNotFound("指定的教材或章节不存在")
    if not result["compatible"]:
        raise TextbookStoreUnavailable("教材向量与当前 BGE 模型版本不一致")

    corpus = result["corpus"]
    record_corpus_version(corpus, embedding_snapshot=snapshot or None)
    by_id = {row["id"]: row for row in corpus}
    hits = [
        {**by_id[row["chunk_id"]], "vector_score": round(max(0.0, 1.0 - row["distance"]), 6)}
        for row in result["ranked"]
    ]
    return corpus, hits
