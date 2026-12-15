"""Prepare a transactional psql import from the verified textbook BGE artifacts."""

import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.vector.faiss_store import build_embedding_text


def digest(data):
    return sha256(data).hexdigest()


def stable_id(*parts):
    return digest(json.dumps(parts, ensure_ascii=False).encode("utf-8"))


def build_row(chunk, snapshot):
    citation = chunk["citation"]
    textbook, section = citation["doc"].strip(), citation["section"].strip()
    chapter = section.split("/", 1)[0].strip()
    if not textbook or not chapter:
        raise ValueError(f'{chunk["id"]} 缺少教材或章节')
    return {
        "textbook_id": stable_id(textbook), "textbook": textbook,
        "chapter_id": stable_id(textbook, chapter), "chapter": chapter,
        "chunk_id": chunk["id"], "title": chunk["title"], "body": chunk["text"],
        "section_path": section, "pdf_page": None if citation["page"] is None else str(citation["page"]),
        "embedding_snapshot": snapshot,
        "embedding_input_sha256": digest(build_embedding_text(chunk).encode("utf-8")),
    }


def read_rows(vector_dir):
    manifest = json.loads((vector_dir / "embedding.json").read_text(encoding="utf-8"))
    inputs = (vector_dir / "inputs.json").read_bytes()
    vectors_path = vector_dir / "vectors.npz"
    if (digest(inputs) != manifest["inputs_sha256"]
            or digest(vectors_path.read_bytes()) != manifest["vectors_sha256"]):
        raise ValueError("输入或向量文件与编码清单不一致")
    chunks = [json.loads(line) for v in range(1, 6)
              for line in (ROOT / f"data/processed/text_chunks_sizheng_v{v}.jsonl")
              .read_text(encoding="utf-8").splitlines() if line.strip()]
    expected = [{"id": c["id"], "text": build_embedding_text(c)} for c in chunks]
    if len({c["id"] for c in chunks}) != len(chunks) or expected != json.loads(inputs)["documents"]:
        raise ValueError("片段 ID 重复或当前教材与向量输入不一致")
    with np.load(vectors_path, allow_pickle=False) as archive:
        vectors, queries = archive["docs"], archive["queries"]
    if (manifest["dimension"] != 512 or vectors.shape != (len(chunks), 512)
            or queries.shape != (len(manifest["query_order"]), 512)
            or any(not np.isfinite(m).all() or np.any(np.linalg.norm(m, axis=1) == 0)
                   for m in (vectors, queries))):
        raise ValueError("BGE 向量维度或数值无效")
    rows = []
    for chunk, vector in zip(chunks, vectors, strict=True):
        rows.append({**build_row(chunk, manifest["snapshot"]), "embedding": vector.tolist()})
    return rows, queries, manifest


STAGE_ROWS = """CREATE TEMP TABLE textbook_rows ON COMMIT DROP AS
SELECT convert_from(decode(payload, 'base64'), 'UTF8')::jsonb AS d FROM textbook_payload;
"""

IMPORT = """
INSERT INTO zhizheng.textbooks (textbook_id, title)
SELECT DISTINCT d->>'textbook_id', d->>'textbook' FROM textbook_rows
WHERE true
ON CONFLICT (textbook_id) DO NOTHING;

INSERT INTO zhizheng.chapters (chapter_id, textbook_id, title)
SELECT DISTINCT d->>'chapter_id', d->>'textbook_id', d->>'chapter' FROM textbook_rows
WHERE true
ON CONFLICT (chapter_id) DO NOTHING;

INSERT INTO zhizheng.chunks AS saved
    (chunk_id, chapter_id, title, body, section_path, pdf_page, embedding_snapshot,
     embedding_input_sha256, embedding)
SELECT d->>'chunk_id', d->>'chapter_id', d->>'title', d->>'body', d->>'section_path',
       d->>'pdf_page', d->>'embedding_snapshot', d->>'embedding_input_sha256',
       (d->>'embedding')::vector(512)
FROM textbook_rows
WHERE true
ON CONFLICT (chunk_id) DO UPDATE SET
    (chapter_id, title, body, section_path, pdf_page, embedding_snapshot,
     embedding_input_sha256, embedding) =
    (EXCLUDED.chapter_id, EXCLUDED.title, EXCLUDED.body, EXCLUDED.section_path, EXCLUDED.pdf_page,
     EXCLUDED.embedding_snapshot, EXCLUDED.embedding_input_sha256, EXCLUDED.embedding)
WHERE ROW(saved.chapter_id, saved.title, saved.body, saved.section_path, saved.pdf_page,
          saved.embedding_snapshot, saved.embedding_input_sha256, saved.embedding)
      IS DISTINCT FROM
      ROW(EXCLUDED.chapter_id, EXCLUDED.title, EXCLUDED.body, EXCLUDED.section_path, EXCLUDED.pdf_page,
          EXCLUDED.embedding_snapshot, EXCLUDED.embedding_input_sha256, EXCLUDED.embedding);
"""


def import_sql(rows, before_import="", after_import=""):
    payload = "".join(b64encode(json.dumps(row, ensure_ascii=False).encode("utf-8")).decode() + "\n"
                      for row in rows)
    return ("\\set ON_ERROR_STOP on\nBEGIN;\n"
            "CREATE TEMP TABLE textbook_payload (payload text NOT NULL) ON COMMIT DROP;\n"
            "COPY textbook_payload (payload) FROM STDIN;\n" + payload + "\\.\n"
            + STAGE_ROWS + before_import + IMPORT + after_import + "\nCOMMIT;\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vector_dir", type=Path)
    parser.add_argument("output", type=Path, help="新建的导出目录")
    args = parser.parse_args()
    rows, queries, manifest = read_rows(args.vector_dir)
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "import.psql").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(import_sql(rows))
    sample = "长征形成了什么精神？"
    focus = next(row for row in rows if row["chunk_id"] == "chunk_sizheng_v1_117")
    search = (ROOT / "data/postgres/search_chapter.sql").read_text(encoding="utf-8")
    with (args.output / "search_example.psql").open("x", encoding="utf-8") as stream:
        stream.write("\\set ON_ERROR_STOP on\n")
        for key in ("textbook_id", "chapter_id", "embedding_snapshot"):
            value = focus[key]
            if not value.isascii() or not value.isalnum():
                raise ValueError(f"示例查询参数异常：{key}")
            stream.write(f"\\set {key} {value}\n")
        vector = queries[manifest["query_order"].index(sample)].tolist()
        stream.write(f"\\set query_vector '{json.dumps(vector, separators=(',', ':'))}'\n")
        stream.write(search)
    print(json.dumps({"chunks": len(rows), "textbooks": len({r["textbook_id"] for r in rows}),
                      "chapters": len({r["chapter_id"] for r in rows}),
                      "sample_query": sample, "sample_chapter": focus["chapter"],
                      "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
