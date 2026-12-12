"""Compare rule, BM25 and local BGE/FAISS retrieval on the same frozen inputs."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path

from run_v1_acceptance import DEFAULT_CASES, ROOT, load_cases, offline_mode, sha
from run_v1_retrieval_baseline import SUPPLEMENT_CASES, aggregate, score_hits


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def prepare(output):
    from src.retriever.hybrid_retriever import DEMO_TRIPLES_PATH, FORMAL_CHUNKS_PATHS, _load_demo_knowledge_base
    from src.vector.faiss_store import build_embedding_text

    corpus = _load_demo_knowledge_base()
    if len(corpus) != 308 or len({row["id"] for row in corpus}) != len(corpus):
        raise ValueError("需要 308 条片段且 ID 唯一")
    cases = [{**c, "suite": "acceptance"} for c in load_cases()["cases"]]
    for case in json.loads(SUPPLEMENT_CASES.read_text(encoding="utf-8"))["cases"]:
        ids = [entry["id"] for entry in case["evidence"]]
        cases.append({**case, "suite": "supplement", "expected_chunk_ids": ids, "expected_citation_ids": ids})
    inputs = [DEFAULT_CASES, SUPPLEMENT_CASES, *FORMAL_CHUNKS_PATHS, DEMO_TRIPLES_PATH]
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "inputs.json", {
        "documents": [{"id": row["id"], "text": build_embedding_text(row)} for row in corpus],
        "cases": cases, "source_hashes": {str(p.relative_to(ROOT)): sha(p) for p in inputs},
    })


def encode(output, model_path):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import numpy as np
    import torch
    from sentence_transformers import SentenceTransformer

    if not model_path.is_dir():
        raise ValueError("请提供本地 BGE 模型快照目录")
    torch.set_num_threads(4)
    model = SentenceTransformer(str(model_path.resolve()), device="cpu", local_files_only=True)
    inputs = json.loads((output / "inputs.json").read_text(encoding="utf-8"))
    prefix = "为这个句子生成表示以用于检索相关文章："
    queries = list(dict.fromkeys(c["query"] for c in inputs["cases"]))
    docs = model.encode([doc["text"] for doc in inputs["documents"]], batch_size=16,
                        normalize_embeddings=True, show_progress_bar=False)
    query_vectors = model.encode([prefix + query for query in queries], batch_size=16,
                                 normalize_embeddings=True, show_progress_bar=False)
    with (output / "vectors.npz").open("xb") as stream:
        np.savez_compressed(stream, docs=docs, queries=query_vectors)
    write_json(output / "embedding.json", {
        "inputs_sha256": sha(output / "inputs.json"), "vectors_sha256": sha(output / "vectors.npz"),
        "snapshot": model_path.name, "model_path": str(model_path.resolve()), "device": "cpu",
        "query_order": queries, "query_prefix": prefix, "max_seq_length": model.max_seq_length,
        "dimension": int(docs.shape[1]), "paid_calls": 0,
    })


def compare(output):
    import numpy as np
    from src.retriever.hybrid_retriever import (
        _load_demo_knowledge_base, extract_query_entities, fuse_results, retrieve_graph, retrieve_vector,
    )
    from src.vector.faiss_store import FaissVectorStore

    inputs = json.loads((output / "inputs.json").read_text(encoding="utf-8"))
    manifest = json.loads((output / "embedding.json").read_text(encoding="utf-8"))
    if (manifest["inputs_sha256"] != sha(output / "inputs.json")
            or manifest["vectors_sha256"] != sha(output / "vectors.npz")
            or any(sha(ROOT / p) != digest for p, digest in inputs["source_hashes"].items())):
        raise ValueError("输入、语料或向量文件已变化")
    with np.load(output / "vectors.npz", allow_pickle=False) as vectors:
        docs, queries = vectors["docs"], vectors["queries"]
    for matrix, count in ((docs, len(inputs["documents"])), (queries, len(manifest["query_order"]))):
        if (matrix.shape != (count, manifest["dimension"]) or not np.isfinite(matrix).all()
                or np.any(np.linalg.norm(matrix, axis=1) == 0)):
            raise ValueError("向量形状或数值无效")
    corpus = _load_demo_knowledge_base()
    if [doc["id"] for doc in inputs["documents"]] != [doc["id"] for doc in corpus]:
        raise ValueError("索引与教材片段顺序不一致")
    store = FaissVectorStore()
    store.build(corpus, docs)
    query_vectors = dict(zip(manifest["query_order"], queries, strict=True))
    rows = []
    for case in inputs["cases"]:
        query = case["query"]
        entities = extract_query_entities(query)
        graph = retrieve_graph(entities)
        expected, required = set(case["expected_chunk_ids"]), set(case["expected_citation_ids"])
        row = {"id": case["id"], "suite": case["suite"], "query": query, "expected_ids": sorted(expected),
               "required_ids": sorted(required), "stages": {}, "graph_ids": [hit["id"] for hit in graph]}
        for method, backend in (("rule", ""), ("bm25", "bm25"), ("bge_faiss", None)):
            with offline_mode(backend) if backend is not None else nullcontext():
                hits = (retrieve_vector(query, entities) if backend is not None
                        else store.search(query_vectors[query], top_k=3))
            for stage, ranked, key in ((method, hits, "vector_score"),
                                       (method + "_graph", fuse_results(hits, graph, corpus), "hybrid_score")):
                row["stages"][stage] = {
                    "candidates": [{"id": hit["id"], "score": hit[key]} for hit in ranked],
                    **{f"top_{k}": score_hits(ranked, expected, required, k) for k in (1, 3, 6)},
                }
        rows.append(row)
    metrics = {suite: {stage: aggregate([row for row in rows if row["suite"] == suite], stage, 3)
                       for stage in rows[0]["stages"]} for suite in ("acceptance", "supplement")}
    write_json(output / "results.json", {"embedding": manifest, "metrics_at_3": metrics, "rows": rows})
    store.save(output / "index.faiss", output / "metadata.json")
    print(json.dumps(metrics, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "encode", "compare"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--model-path", type=Path)
    args = parser.parse_args()
    if args.phase == "prepare":
        prepare(args.output)
    elif args.phase == "encode":
        if args.model_path is None:
            parser.error("encode 需要 --model-path")
        encode(args.output, args.model_path)
    else:
        compare(args.output)


if __name__ == "__main__":
    main()
