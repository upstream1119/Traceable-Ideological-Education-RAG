"""智证思政启动器，支持模板、本地 Ollama 和在线千问。"""
import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SERVICE = "zhizheng-sizheng"


def port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"127.0.0.1:{port}已被占用或不可绑定；请换端口，不要关闭未知进程。") from exc


def read_health(url):
    # 本地检查不走系统HTTP代理。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=2) as response:
        data = json.load(response)
    if data.get("status") != "ok" or data.get("service") != SERVICE:
        raise ValueError("健康响应不是本项目API")
    return data


def wait_healthy(url, process, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"服务进程提前退出，退出码{process.returncode}；请查看本轮日志。")
        try:
            return read_health(url)
        except (OSError, ValueError, urllib.error.URLError):
            time.sleep(.2)
    raise RuntimeError(f"健康检查超时：{url}；请查看本轮日志。")


def stop_owned(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        # 仅停止本启动器刚创建且仍存活的PID及其子进程，不枚举/终止其他服务。
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def check_environment(api_port, web_port):
    if api_port == web_port or any(not 1 <= p <= 65535 for p in (api_port, web_port)):
        raise RuntimeError("前后端端口必须不同，且处于1—65535。")
    missing = [name for name in ("fastapi", "uvicorn", "pydantic", "numpy", "faiss", "openai")
               if importlib.util.find_spec(name) is None]
    if missing:
        raise RuntimeError("当前Python环境缺少：" + "、".join(missing) + "；请切换已有环境，安装须另行批准。")
    node = shutil.which("node")
    if not node or not (WEB / "node_modules/vite/bin/vite.js").is_file():
        raise RuntimeError("未找到Node或web现有Vite依赖；不会自动安装，请检查环境。")
    required = [ROOT / f"data/processed/text_chunks_sizheng_v{i}.jsonl" for i in range(1, 6)]
    required += [ROOT / "data/graph/force_graph.json", ROOT / "data/processed/routed_timeline_manifest.json",
                 WEB / "public/images/xiaohongjun.png"]
    if any(not p.is_file() for p in required):
        raise RuntimeError("运行数据或形象文件不完整；请核对当前代码与资产版本。")
    port_available(api_port); port_available(web_port)
    return node


def local_json(port, path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/{path}", timeout=3) as response:
        return json.load(response)


def warm_local_model(model):
    print("正在预热本地模型，首次加载可能需要一分钟…", flush=True)
    start = time.monotonic()
    payload = {"model": model, "stream": False, "keep_alive": "10m",
               "messages": [], "options": {"num_ctx": 8192}}
    request = urllib.request.Request("http://127.0.0.1:11435/api/chat",
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120) as response:
        if json.load(response).get("done") is not True:
            raise RuntimeError("本地模型预热未完成")
    print(f"本地模型已加载，用时 {time.monotonic() - start:.1f} 秒", flush=True)


def ensure_local_services(env, children, streams, directory):
    """Reuse the lab container. Own only host processes started here."""
    name = "zhizheng-pg-lab-postgres-1"
    result = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                            capture_output=True, timeout=12)
    if result.returncode:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=12).returncode:
            raise RuntimeError("无法连接 Docker 引擎，请启动 Docker Desktop 后重试。")
        raise RuntimeError("未找到现有教材容器，请按运行说明准备数据库。")
    if result.stdout.strip() != b"true":
        subprocess.run(["docker", "start", name], check=True, timeout=45)
    env["DACHUANG_PG_TRANSPORT"] = "pool"
    snapshot = Path(env.get("ZHIZHENG_BGE_PATH", Path.home() /
        ".cache/huggingface/hub/models--BAAI--bge-small-zh-v1.5/snapshots/7999e1d3359715c523056ef9478215996d62a620"))
    encoder = env.get("ZHIZHENG_BGE_PYTHON", str(Path(sys.executable).parent.parent / "verimind_MedAudit_env/python.exe"))
    ollama = env.get("ZHIZHENG_OLLAMA", "D:/AI/Ollama-0.40.22/ollama.exe")
    for port, path, command in [
        (18196, "model", [encoder, "-B", "scripts/run_bge_encoder.py", str(snapshot)]),
        (11435, "api/tags", [ollama, "serve"]),
    ]:
        try:
            local_json(port, path)
            continue
        except OSError:
            port_available(port)
        child_env = env.copy()
        if port == 11435:
            child_env.update(OLLAMA_HOST="127.0.0.1:11435",
                             OLLAMA_MODELS=env.get("ZHIZHENG_MODELS", "D:/AI/Ollama/Ollama_Models"))
        log = (directory / f"service-{port}.log").open("x", encoding="utf8")
        streams.append(log)
        child = subprocess.Popen(command, cwd=ROOT, env=child_env, stdout=log, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        children.append(child)
        deadline = time.monotonic() + 75
        while child.poll() is None and time.monotonic() < deadline:
            try:
                local_json(port, path)
                break
            except OSError:
                time.sleep(.4)
        else:
            raise RuntimeError(f"依赖服务 {port} 启动失败，请查看对应日志")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--web-port", type=int, default=5179)
    parser.set_defaults(local_model="qwen3:4b-instruct-2507-q4_K_M")
    generation = parser.add_mutually_exclusive_group()
    generation.add_argument("--online", action="store_true", help="每次提交优先通过通义千问生成回答")
    generation.add_argument("--ollama", nargs="?", const="qwen3:4b-instruct-2507-q4_K_M",
                            choices=("qwen3.5:4b", "qwen3:4b-instruct-2507-q4_K_M"),
                            help="通过本机 11435 端口运行千问")
    parser.add_argument("--retrieval-profile", choices=("v1", "rrf", "postgres"), default="v1")
    parser.add_argument("--bge-index-dir", type=Path)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--duration-seconds", type=float, default=0,
                        help="验收时定时退出；默认0表示运行至Ctrl+C")
    parser.add_argument("--trace", action="store_true", help="在本地记录问题、候选回答和耗时")
    parser.add_argument("--profile", choices=["local"], help="本机双教材与 Ollama，自动启动依赖")
    args = parser.parse_args()
    if args.profile:
        if args.online or args.retrieval_profile == "rrf":
            parser.error("本地完整模式与在线或独立 RRF 配置互斥")
        args.ollama = args.ollama or parser.get_default("local_model")
        args.retrieval_profile = "postgres"
    if args.retrieval_profile == "rrf" and (args.bge_index_dir is None or not args.bge_index_dir.is_dir()):
        parser.error("rrf 需要 --bge-index-dir 指向本地对照索引目录")
    mode = "local/llm" if args.online or args.ollama else "local/template"
    children, streams = [], []
    run_dir = None
    try:
        if not 0 <= args.duration_seconds <= 86400:
            raise RuntimeError("运行时长须为0—86400秒，0表示持续运行。")
        node = check_environment(args.api_port, args.web_port)
        api_url, web_url = f"http://127.0.0.1:{args.api_port}", f"http://127.0.0.1:{args.web_port}"
        if args.check_only:
            print(json.dumps({"ok": True, "python": sys.executable, "node": node,
                              "api_url": api_url, "web_url": web_url, "mode": mode}, ensure_ascii=False))
            return 0
        run_dir = ROOT / "outputs/local_runs" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        run_dir.mkdir(parents=True, exist_ok=False)
        env = dict(os.environ)
        env.update({"PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "1",
                    "DACHUANG_RETRIEVE_MODE": "local", "DACHUANG_GENERATOR_MODE": mode.split("/")[1],
                    "DACHUANG_LLM_PROVIDER": "qwen" if args.online else "stub",
                    "DACHUANG_VECTOR_BACKEND": "", "DACHUANG_AUDIT_ENABLED": "1" if args.trace else "0",
                    "VITE_RETRIEVE_MODE": "api", "VITE_API_BASE_URL": "/api",
                    "DACHUANG_API_PROXY_TARGET": api_url})
        env["DACHUANG_RETRIEVAL_PROFILE"] = args.retrieval_profile
        if args.ollama:
            env.update(DACHUANG_LLM_PROVIDER="ollama", DACHUANG_OLLAMA_MODEL=args.ollama)
            print(f"本机 Ollama 127.0.0.1:11435 / {args.ollama}", flush=True)
        if args.profile:
            ensure_local_services(env, children, streams, run_dir)
            warm_local_model(args.ollama)
        env["VITE_LOCAL_MODEL"] = "1" if args.ollama else "0"
        env["VITE_TEXTBOOK_FILTERS"] = "1" if args.retrieval_profile == "postgres" else "0"
        if args.bge_index_dir is not None:
            env["DACHUANG_BGE_INDEX_DIR"] = str(args.bge_index_dir.resolve())
        for script in ("sync-display-assets.mjs", "verify-display-assets.mjs"):
            with (run_dir / (script + ".log")).open("x", encoding="utf-8") as output:
                result = subprocess.run([node, str(WEB / "scripts" / script)], cwd=WEB, env=env,
                                        stdout=output, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                raise RuntimeError("展示资产同步或校验失败，请查看日志；未启动服务。")
        commands = [
            ([sys.executable, "-B", "-m", "uvicorn", "src.api.main:app", "--host", "127.0.0.1", "--port", str(args.api_port)], ROOT, "backend.log"),
            ([node, str(WEB / "node_modules/vite/bin/vite.js"), "--host", "127.0.0.1", "--port", str(args.web_port), "--strictPort"], WEB, "frontend.log"),
        ]
        runtime = {"profile": mode, "python": sys.executable, "node": node,
                   "api_url": api_url, "web_url": web_url,
                   "configuration": {key: env[key] for key in (
                       "DACHUANG_RETRIEVE_MODE", "DACHUANG_GENERATOR_MODE", "DACHUANG_VECTOR_BACKEND",
                       "DACHUANG_AUDIT_ENABLED", "DACHUANG_RETRIEVAL_PROFILE",
                       "VITE_RETRIEVE_MODE", "VITE_API_BASE_URL", "VITE_TEXTBOOK_FILTERS", "DACHUANG_API_PROXY_TARGET")},
                   "private_env_files_modified": False}
        if args.ollama:
            runtime["configuration"].update(DACHUANG_LLM_PROVIDER="ollama", DACHUANG_OLLAMA_MODEL=args.ollama)
        for command, cwd, log_name in commands:
            stream = (run_dir / log_name).open("x", encoding="utf-8")
            streams.append(stream)
            process = subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            children.append(process)
        runtime["owned_pids"] = [p.pid for p in children]
        with (run_dir / "runtime.json").open("x", encoding="utf-8") as stream:
            json.dump(runtime, stream, ensure_ascii=False, indent=2)
        wait_healthy(api_url + "/health", children[-2])
        wait_healthy(web_url + "/api/health", children[-1])
        if args.profile:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    api_url + "/ready", timeout=25) as response:
                print(json.dumps(json.load(response), ensure_ascii=False), flush=True)
        print(json.dumps({"ready": True, "web_url": web_url, "health": api_url + "/health",
                          "proxy_health": web_url + "/api/health", "logs": str(run_dir),
                          "mode": mode, "stop": "Ctrl+C"}, ensure_ascii=False), flush=True)
        deadline = time.monotonic() + args.duration_seconds if args.duration_seconds else None
        while deadline is None or time.monotonic() < deadline:
            if any(p.poll() is not None for p in children):
                raise RuntimeError("服务意外退出，正在清理本启动器的其他进程；请查看日志。")
            time.sleep(.2)
        return 0
    except KeyboardInterrupt:
        print("正在停止本次启动的服务。", flush=True)
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ready": False, "error": str(exc), "logs": str(run_dir) if run_dir else None},
                         ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        for process in reversed(children):
            stop_owned(process)
        for stream in streams:
            stream.close()


if __name__ == "__main__":
    raise SystemExit(main())
