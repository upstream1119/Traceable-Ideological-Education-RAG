import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import uuid4


AUDIT_ROOT = Path(__file__).resolve().parents[2] / "outputs" / "runtime_audit"
_current_record = ContextVar("runtime_audit_record", default=None)


def record_audit_event(stage: str, **details) -> None:
    record = _current_record.get()
    if record is not None:
        record["events"].append({
            "stage": stage,
            "elapsed_ms": round((perf_counter() - record["_clock"]) * 1000, 3),
            **details,
        })


def record_corpus_version(corpus, *, embedding_snapshot=None) -> None:
    if _current_record.get() is None:
        return
    chunks = sorted(
        ((hit["id"], hit.get("title"), hit.get("text"), hit.get("citation")) for hit in corpus),
        key=lambda item: item[0],
    )
    content = json.dumps(chunks, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    record_audit_event(
        "corpus_version", chunk_count=len(chunks),
        sha256=sha256(content.encode("utf-8")).hexdigest(),
        embedding_snapshot=embedding_snapshot,
    )


@contextmanager
def audit_request(request: dict, *, transport: str = "json"):
    if os.getenv("DACHUANG_AUDIT_ENABLED", "") != "1":
        yield None
        return

    started = datetime.now(timezone.utc)
    record = {
        "schema_version": 2,
        "request_id": uuid4().hex,
        "started_at": started.isoformat(),
        "request": request,
        "transport": transport,
        "_clock": perf_counter(),
        "events": [],
    }
    token = _current_record.set(record)
    try:
        yield record
    except Exception as exc:
        record["error_type"] = type(exc).__name__
        raise
    finally:
        _current_record.reset(token)
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        record["duration_ms"] = round((perf_counter() - record.pop("_clock")) * 1000, 3)
        metadata = record.get("response", {}).get("runtime_audit")
        try:
            folder = AUDIT_ROOT / started.strftime("%Y-%m-%d")
            folder.mkdir(parents=True, exist_ok=True)
            if metadata is not None:
                metadata["saved"] = True
            with (folder / f'{record["request_id"]}.json').open(
                "x", encoding="utf-8",
            ) as stream:
                json.dump(record, stream, ensure_ascii=False, indent=2)
        except (OSError, TypeError, ValueError):
            if metadata is not None:
                metadata["saved"] = False
                metadata["error"] = "write_failed"
