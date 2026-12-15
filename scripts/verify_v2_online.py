"""Run four bounded V2 release checks through the SSE endpoint."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import time

from verify_v2_delivery import FOLLOWUP, NEW_BOOK, OLD_BOOK, TOPIC, catalog, stream


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default="http://127.0.0.1:5179/api")
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--template-preflight", action="store_true")
    mode.add_argument("--approved-call-limit", type=int, choices=[8])
    args = parser.parse_args()
    books = catalog(args.api_base)
    old, new = books[OLD_BOOK], books[NEW_BOOK]
    second = next(ch for ch in old["chapters"] if ch["title"].startswith("第二章"))
    first = next(ch for ch in old["chapters"] if ch["title"].startswith("第一章"))
    fifth, = new["chapters"]
    spirit = "长征形成了什么精神？"
    cases = [
        ("old_book", TOPIC, old, second, None, "approved", None),
        ("new_book", TOPIC, new, fifth, None, "approved", None),
        ("followup", FOLLOWUP, new, fifth, TOPIC, "approved", "遵义会议对长征有什么影响？"),
        ("wrong_chapter", spirit, old, first, None, "blocked", None),
    ]
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"started_at": datetime.now().astimezone().isoformat(),
              "mode": "template" if args.template_preflight else "online",
              "approved_call_limit": args.approved_call_limit, "cases": []}
    with (args.output / "traces.jsonl").open("x", encoding="utf-8") as raw:
        for name, query, book, chapter, previous, expected, effective in cases:
            payload = {"query": query, "textbook_id": book["textbook_id"],
                       "chapter_id": chapter["chapter_id"], "previous_question": previous}
            started = time.perf_counter()
            events = stream(args.api_base, payload)
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            event, result = events[-1]
            raw.write(json.dumps({"id": name, "request": payload, "events": events}, ensure_ascii=False) + "\n")
            raw.flush()
            citations = result.get("citations_used", [])
            decision = result.get("final_decision", {})
            checks = {
                "result": event == "result",
                "decision": decision.get("status") == expected,
                "answer_visible": bool(result.get("answer")) == (expected == "approved"),
                "effective_query": result.get("effective_query") == effective,
                "citations_present": bool(citations) == (expected == "approved"),
                "citations_in_scope": all(hit["citation"]["doc"] == book["title"] and
                                          hit["citation"]["section"].split(" / ")[0] == chapter["title"]
                                          and hit["citation"]["page"] is not None for hit in citations),
            }
            if expected == "approved":
                checks["generation_mode"] = (result.get("generator_mode") == "template" if args.template_preflight
                                             else result.get("generator_mode") == "llm" and result.get("used_fallback") is False)
            report["cases"].append({"id": name, "decision": decision.get("status"),
                                    "provider_status": result.get("provider_status"),
                                    "failure_stage": result.get("failure_stage"),
                                    "elapsed_ms": elapsed, "checks": checks})
    report["finished_at"] = datetime.now().astimezone().isoformat()
    (args.output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return int(not all(all(case["checks"].values()) for case in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
