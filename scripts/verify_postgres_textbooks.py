"""Verify the textbook import in a dedicated PostgreSQL + pgvector practice database."""

import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "outputs/postgres/2026-12-07-first-import"


def psql(database, *arguments, check=True, compose=False):
    args = list(arguments)
    stdin = None
    prefix = []
    if compose:
        prefix = ["docker", "compose", "-f", str(ROOT / "data/postgres/compose.test.yml"),
                  "exec", "-T", "-e", "PGCLIENTENCODING=UTF8", "postgres"]
        if "-f" in args:
            file_arg = args.index("-f") + 1
            stdin = Path(args[file_arg]).read_text(encoding="utf-8")
            args[file_arg] = "-"
    return subprocess.run(
        [*prefix, "psql", "-X", "-w", "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1", *args]
        if compose else ["psql", "-X", "-w", "-d", database, "-v", "ON_ERROR_STOP=1", *args],
        check=check, capture_output=True, encoding="utf-8", input=stdin,
        env={**os.environ, "PGCLIENTENCODING": "UTF8"},
    )


def scalar(run, statement):
    return run("-At", "-c", statement).stdout.strip()


def fingerprint(run, fixture):
    counts = scalar(run, """
        SELECT (SELECT count(*) FROM zhizheng.textbooks),
               (SELECT count(*) FROM zhizheng.chapters),
               (SELECT count(*) FROM zhizheng.chunks)
    """)
    if counts != "1|11|308":
        raise ValueError(f"教材、章、片段数量不符：{counts}")
    data = scalar(run, """
        SELECT json_build_array(t.textbook_id, t.title, h.chapter_id, h.title,
                                c.chunk_id, c.title, c.body, c.section_path, c.pdf_page,
                                c.embedding_snapshot, c.embedding_input_sha256, c.embedding::text)
        FROM zhizheng.chunks AS c
        JOIN zhizheng.chapters AS h USING (chapter_id)
        JOIN zhizheng.textbooks AS t USING (textbook_id)
        ORDER BY c.chunk_id
    """)
    sample = run("--csv", "-f", str(fixture / "search_example.psql")).stdout
    hits = list(csv.DictReader(StringIO(sample)))
    reference = json.loads((fixture / "offline_verification.json").read_text(encoding="utf-8"))
    expected = reference["top3"]
    actual = [(r["chunk_id"], r["pdf_page"]) for r in hits]
    if actual != [(r["chunk_id"], r["pdf_page"]) for r in expected]:
        raise ValueError(f"章节查询与离线参考结果不一致：{actual}")
    if any(row["chapter"] != reference["selected_chapter"] or
           row["textbook"] != "中国共产党思想政治教育史" or
           abs(float(row["distance"]) - known["distance"]) > 1e-5
           for row, known in zip(hits, expected, strict=True)):
        raise ValueError("查询出现跨章、跨教材或距离偏差")
    return {"data_sha256": sha256(data.encode("utf-8")).hexdigest(),
            "top3": actual, "postmaster_started_at": scalar(run, "SELECT pg_postmaster_start_time()")}


def verify(run, fixture):
    if scalar(run, "SELECT to_regnamespace('zhizheng') IS NOT NULL") != "f":
        raise ValueError("首次验收要求独立练习库且尚无 zhizheng schema")
    run("-f", str(ROOT / "data/postgres/01_schema.sql"))
    run("-f", str(fixture / "import.psql"))
    initial = fingerprint(run, fixture)
    run("-f", str(fixture / "import.psql"))
    if fingerprint(run, fixture) != initial:
        raise ValueError("重复导入后数据发生变化")
    failure = run("-v", "VERBOSITY=verbose", "-c", """
        BEGIN;
        UPDATE zhizheng.chunks SET pdf_page = 'rollback-check'
        WHERE chunk_id = 'chunk_sizheng_v1_117';
        UPDATE zhizheng.chunks SET chapter_id = '__missing_chapter__'
        WHERE chunk_id = 'chunk_sizheng_v1_117';
        COMMIT;
    """, check=False)
    if failure.returncode == 0 or "23503" not in failure.stderr:
        raise ValueError("没有收到预期的外键约束错误 SQLSTATE 23503")
    if fingerprint(run, fixture) != initial:
        raise ValueError("模拟批次失败后数据未完整回滚")
    return initial


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("import", "after-restart"))
    parser.add_argument("--database", required=True, help="独立练习库，名称必须以 _test 结尾")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--compose", action="store_true", help="通过现有 Docker Compose 练习库执行 psql")
    args = parser.parse_args()
    if not args.database.endswith("_test") or not args.database.replace("_", "").isalnum():
        parser.error("请指定独立的 _test 数据库名称，连接信息由 PGHOST 等环境变量提供")

    def run(*command, check=True):
        return psql(args.database, *command, check=check, compose=args.compose)

    if args.phase == "import":
        if args.receipt.exists():
            parser.error("首次验收需要新的记录路径")
        sample = verify(run, args.fixture)
        with args.receipt.open("x", encoding="utf-8") as stream:
            json.dump({**sample, "database": args.database}, stream, ensure_ascii=False, indent=2)
        print("首次导入、章节过滤、重复导入和失败回滚通过")
    else:
        initial = json.loads(args.receipt.read_text(encoding="utf-8"))
        current = fingerprint(run, args.fixture)
        if (args.database != initial["database"] or current["data_sha256"] != initial["data_sha256"]
                or json.dumps(current["top3"]) != json.dumps(initial["top3"])):
            raise ValueError("重启后教材数据或查询结果不一致")
        if current["postmaster_started_at"] == initial["postmaster_started_at"]:
            raise ValueError("未观察到 PostgreSQL 服务重启")
        print("数据库重启后的教材数据与章节查询结果一致")


if __name__ == "__main__":
    main()
