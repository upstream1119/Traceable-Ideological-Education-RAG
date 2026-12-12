"""Evaluate rank fusion and section reranking on saved formal retrieval candidates."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from run_v1_acceptance import ROOT, sha
from run_v1_retrieval_baseline import aggregate, score_hits
from src.retriever.hybrid_retriever import _load_demo_knowledge_base
from src.retriever.rank_fusion import RRF_K, reciprocal_rank_fusion, rerank_sections


VECTOR_ROUTE_WEIGHT = 1.05
BASELINES = ("rule_graph", "bm25_graph", "bge_faiss_graph")


def evaluate(row, corpus):
    expected = set(row["expected_ids"])
    required = set(row["required_ids"])
    routes = {name: [hit["id"] for hit in row["stages"][name]["candidates"]]
              for name in ("rule", "bm25", "bge_faiss")}
    routes["graph"] = row["graph_ids"]
    all_routes = reciprocal_rank_fusion(routes)
    rankings = {method: row["stages"][method]["candidates"] for method in BASELINES}
    rankings.update({
        "rrf_rule_graph": reciprocal_rank_fusion({route: routes[route] for route in ("rule", "graph")}),
        "rrf_bm25_vector_graph": reciprocal_rank_fusion({route: ids for route, ids in routes.items()
                                                         if route != "rule"}),
        "rrf_all": all_routes,
        "rrf_all_sections": rerank_sections(row["query"], all_routes, corpus),
        "rrf_all_vector_priority": reciprocal_rank_fusion(routes, vector_weight=VECTOR_ROUTE_WEIGHT),
    })
    return {
        **{key: row[key] for key in ("id", "suite", "query", "expected_ids", "required_ids")},
        "candidate_pool_size": len(all_routes),
        "missing_required_from_pool": sorted(required - {hit["id"] for hit in all_routes}),
        "stages": {method: {"candidates": hits, **{f"top_{k}": score_hits(hits, expected, required, k)
                                                   for k in (3, 6)}}
                   for method, hits in rankings.items()},
    }


def summary_text(suites, rows):
    lines = ["# 候选融合与章节重排对照", "",
             "每路最多三条候选，RRF 常数固定为 60。向量优先方案将向量路贡献乘以 1.05。",
             "仅计算检索排名，未运行生成和审核。前六条是证据窗口对照，当前生成预算为三条。",
             "有标签题计算宏平均召回及 MRR。无标注证据题只记录候选，相关性与可回答性需另行核对。", "",
             "| 题集 | 方案 | Recall@3 | MRR@3 | 前三条找齐必需证据 | 无标签题有候选 |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for suite, methods in suites.items():
        for method, score in methods.items():
            lines.append(f'| {suite} | {method} | {score["macro_recall"]:.2%} | {score["mrr"]:.4f} | '
                         f'{score["all_required_count"]}/{score["required_evaluated"]} | '
                         f'{score["unlabeled_with_candidates"]}/{score["unlabeled_cases"]} |')
    lines += ["", "## 等权四路 RRF 前六条证据窗口", ""]
    for suite in suites:
        window = aggregate([row for row in rows if row["suite"] == suite], "rrf_all", 6)
        lines.append(f'- {suite} 必需证据全齐 {window["all_required_count"]}/{window["required_evaluated"]}。')
    lines += ["", "## 四路 RRF 的逐题变化", ""]
    for row in rows:
        old = row["stages"]["rule_graph"]["top_3"]["all_required"]
        new = row["stages"]["rrf_all"]["top_3"]["all_required"]
        if old != new:
            verdict = "补齐" if new else "退步"
            lines.append(f'- {row["id"]} {verdict} · {row["query"]}')
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path, help="三路召回对照输出目录")
    args = parser.parse_args()
    inputs_path = args.comparison / "inputs.json"
    results_path = args.comparison / "results.json"
    inputs = json.loads(inputs_path.read_text(encoding="utf-8"))
    comparison = json.loads(results_path.read_text(encoding="utf-8"))
    if (comparison["embedding"]["inputs_sha256"] != sha(inputs_path)
            or any(sha(ROOT / path) != digest for path, digest in inputs["source_hashes"].items())):
        raise ValueError("召回对照的题集或语料已经变化，请复跑召回对照")
    corpus = {item["id"]: item for item in _load_demo_knowledge_base()}
    rows = [evaluate(row, corpus) for row in comparison["rows"]]
    suites = {}
    for suite in ("acceptance", "supplement"):
        group = [row for row in rows if row["suite"] == suite]
        unlabeled = [row for row in group if not row["expected_ids"]]
        suites[suite] = {
            method: {**aggregate(group, method, 3), "unlabeled_cases": len(unlabeled),
                     "unlabeled_with_candidates": sum(bool(row["stages"][method]["candidates"]) for row in unlabeled)}
            for method in group[0]["stages"]
        }
    output = ROOT / "outputs/retrieval_fusion" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output.mkdir(parents=True, exist_ok=False)
    report = {"rrf_k": RRF_K, "vector_route_weight": VECTOR_ROUTE_WEIGHT,
              "comparison_sha256": sha(results_path), "metrics": suites, "rows": rows}
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "summary.md").write_text(summary_text(suites, rows), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
