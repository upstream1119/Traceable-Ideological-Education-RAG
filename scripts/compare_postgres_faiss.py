"""Compare the frozen BGE benchmark against both exact vector engines."""

import argparse
from base64 import b64encode
from datetime import datetime
import json
from pathlib import Path

import numpy as np

from prepare_postgres_textbooks import digest, stable_id
from src.retriever.postgres_textbooks import run_textbook_psql
from src.vector.local_bge import load_index


TOLERANCE = 2e-6
BOOK = "中国共产党思想政治教育史"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vectors", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    directory = args.vectors.resolve()
    store, manifest, records = load_index(directory)
    archive_path = directory / "vectors.npz"
    if digest(archive_path.read_bytes()) != manifest["vectors_sha256"]:
        raise ValueError("向量文件指纹不匹配")
    with np.load(archive_path, allow_pickle=False) as archive:
        docs, queries = archive["docs"], archive["queries"]
    if docs.shape != (308, 512) or queries.shape != (len(manifest["query_order"]), 512):
        raise ValueError("评测需要原 308 条语料及匹配的查询向量")
    if not all(np.isfinite(values).all() for values in (docs, queries)):
        raise ValueError("向量包含异常数值")
    payload = b64encode(json.dumps(queries.tolist(), separators=(",", ":")).encode()).decode()
    # The interpolated payload contains only base64 characters.
    sql = f"""
      WITH docs AS MATERIALIZED (
        SELECT c.chunk_id, c.embedding, c.embedding_snapshot, c.section_path, c.pdf_page
        FROM zhizheng.chunks c JOIN zhizheng.chapters s USING (chapter_id)
        WHERE s.textbook_id = :'book'
      ), queries AS (
        SELECT ordinality AS n, v::text::vector(512) AS embedding
        FROM jsonb_array_elements(convert_from(decode('{payload}', 'base64'), 'utf8')::jsonb)
             WITH ORDINALITY AS q(v, ordinality)
      )
      SELECT json_build_object(
        'docs', (SELECT json_agg(json_build_object('id', chunk_id, 'embedding', embedding::text,
                   'snapshot', embedding_snapshot, 'section', section_path, 'page', pdf_page)) FROM docs),
        'rankings', (SELECT json_agg(json_build_object('n', q.n, 'hits',
          (SELECT json_agg(json_build_array(r.chunk_id, r.score) ORDER BY r.distance, r.chunk_id)
           FROM (SELECT d.chunk_id, d.embedding <=> q.embedding AS distance,
                        1 - (d.embedding <=> q.embedding) AS score FROM docs d
                 ORDER BY distance, d.chunk_id) r)
        ) ORDER BY q.n) FROM queries q)
      );
    """
    result = json.loads(run_textbook_psql(sql, book=stable_id(BOOK), timeout=60))
    by_id = {row["id"]: row for row in result["docs"]}
    if set(by_id) != {record["id"] for record in records}:
        raise ValueError("两个引擎的教材片段 ID 不一致")
    for record, embedding in zip(records, docs, strict=True):
        saved = by_id[record["id"]]
        source = record["citation"]
        if (saved["snapshot"] != manifest["snapshot"] or source["doc"] != BOOK
                or saved["section"] != source["section"]
                or str(saved["page"]) != str(source["page"])
                or not np.array_equal(np.asarray(json.loads(saved["embedding"]), dtype=np.float32), embedding)):
            raise ValueError(f"教材证据元数据或向量不一致：{record['id']}")

    rows = []
    for number, (label, query, sql_row) in enumerate(
        zip(manifest["query_order"], queries, result["rankings"], strict=True), 1
    ):
        faiss = store.search(query, top_k=308)
        pg_hits = sql_row["hits"]
        assert sql_row["n"] == number and len(pg_hits) == len(faiss) == 308
        scores = dict(pg_hits)
        max_error = max(abs(hit["vector_score"] - scores[hit["id"]]) for hit in faiss)
        # Runtime orders exact scores first. Treat a displacement within floating-point
        # tolerance as a tie, including candidates just outside the top-k boundary.
        values = {}
        for k in (3, 6):
            a = [hit["id"] for hit in faiss[:k]]
            b = [hit[0] for hit in pg_hits[:k]]
            values[str(k)] = {"faiss": a, "pgvector": b, "exact_order": a == b,
                              "equivalent": all(abs(scores[x] - scores[y]) <= TOLERANCE
                                                for x, y in zip(a, b, strict=True)),
                              "pages": {hit_id: by_id[hit_id]["page"] for hit_id in set(a + b)}}
        rows.append({"query": label, "top_k": values, "max_score_error": max_error})
    verdict = {str(k): {"exact": sum(row["top_k"][str(k)]["exact_order"] for row in rows),
                        "equivalent": sum(row["top_k"][str(k)]["equivalent"] for row in rows)}
               for k in (3, 6)}
    maximum = max(row["max_score_error"] for row in rows)
    report = {"verified_at": datetime.now().astimezone().isoformat(), "queries": len(rows),
              "chunks": len(records), "snapshot": manifest["snapshot"], "tolerance": TOLERANCE,
              "max_score_error": maximum, "result": verdict, "rows": rows}
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "rows"}, ensure_ascii=False))
    return int(maximum > TOLERANCE or any(row["equivalent"] != len(rows) for row in verdict.values()))


if __name__ == "__main__":
    raise SystemExit(main())
