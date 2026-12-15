"""Replay V1.0 acceptance questions and report evidence rankings by retrieval stage."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean
import subprocess
import time

from run_v1_acceptance import DEFAULT_CASES, GRADES, ROOT, load_cases, offline_mode, run_cases, sha


STAGES = {
    "text": ("vector_hits", "vector_score"),
    "graph": ("graph_hits", "graph_score"),
    "hybrid": ("hybrid_hits", "hybrid_score"),
}
SUPPLEMENT_CASES = ROOT / "tests/v1_retrieval_supplement_cases.json"


def run_supplement(text_backend=""):
    spec = json.loads(SUPPLEMENT_CASES.read_text(encoding="utf-8"))
    with offline_mode(text_backend):
        from src.api.main import RetrieveRequest, retrieve
        from src.retriever.hybrid_retriever import _load_demo_knowledge_base

        corpus = {item["id"]: item for item in _load_demo_knowledge_base()}
        seen_ids = set()
        seen_queries = {"".join(case["query"].split()) for case in load_cases()["cases"]}
        cases = []
        for case in spec["cases"]:
            query_key = "".join(case["query"].split())
            if case["id"] in seen_ids or not query_key or query_key in seen_queries:
                raise ValueError(f'重复或空白的补充题：{case["id"]}')
            seen_ids.add(case["id"])
            seen_queries.add(query_key)
            if case["target_grade"] not in GRADES:
                raise ValueError(f'无效学段：{case["id"]}')
            ids = [item["id"] for item in case["evidence"]]
            required_counts = {"paraphrase": 1, "near_neighbor": 1, "multi_evidence": 2, "insufficient": 0}
            if (len(ids) != required_counts[case["category"]] or len(set(ids)) != len(ids)
                    or (not ids and not case.get("evidence_gap"))):
                raise ValueError(f'证据标签不符合题型：{case["id"]}')
            for item in case["evidence"]:
                anchor = "".join(item["anchor"].split())
                source = "".join(corpus[item["id"]]["text"].split())
                if not anchor or anchor not in source:
                    raise ValueError(f'证据原文锚点不匹配：{case["id"]} / {item["id"]}')
            cases.append({**case, "expected_chunk_ids": ids, "expected_citation_ids": ids})

        results = []
        for case in cases:
            started = time.perf_counter()
            response = retrieve(RetrieveRequest(query=case["query"], target_grade=case["target_grade"]))
            results.append({"case": case, "response": response,
                            "elapsed_seconds": round(time.perf_counter() - started, 4)})
    return {"mode": f'local_{text_backend or "rule"}/template', "paid_calls": 0,
            "chunk_count": len(corpus), "cases": results}


def score_hits(hits, expected, required, k):
    ids = [hit["id"] for hit in hits[:k]]
    found = set(ids)
    first = next((rank for rank, item in enumerate(ids, 1) if item in expected), None)
    return {
        "first_rank": first,
        "reciprocal_rank": (1 / first if first else 0.0) if expected else None,
        "recall": len(found & expected) / len(expected) if expected else None,
        "all_expected": expected <= found if expected else None,
        "all_required": required <= found if required else None,
        "missing_expected_ids": sorted(expected - found),
        "missing_required_ids": sorted(required - found),
    }


def build_rows(cases):
    rows = []
    for result in cases:
        case, response = result["case"], result["response"]
        expected = set(case["expected_chunk_ids"])
        required = set(case["expected_citation_ids"])
        stages = {}
        for stage, (hit_field, score_field) in STAGES.items():
            hits = response[hit_field]
            stages[stage] = {
                "candidates": [{"id": h["id"], "score": h[score_field]} for h in hits],
                **{f"top_{k}": score_hits(hits, expected, required, k) for k in (1, 3, 6)},
            }
        if not expected:
            category = "no_labeled_evidence"
        elif stages["hybrid"]["top_6"]["missing_required_ids"]:
            category = "required_evidence_missing_from_candidates"
        elif stages["hybrid"]["top_3"]["missing_required_ids"]:
            category = "required_evidence_below_top_3"
        else:
            category = "required_evidence_in_top_3"
        row = {
            "id": case["id"], "query": case["query"], "grade": case["target_grade"],
            "expected_ids": sorted(expected), "required_ids": sorted(required),
            "entities": response["query_entities"], "stages": stages,
            "classification": category, "decision": response["final_decision"]["status"],
            "end_to_end_template_seconds": result["elapsed_seconds"],
            "engineering_checks_passed": result.get("passed"),
        }
        if "category" in case:
            row.update(category=case["category"], evidence=case["evidence"], evidence_gap=case.get("evidence_gap"),
                       excerpted_answer=response["answer"], cited_ids=[c["id"] for c in response["citations_used"]])
        rows.append(row)
    return rows


def aggregate(rows, stage, k):
    scores = [row["stages"][stage][f"top_{k}"] for row in rows if row["expected_ids"]]
    required = [s["all_required"] for s in scores if s["all_required"] is not None]
    return {
        "evaluated": len(scores),
        "hit_count": sum(s["first_rank"] is not None for s in scores),
        "macro_recall": round(mean(s["recall"] for s in scores), 6),
        "mrr": round(mean(s["reciprocal_rank"] for s in scores), 6),
        "all_expected_count": sum(s["all_expected"] for s in scores),
        "all_required_count": sum(required), "required_evaluated": len(required),
    }


def write_report(output, rows, metrics, scope, text_backend):
    with (output / "rankings.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "query", "grade", "category", "expected_ids", "required_ids", "text_ranked", "graph_ranked",
                         "hybrid_ranked", "hybrid_missing_required_at_3", "classification", "decision"])
        for row in rows:
            ranked = ["; ".join(h["id"] for h in row["stages"][stage]["candidates"]) for stage in STAGES]
            writer.writerow([row["id"], row["query"], row["grade"], row.get("category", ""), "; ".join(row["expected_ids"]),
                             "; ".join(row["required_ids"]), *ranked,
                             "; ".join(row["stages"]["hybrid"]["top_3"]["missing_required_ids"]),
                             row["classification"], row["decision"]])
    lines = ["# V1.0 逐题检索基线", "",
             scope,
             "无标注证据题单独看候选和模板决策。它们需要人工核对证据范围，模板通过状态不等于回答充分。",
             f"文本路：{text_backend}。融合使用运行时真实返回列表，各召回路最多 3 条。",
             "Recall 为逐题宏平均，MRR 为截断后的平均倒数排名。必需证据使用原题集的 expected_citation_ids。",
             "耗时字段覆盖本地检索、模板生成和门控。", "",
             "| 路径 | K | 命中至少一条 | Recall | MRR | 必需证据全齐 |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for stage, limits in metrics.items():
        for k, score in limits.items():
            lines.append(f'| {stage} | {k} | {score["hit_count"]}/{score["evaluated"]} | '
                         f'{score["macro_recall"]:.4f} | {score["mrr"]:.4f} | '
                         f'{score["all_required_count"]}/{score["required_evaluated"]} |')
    lines.extend(["", "## 融合前 3 条缺必需证据的题", ""])
    for row in rows:
        missing = row["stages"]["hybrid"]["top_3"]["missing_required_ids"]
        if missing:
            lines.append(f'- {row["id"]} {row["query"]} 缺少 {"、".join(missing)}（{row["classification"]}）')
    lines.extend(["", "## 无标注证据题", ""])
    for row in rows:
        if not row["expected_ids"]:
            count = len(row["stages"]["hybrid"]["candidates"])
            lines.append(f'- {row["id"]} {row["query"]} 融合候选 {count} 条，模板决策 `{row["decision"]}`。')
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, default=ROOT / "outputs/v1_retrieval_baseline")
    parser.add_argument("--suite", choices=["acceptance", "supplement"], default="acceptance")
    parser.add_argument("--text-backend", choices=["rule", "bm25"], default="rule")
    args = parser.parse_args()
    supplement = args.suite == "supplement"
    text_backend = "" if args.text_backend == "rule" else args.text_backend
    replay = run_supplement(text_backend) if supplement else run_cases(load_cases(), text_backend=text_backend)
    if replay["chunk_count"] != 308:
        raise RuntimeError(f'V1.0 需要 308 条正式语料，当前加载 {replay["chunk_count"]} 条')
    rows = build_rows(replay["cases"])
    metrics = {stage: {k: aggregate(rows, stage, k) for k in (1, 3, 6)} for stage in STAGES}
    from src.retriever.hybrid_retriever import DEMO_TRIPLES_PATH, FORMAL_CHUNKS_PATHS

    head = subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}", "rev-parse", "HEAD"],
                                   cwd=ROOT, text=True).strip()
    report = {
        "git_head": head, "suite": args.suite, "text_backend": args.text_backend,
        "mode": replay["mode"], "paid_calls": replay["paid_calls"],
        "chunk_count": replay["chunk_count"], "engineering_summary": replay.get("summary"),
        "input_sha256": {p.relative_to(ROOT).as_posix(): sha(p)
                         for p in [DEFAULT_CASES, *([SUPPLEMENT_CASES] if supplement else []),
                                   *FORMAL_CHUNKS_PATHS, DEMO_TRIPLES_PATH]},
        "classifications": dict(Counter(row["classification"] for row in rows)),
        "metrics": metrics, "rows": rows,
    }
    output = args.output_root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output.mkdir(parents=True, exist_ok=False)
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    scope = ("预先编写的补充题，与工程验收集无相同题干，部分共享主题。标签依据仓库分块，待人工全面复核。"
             if supplement else "沿用工程验收集的证据标签，结果反映对该题集的匹配情况。")
    write_report(output, rows, metrics, scope, args.text_backend)
    print(json.dumps({"output": str(output), "classifications": report["classifications"],
                      "hybrid": metrics["hybrid"]}, ensure_ascii=False))
    return int(not supplement and not text_backend and replay["summary"]["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
