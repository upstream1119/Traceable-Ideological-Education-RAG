"""Evaluate the two-book runtime against the V1 profile with the same labels."""

from collections import Counter
import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
from statistics import mean
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from run_v1_acceptance import DEFAULT_CASES, ROOT, check_case, load_cases, offline_mode, sha
from run_v1_retrieval_baseline import SUPPLEMENT_CASES, score_hits
from src.api.main import RetrieveRequest, _retrieve_scope, _run_query
from src.retriever.hybrid_retriever import DEMO_TRIPLES_PATH, FORMAL_CHUNKS_PATHS, _load_demo_knowledge_base
from src.retriever.postgres_textbooks import read_catalog, run_textbook_psql


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_suites(corpus):
    acceptance = load_cases()["cases"]
    supplement = []
    for case in read_json(SUPPLEMENT_CASES)["cases"]:
        for evidence in case["evidence"]:
            text = corpus[evidence["id"]]["text"]
            if "".join(evidence["anchor"].split()) not in "".join(text.split()):
                raise ValueError(f'补充题证据锚点不匹配：{case["id"]}')
        labels = [evidence["id"] for evidence in case["evidence"]]
        supplement.append({**case, "expected_chunk_ids": labels, "expected_citation_ids": labels})
    return {"acceptance": acceptance, "supplement": supplement}


def run_cases(suites, corpus, old_book):
    profiles = {"v1": ("v1", {}), "v2_all": ("postgres", {}),
                "v2_old_book": ("postgres", {"textbook_id": old_book["textbook_id"]})}
    with offline_mode():
        for profile, (config, scope) in profiles.items():
            os.environ["DACHUANG_RETRIEVAL_PROFILE"] = config
            for suite, cases in suites.items():
                for case in cases:
                    payload = RetrieveRequest(query=case["query"], target_grade=case["target_grade"], **scope)
                    milestones = []
                    start = time.perf_counter()

                    def mark(stage):
                        milestones.append({"stage": stage, "at_ms": round((time.perf_counter() - start) * 1000, 3)})

                    response = _run_query(payload, _retrieve_scope(payload), on_progress=mark)
                    elapsed = round((time.perf_counter() - start) * 1000, 3)
                    engineering = None
                    if suite == "acceptance" and not scope:
                        # Database page values are stored as text. Normalize only the transport type.
                        citations = []
                        for hit in response["citations_used"]:
                            citation = hit["citation"]
                            reference = corpus.get(hit["id"], {}).get("citation")
                            if reference and str(reference["page"]) == str(citation["page"]):
                                citation = {**citation, "page": reference["page"]}
                            citations.append({**hit, "citation": citation})
                        engineering = check_case(case, {**response, "citations_used": citations}, corpus)
                    yield {"profile": profile, "suite": suite, "case": case, "request": payload.model_dump(),
                           "milestones": milestones, "elapsed_ms": elapsed, "response": response,
                           "engineering": engineering}


