import asyncio
import os
from contextlib import asynccontextmanager
from urllib.request import ProxyHandler, build_opener
import json
import logging
from threading import Event
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from src.retriever.hybrid_retriever import retrieve as run_retrieve
from src.retriever.postgres_textbooks import (
    ID_PATTERN, close_pool, search_textbooks, TextbookScopeNotFound, TextbookStoreUnavailable, postgres_enabled, read_catalog,
)
from src.utils.runtime_audit import audit_request, record_audit_event
from src.vector.local_bge import LocalVectorUnavailable


@asynccontextmanager
async def lifespan(app):
    try:
        yield
    finally:
        close_pool()


app = FastAPI(title="智证思政", lifespan=lifespan)
logger = logging.getLogger(__name__)


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4096, description="用户查询文本")
    target_grade: Literal[
        "primary",
        "junior_high",
        "senior_high",
        "university",
    ] | None = Field(default=None, description="可选目标学段")
    textbook_id: str | None = Field(default=None, pattern=ID_PATTERN, description="限定教材")
    chapter_id: str | None = Field(default=None, pattern=ID_PATTERN, description="限定章节")
    previous_question: str | None = Field(default=None, max_length=4096, description="当前会话最近的主题问题")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "zhizheng-sizheng"}


@app.get("/ready")
def ready():
    checks = {"status": "ok", "service": "zhizheng-sizheng"}
    if postgres_enabled():
        try:
            corpus, hits = search_textbooks("教材", None, None, 1)
            if not hits:
                raise TextbookStoreUnavailable("教材库为空")
            checks.update(chunks=len(corpus), encoder="bge", database=os.getenv("DACHUANG_PG_TRANSPORT", "psql"))
        except (TextbookStoreUnavailable, LocalVectorUnavailable) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    if os.getenv("DACHUANG_LLM_PROVIDER") == "ollama":
        from src.generator.llm_provider import OLLAMA_MODELS
        model = os.getenv("DACHUANG_OLLAMA_MODEL", OLLAMA_MODELS[0])
        try:
            with build_opener(ProxyHandler({})).open("http://127.0.0.1:11435/api/tags", timeout=3) as response:
                names = [x["name"] for x in json.load(response)["models"]]
            if model not in OLLAMA_MODELS or model not in names:
                raise ValueError
            checks["model"] = model
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=503, detail="本地模型不可用") from exc
    return checks


@app.get("/textbooks")
def textbooks() -> dict:
    if not postgres_enabled():
        raise HTTPException(status_code=503, detail="当前运行配置未启用 PostgreSQL 教材库")
    try:
        return read_catalog()
    except TextbookStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _retrieve_scope(payload):
    scope = payload.model_dump(include={"textbook_id", "chapter_id"}, exclude_none=True)
    if scope and not postgres_enabled():
        raise HTTPException(status_code=503, detail="当前运行配置未启用 PostgreSQL 教材库")
    return scope


def _run_query(payload, scope, *, transport="json", **options):
    if payload.previous_question:
        options["previous_question"] = payload.previous_question
    with audit_request(payload.model_dump(), transport=transport) as audit:
        try:
            response = run_retrieve(payload.query, target_grade=payload.target_grade, **scope, **options)
        except TextbookScopeNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (LocalVectorUnavailable, TextbookStoreUnavailable) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        decision = response.get("final_decision") or {}
        approved = (decision.get("status") == "approved" and decision.get("can_output") is True
                    and decision.get("review_required") is False)
        if not approved and "answer" in response:
            if audit is not None:
                audit["withheld_answer"] = response["answer"]
            response = {**response, "answer": ""}
        if audit is not None:
            response["runtime_audit"] = {
                "request_id": audit["request_id"],
                "saved": False,
            }
            audit["response"] = response
            decision = response.get("final_decision", {})
            record_audit_event(
                "response_ready", effective_query=response.get("effective_query", payload.query),
                clarification=bool(response.get("clarification")),
                decision=decision,
                citation_ids=[citation["id"] for citation in response.get("citations_used", [])],
            )
        return response


@app.post("/retrieve")
def retrieve(payload: RetrieveRequest) -> dict:
    return _run_query(payload, _retrieve_scope(payload))


class StreamDisconnected(Exception):
    pass


@app.post("/retrieve/stream", response_class=StreamingResponse)
async def retrieve_stream(payload: RetrieveRequest):
    scope = _retrieve_scope(payload)

    async def events():
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        disconnected = Event()

        def emit(event, data):
            if disconnected.is_set():
                raise StreamDisconnected()
            loop.call_soon_threadsafe(queue.put_nowait, (event, data))

        def run():
            try:
                result = _run_query(
                    payload, scope, transport="sse",
                    on_progress=lambda stage: emit("progress", {"stage": stage}),
                )
                emit("result", result)
            except StreamDisconnected:
                return
            except HTTPException as exc:
                if not disconnected.is_set():
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", {"message": exc.detail}))
            except Exception:
                logger.exception("Question stream failed")
                if not disconnected.is_set():
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", {"message": "问答处理失败，请重试。"}))

        worker = asyncio.create_task(asyncio.to_thread(run))
        try:
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if event in {"result", "error"}:
                    return
        finally:
            disconnected.set()
            worker.cancel()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
