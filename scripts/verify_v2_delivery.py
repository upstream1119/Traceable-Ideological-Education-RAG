"""Replay a local V2 delivery in an isolated PostgreSQL container and volume."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from prepare_postgres_textbooks import ROOT, digest
from run_local import stop_owned
from src.retriever.postgres_textbooks import run_textbook_psql


CLIENT = build_opener(ProxyHandler({}))
NEW_BOOK = "中国近现代史纲要（2021年版）"
OLD_BOOK = "中国共产党思想政治教育史"
TOPIC = "遵义会议有什么意义？"
FOLLOWUP = "那它对长征有什么影响？"


def request(url, payload=None):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    return CLIENT.open(Request(url, body, {"Content-Type": "application/json"}), timeout=25)


def wait_for(url, process):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"启动进程提前退出，请查看日志：{url}")
        try:
            with CLIENT.open(url, timeout=2) as response:
                return json.load(response)
        except (URLError, TimeoutError):
            time.sleep(0.25)
    raise TimeoutError(f"启动超时：{url}")


def port_check(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.bind(("127.0.0.1", port))


@contextmanager
def process(command, log, env):
    with log.open("x", encoding="utf-8") as stream:
        child = subprocess.Popen(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            yield child
        finally:
            stop_owned(child)


def compose_command(project):
    prefix = []
    if os.name == "nt":
        path = ROOT.as_posix()
        prefix = ["wsl.exe", "-d", "Ubuntu-26.04", "--cd", f"/mnt/{path[0].lower()}{path[2:]}", "--"]
    return [*prefix, "docker", "compose", "--env-file", "outputs/postgres/lab-password.env",
            "-f", "data/postgres/compose.test.yml", "-p", project]


def inspect_database():
    return json.loads(run_textbook_psql("""
        SELECT json_build_object(
            'textbooks', (SELECT count(*) FROM zhizheng.textbooks),
            'chapters', (SELECT count(*) FROM zhizheng.chapters),
            'chunks', count(*),
            'fingerprint', md5(string_agg(to_jsonb(c)::text, ',' ORDER BY chunk_id)),
            'started_at', pg_postmaster_start_time(),
            'model_snapshot', string_agg(DISTINCT embedding_snapshot, ',')
        ) FROM zhizheng.chunks c;
    """))


def catalog(base):
    with request(base + "/textbooks") as response:
        return {book["title"]: book for book in json.load(response)["textbooks"]}


def stream(base, payload):
    with request(base + "/retrieve/stream", payload) as response:
        assert response.headers.get_content_type() == "text/event-stream"
        frames = [frame for frame in response.read().decode("utf-8").split("\n\n") if frame.startswith("event: ")]
    events = []
    for frame in frames:
        event, data = frame.splitlines()
        events.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def verify_query(base, book, chapter, query, previous=None):
    payload = {"query": query, "textbook_id": book["textbook_id"], "chapter_id": chapter["chapter_id"],
               "previous_question": previous}
    events = stream(base, payload)
    assert events[-1][0] == "result"
    assert [event for event, _ in events] == ["progress", "progress", "progress", "result"]
    assert [stage["stage"] for _, stage in events[:-1]] == ["retrieval", "generation", "review"]
    result = events[-1][1]
    citations = result["citations_used"]
    assert result["final_decision"]["status"] == "approved" and citations and result["answer"]
    assert all(row["citation"]["doc"] == book["title"]
               and row["citation"]["section"].split(" / ")[0] == chapter["title"] for row in citations)
    return {"query": query, "effective_query": result.get("effective_query"),
            "citations": [{"id": hit["id"], "page": hit["citation"]["page"]} for hit in citations]}


def verify_unavailable(base, payload, expected):
    events = stream(base, payload)
    assert events[-1] == ("error", {"message": expected}), events[-1]
    assert all(kind != "result" for kind, _ in events)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-import", type=Path, required=True, help="首批 308 条的 import.psql")
    parser.add_argument("--second-book", type=Path, required=True, help="已核对的第二本教材 JSONL")
    parser.add_argument("--encoder-python", type=Path, required=True, help="可运行 BGE 的 Python")
    parser.add_argument("--snapshot", type=Path, required=True, help="已下载的本地 BGE 快照目录")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--api-port", type=int, default=18337)
    parser.add_argument("--web-port", type=int, default=18338)
    parser.add_argument("--isolated", action="store_true", help="显式运行独立空库验收，结束后移除临时容器")
    args = parser.parse_args()
    if not args.isolated:
        parser.error("空库验收须显式指定 --isolated，日常检查请用 /ready")
    os.environ.pop("DACHUANG_PG_TRANSPORT", None)
    if args.api_port == args.web_port or 18196 in (args.api_port, args.web_port):
        parser.error("API、网页和编码器端口必须不同")
    for port in (18196, args.api_port, args.web_port):
        port_check(port)
    if not (args.encoder_python.is_file() and args.snapshot.is_dir()):
        parser.error("BGE Python 或本地快照路径无效")
    source_sql = args.base_import.read_bytes()
    batch_digest = digest(args.second_book.read_bytes())
    args.output.mkdir(parents=True, exist_ok=False)
    project = "zhizheng-v2-check-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
    os.environ["DACHUANG_PG_CONTAINER"] = f"{project}-postgres-1"
    os.environ.pop("DACHUANG_PG_DATABASE", None)
    env = {**os.environ, "FAISS_OPT_LEVEL": "generic", "OMP_NUM_THREADS": "1", "PYTHONUTF8": "1"}
    compose = compose_command(project)
    base = f"http://127.0.0.1:{args.web_port}/api"
    encoder = [str(args.encoder_python.resolve()), "-B", "scripts/run_bge_encoder.py", str(args.snapshot.resolve())]
    app = [sys.executable, "-B", "scripts/run_local.py", "--retrieval-profile", "postgres",
           "--api-port", str(args.api_port), "--web-port", str(args.web_port)]
    receipt = {"project": project, "started_at": datetime.now().astimezone().isoformat(),
               "generator": "template", "paid_calls": 0, "base_import_sha256": digest(source_sql),
               "second_book_sha256": batch_digest, "web_base": base, "checks": {}}
    checks = receipt["checks"]

    def update():
        command = [sys.executable, "-B", "scripts/update_postgres_textbooks.py", str(args.second_book.resolve())]
        return json.loads(subprocess.check_output(command, cwd=ROOT, env=env, text=True, encoding="utf-8"))

    try:
        subprocess.run([*compose, "up", "-d", "--wait"], cwd=ROOT, env=env, check=True, timeout=90)
        run_textbook_psql((ROOT / "data/postgres/01_schema.sql").read_text(encoding="utf-8"), timeout=30)
        run_textbook_psql(source_sql.decode("utf-8"), timeout=60)
        before = inspect_database()
        assert (before["textbooks"], before["chapters"], before["chunks"]) == (1, 11, 308)
        checks["fresh_import"] = before
        with process(app, args.output / "launcher-first.log", env) as launcher:
            wait_for(base + "/health", launcher)
            assert list(catalog(base)) == [OLD_BOOK]
            with process(encoder, args.output / "encoder-first.log", env) as service:
                assert wait_for("http://127.0.0.1:18196/model", service)["snapshot"] == before["model_snapshot"]
                checks["incremental_import"] = update()
                assert checks["incremental_import"] == {"added": 9, "updated": 0, "unchanged": 0, "reembedded": 9}
                checks["duplicate_import"] = update()
                assert checks["duplicate_import"] == {"added": 0, "updated": 0, "unchanged": 9, "reembedded": 0}
                books = catalog(base)
                assert set(books) == {OLD_BOOK, NEW_BOOK}
                new = books[NEW_BOOK]
                chapter, = new["chapters"]
                payload = {"query": TOPIC, "textbook_id": new["textbook_id"], "chapter_id": chapter["chapter_id"]}
                checks["first_query"] = verify_query(base, new, chapter, TOPIC)
                checks["followup"] = verify_query(base, new, chapter, FOLLOWUP, TOPIC)
                assert checks["followup"]["effective_query"] == "遵义会议对长征有什么影响？"
                imported = inspect_database()
                assert (imported["textbooks"], imported["chapters"], imported["chunks"]) == (2, 12, 317)
                subprocess.run([*compose, "stop", "postgres"], cwd=ROOT, env=env, check=True, timeout=30)
                try:
                    catalog(base)
                    raise AssertionError("数据库停止后不应继续返回目录")
                except HTTPError as error:
                    assert error.code == 503
                checks["database_unavailable"] = verify_unavailable(base, payload, "PostgreSQL 教材库无法读取")
                subprocess.run([*compose, "up", "-d", "--wait"], cwd=ROOT, env=env, check=True, timeout=90)
                restored = inspect_database()
                assert restored["started_at"] != imported["started_at"]
                assert restored["fingerprint"] == imported["fingerprint"]
                checks["database_restart"] = restored
            checks["encoder_unavailable"] = verify_unavailable(base, payload, "本地 BGE 编码器不可用")
            assert catalog(base) == books
        with (process(encoder, args.output / "encoder-restart.log", env) as service,
              process(app, args.output / "launcher-restart.log", env) as launcher):
            wait_for("http://127.0.0.1:18196/model", service)
            wait_for(base + "/health", launcher)
            assert catalog(base) == books
            checks["application_restart"] = verify_query(base, new, chapter, TOPIC)
            assert checks["application_restart"] == checks["first_query"]
    finally:
        stopped = subprocess.run([*compose, "down"], cwd=ROOT, env=env, check=False, timeout=30)
        receipt["isolated_container_stopped"] = stopped.returncode == 0
        receipt["finished_at"] = datetime.now().astimezone().isoformat()
        (args.output / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    if not receipt["isolated_container_stopped"]:
        raise RuntimeError("隔离验收库停止失败")
    print(json.dumps({"output": str(args.output), "checks": list(checks), "project": project}, ensure_ascii=False))


if __name__ == "__main__":
    main()
