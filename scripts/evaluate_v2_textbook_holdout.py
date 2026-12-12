"""Run a frozen textbook holdout through the local V2 API in template mode."""

import argparse
import json
from pathlib import Path

from verify_v2_delivery import NEW_BOOK, OLD_BOOK, catalog, stream


PREFIX = "chunk_jinxiandaishi_2021_ch05_s02_"
CASES = (
    ("single", "遵义会议增选谁为中央政治局常委？", None, "new", ("03",), None),
    ("multi", "从遵义会议解决的主要问题，到会后中央红军如何摆脱围追堵截，教材分别怎么讲？",
     None, "new", ("03", "05"), None),
    ("time", "湘江战役、黎平会议与遵义会议的先后顺序是什么？", None, "new", ("02", "03"), None),
    ("missing", "遵义会议有多少名代表？请说明 ZUNYI404 名册编号。", None, "blocked", (), None),
    ("ambiguous", "这次会议的决定是什么？", "黎平会议和遵义会议如何比较？", "clarify", (), None),
    ("session_a", "它有什么影响？", "遵义会议有什么意义？", "new", (), "遵义会议有什么影响？"),
    ("session_b", "它有什么影响？", "长征形成了什么精神？", "new", (), "长征有什么影响？"),
    ("session_a_next", "它有什么影响？", "遵义会议有什么意义？", "new", (), "遵义会议有什么影响？"),
    ("new_session", "它有什么影响？", None, "clarify", (), None),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    books = catalog(args.api_base)
    assert OLD_BOOK in books
    book = books[NEW_BOOK]
    chapter, = book["chapters"]
    args.output.mkdir(parents=True, exist_ok=False)
    results = []
    with (args.output / "traces.jsonl").open("x", encoding="utf-8") as raw:
        for name, question, previous, mode, expected, effective in CASES:
            payload = {"query": question, "previous_question": previous,
                       "textbook_id": book["textbook_id"], "chapter_id": chapter["chapter_id"]}
            events = stream(args.api_base, payload)
            event, result = events[-1]
            raw.write(json.dumps({"id": name, "request": payload, "events": events}, ensure_ascii=False) + "\n")
            expected_ids = {PREFIX + item for item in expected}
            citations = result.get("citations_used", [])
            candidates = result.get("hybrid_hits", [])
            status = result.get("final_decision", {}).get("status")
            checks = {
                "terminal": event == "result",
                "scope": all(hit["citation"]["doc"] == NEW_BOOK for hit in citations + candidates),
                "decision": status == ("approved" if mode == "new" else "blocked"),
                "expected_top3": expected_ids <= {hit["id"] for hit in candidates[:3]},
                "expected_citations": expected_ids <= {hit["id"] for hit in citations},
                "clarification": bool(result.get("clarification")) == (mode == "clarify"),
                "effective_query": result.get("effective_query") == effective,
                "answer_visible": bool(result.get("answer")) == (mode == "new"),
            }
            results.append({"id": name, "expected": sorted(expected_ids), "checks": checks,
                            "failed": [name for name, passed in checks.items() if not passed]})
    summary = {"passed": sum(not item["failed"] for item in results), "total": len(results), "cases": results}
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return int(summary["passed"] != summary["total"])


if __name__ == "__main__":
    raise SystemExit(main())