def run_sse_checks(base_url, old_book, new_book):
    client = build_opener(ProxyHandler({}))
    old_second = next(ch for ch in old_book["chapters"] if ch["title"].startswith("第二章"))
    old_first = next(ch for ch in old_book["chapters"] if ch["title"].startswith("第一章"))
    new_chapter, = new_book["chapters"]
    topic = "遵义会议有什么意义？"
    followup = "那它对长征有什么影响？"
    cases = [
        ("old_book", topic, old_book, old_second, "approved", None, None),
        ("new_book", topic, new_book, new_chapter, "approved", None, None),
        ("new_book_spirit", "长征形成了什么精神？", new_book, new_chapter, "approved", None, None),
        ("followup", followup, new_book, new_chapter, "approved", topic, "遵义会议对长征有什么影响？"),
        ("reset_context", followup, new_book, new_chapter, "blocked", None, None),
        ("ambiguous_reference", followup, new_book, new_chapter, "blocked", "遵义会议和长征是什么关系？", None),
        ("wrong_chapter", "长征形成了什么精神？", old_book, old_first, "blocked", None, None),
        ("new_topic", "新式整军运动如何开展？", new_book, new_chapter, "blocked", topic, None),
        ("wrong_book_chapter_pair", topic, new_book, old_second, "error", None, None),
    ]
    for name, query, book, chapter, decision, previous, effective in cases:
        payload = {"query": query, "textbook_id": book["textbook_id"], "chapter_id": chapter["chapter_id"],
                   "previous_question": previous}
        req = Request(base_url.rstrip("/") + "/retrieve/stream", json.dumps(payload).encode("utf-8"),
                      {"Content-Type": "application/json", "Accept": "text/event-stream"})
        started = time.perf_counter()
        events = []
        with client.open(req, timeout=30) as response:
            assert response.headers.get_content_type() == "text/event-stream"
            event = None
            for line in response:
                if line.startswith(b"event: "):
                    event = line[7:].strip().decode()
                elif line.startswith(b"data: "):
                    events.append({"type": event, "at_ms": round((time.perf_counter() - started) * 1000, 3),
                                   "data": json.loads(line[6:])})
        terminal = events[-1]
        result = terminal["data"]
        citations = result.get("citations_used", [])
        phase_names = [entry["data"].get("stage") for entry in events if entry["type"] == "progress"]
        checks = {
            "terminal": terminal["type"] == ("error" if decision == "error" else "result"),
            "decision": decision == "error" or result.get("final_decision", {}).get("status") == decision,
            "answer_visibility": bool(result.get("answer")) == (decision == "approved"),
            "rewritten_query": result.get("effective_query") == effective,
            "citation_scope": all(hit["citation"]["doc"] == book["title"]
                                  and hit["citation"]["section"].split(" / ")[0] == chapter["title"]
                                  for hit in citations + result.get("hybrid_hits", [])),
            "expected_citations": bool(citations) == (decision == "approved"),
            "clarification": bool(result.get("clarification")) == (name in {"reset_context", "ambiguous_reference"}),
            "progress_contract": all(set(entry["data"]) == {"stage"} for entry in events
                                     if entry["type"] == "progress") and phase_names == (
                ["retrieval", "generation", "review"] if decision == "approved"
                else ["retrieval"] if decision == "error"
                else [] if name in {"reset_context", "ambiguous_reference"}
                else ["retrieval", "review"]),
        }
        yield {"id": name, "request": payload, "expected_decision": decision, "checks": checks, "events": events}


def summarize(run):
    scored = []
    for row in run:
        case, response = row["case"], row["response"]
        expected, required = set(case["expected_chunk_ids"]), set(case["expected_citation_ids"])
        ranked = response["hybrid_hits"]
        score = score_hits(ranked, expected, required, 3)
        score6 = score_hits(ranked, expected, required, 6)
        cited = [item["id"] for item in response["citations_used"]]
        scored.append({"id": case["id"], "profile": row["profile"], "suite": row["suite"], "query": case["query"],
                       "expected_ids": sorted(expected), "required_ids": sorted(required),
                       "top3_ids": [h["id"] for h in ranked[:3]], "cited_ids": cited,
                       "recall3": score["recall"], "rr3": score["reciprocal_rank"],
                       "all_required3": score["all_required"], "all_required6": score6["all_required"],
                       "missing_required3": score["missing_required_ids"], "decision": response["final_decision"]["status"],
                       "elapsed_ms": row["elapsed_ms"],
                       "engineering_failed": None if row["engineering"] is None else
                       [name for name, ok in row["engineering"]["checks"].items() if not ok]})
    return scored


def write_summary(output, scored, special):
    with (output / "per-question.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(scored[0]))
        writer.writeheader()
        writer.writerows(scored)
    lines = ["# 智证思政 2.0 逐题评测", "",
             "同一工作区分别运行 V1 规则＋图谱和 V2 四路 RRF＋章节重排。V2 运行 PostgreSQL 与本地 BGE。",
             "V2 限原教材用于控制检索范围。旧标签尚未扩展到新教材证据，全库和限库指标都按原标签计分。",
             "全部使用本地模板，耗时为 API 处理器端到端时间。无标签题不纳入 Recall，结果不代表人工内容通过率。", "",
             "| 题集 | 配置 | 标注题 | Recall@3 | MRR@3 | 必需证据齐@3 | 必需证据齐@6 | 工程检查 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    metrics = {}
    for suite in ("acceptance", "supplement"):
        metrics[suite] = {}
        for profile in ("v1", "v2_all", "v2_old_book"):
            group = [r for r in scored if r["suite"] == suite and r["profile"] == profile]
            labeled = [r for r in group if r["recall3"] is not None]
            required = [r for r in group if r["all_required3"] is not None]
            engineering = [r for r in group if r["engineering_failed"] is not None]
            row = dict(labeled=len(labeled), recall3=mean(r["recall3"] for r in labeled),
                       mrr3=mean(r["rr3"] for r in labeled), required=len(required),
                       all_required3=sum(r["all_required3"] for r in required),
                       all_required6=sum(r["all_required6"] for r in required),
                       engineering_passed=sum(not r["engineering_failed"] for r in engineering),
                       engineering_checked=len(engineering), mean_elapsed_ms=mean(r["elapsed_ms"] for r in group),
                       no_label_decisions=dict(Counter(r["decision"] for r in group if r["recall3"] is None)))
            metrics[suite][profile] = row
            ec = f'{row["engineering_passed"]}/{len(engineering)}' if engineering else "—"
            lines.append(f'| {suite} | {profile} | {len(labeled)} | {row["recall3"]:.2%} | {row["mrr3"]:.4f} | '
                         f'{row["all_required3"]}/{len(required)} | {row["all_required6"]}/{len(required)} | {ec} |')
    lines += ["", "## 2.0 变化与缺口", ""]
    paired = {(r["suite"], r["id"], r["profile"]): r for r in scored}
    for row in scored:
        if row["profile"] != "v2_all":
            continue
        baseline = paired[(row["suite"], row["id"], "v1")]
        if row["recall3"] != baseline["recall3"] or row["engineering_failed"]:
            lines.append(f'- {row["id"]} · Recall@3 {baseline["recall3"]} → {row["recall3"]} · '
                         f'前三缺证据 {row["missing_required3"]} · 工程缺口 {row["engineering_failed"]}。')
    lines += ["", "## SSE 专项", ""]
    for row in special:
        failed = [key for key, ok in row["checks"].items() if not ok]
        lines.append(f'- {row["id"]} · {"通过" if not failed else "失败 " + "、".join(failed)}。')
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalog = read_catalog()["textbooks"]
    old, = (row for row in catalog if row["title"] == "中国共产党思想政治教育史")
    new, = (row for row in catalog if row["title"] == "中国近现代史纲要（2021年版）")
    corpus = {row["id"]: row for row in _load_demo_knowledge_base()}
    # Include the second book in provenance checks but keep the original evidence labels fixed.
    db_rows = json.loads(run_textbook_psql("""
        SELECT json_agg(json_build_object('id', c.chunk_id, 'text', c.body, 'citation',
            json_build_object('doc', t.title, 'section', c.section_path, 'page', c.pdf_page)))
        FROM zhizheng.chunks c JOIN zhizheng.chapters s USING (chapter_id)
        JOIN zhizheng.textbooks t USING (textbook_id);
    """))
    assert len(corpus) == 308 and len(db_rows) == 317
    for row in db_rows:
        corpus.setdefault(row["id"], row)
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    fingerprint = run_textbook_psql("""
        SELECT count(*), md5(string_agg(to_jsonb(c)::text, ',' ORDER BY chunk_id)),
               string_agg(DISTINCT embedding_snapshot, ',') FROM zhizheng.chunks c;
    """).strip()
    meta = {"started_at": datetime.now().astimezone().isoformat(), "command": [str(Path(__file__).name), *os.sys.argv[1:]],
            "head": subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}", "rev-parse", "HEAD"],
                                            cwd=ROOT, text=True).strip(),
            "db_fingerprint_and_snapshot": fingerprint, "paid_calls": 0, "generator": "template",
            "input_sha256": {p.relative_to(ROOT).as_posix(): sha(p) for p in [
                DEFAULT_CASES, SUPPLEMENT_CASES, *FORMAL_CHUNKS_PATHS, DEMO_TRIPLES_PATH,
                Path(__file__).resolve(), ROOT / "src/retriever/hybrid_retriever.py",
            ]}}
    (output / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    raw = []
    with (output / "raw-questions.jsonl").open("x", encoding="utf-8") as stream:
        for row in run_cases(load_suites(corpus), corpus, old):
            raw.append(row)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    special = []
    with (output / "raw-sse.jsonl").open("x", encoding="utf-8") as stream:
        for row in run_sse_checks(args.api_base_url, old, new):
            special.append(row)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    metrics = write_summary(output, summarize(raw), special)
    print(json.dumps({"output": str(output), "question_runs": len(raw), "metrics": metrics,
                      "sse": {r["id"]: [k for k, ok in r["checks"].items() if not ok] for r in special}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
