import asyncio
import json
from threading import Event

import pytest

from src.api import main as api
from src.generator.llm_provider import LLMGenerationResult
from src.generator import evidence_generator
from src.retriever.postgres_textbooks import TextbookStoreUnavailable


@pytest.mark.parametrize("status", ["approved", "needs_review", "blocked"])
def test_stream_sends_answer_only_after_approval(monkeypatch, status):
    monkeypatch.delenv("DACHUANG_AUDIT_ENABLED", raising=False)

    def run_retrieve(query, target_grade, on_progress):
        for stage in ("retrieval", "generation", "review"):
            on_progress(stage)
        return {
            "answer": "待审核正文",
            "final_decision": {
                "status": status,
                "can_output": status == "approved",
                "review_required": status != "approved",
            },
        }

    monkeypatch.setattr(api, "run_retrieve", run_retrieve)

    async def collect():
        response = await api.retrieve_stream(api.RetrieveRequest(query="测试"))
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(collect())
    assert len(frames) == 4
    assert [json.loads(frame.splitlines()[1][6:]) for frame in frames[:-1]] == [
        {"stage": "retrieval"}, {"stage": "generation"}, {"stage": "review"},
    ]
    assert all("待审核正文" not in frame for frame in frames[:-1])
    result = json.loads(frames[-1].splitlines()[1][6:])
    assert result["final_decision"]["status"] == status
    assert result["answer"] == ("待审核正文" if status == "approved" else "")


def test_stream_disconnect_stops_worker_at_next_progress_boundary(monkeypatch):
    released = Event()
    stopped = Event()

    def run_retrieve(query, target_grade, on_progress):
        on_progress("retrieval")
        try:
            assert released.wait(timeout=5)
            on_progress("generation")
        except api.StreamDisconnected:
            stopped.set()
            raise
        pytest.fail("断连后不应进入生成")

    monkeypatch.setattr(api, "run_retrieve", run_retrieve)

    async def disconnect():
        response = await api.retrieve_stream(api.RetrieveRequest(query="测试"))
        iterator = response.body_iterator
        try:
            frame = await asyncio.wait_for(anext(iterator), timeout=5)
            assert '"stage": "retrieval"' in frame
        finally:
            await iterator.aclose()
            released.set()
        assert await asyncio.to_thread(stopped.wait, 5)

    asyncio.run(disconnect())


def test_stream_dependency_failure_ends_with_error(monkeypatch):
    def run_retrieve(query, target_grade, on_progress):
        on_progress("retrieval")
        raise TextbookStoreUnavailable("PostgreSQL 教材库无法读取")

    monkeypatch.setattr(api, "run_retrieve", run_retrieve)

    async def collect():
        response = await api.retrieve_stream(api.RetrieveRequest(query="测试"))
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(collect())
    assert len(frames) == 2
    assert frames[-1].startswith("event: error\n")
    assert "PostgreSQL 教材库无法读取" in frames[-1]


def test_stream_distinguishes_online_timeout_from_generated_answer(monkeypatch):
    class TimedOutProvider:
        def generate(self, prompt):
            return LLMGenerationResult("", "qwen", "provider_timeout")

    monkeypatch.setenv("DACHUANG_RETRIEVE_MODE", "local")
    monkeypatch.setenv("DACHUANG_RETRIEVAL_PROFILE", "v1")
    monkeypatch.setenv("DACHUANG_GENERATOR_MODE", "llm")
    monkeypatch.delenv("DACHUANG_VECTOR_BACKEND", raising=False)
    monkeypatch.setattr(evidence_generator, "get_llm_provider", lambda name: TimedOutProvider())

    async def collect():
        response = await api.retrieve_stream(api.RetrieveRequest(query="1977年恢复高考采用什么招生办法？"))
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(collect())
    assert frames[-1].startswith("event: result\n")
    result = json.loads(frames[-1].splitlines()[1][6:])
    assert result["provider_status"] == "provider_timeout"
    assert result["used_fallback"] is True
    assert result["failure_stage"] == "generation"


@pytest.mark.parametrize("decision", [None, {}, {"status": "approved", "can_output": 1, "review_required": False},
                                      {"status": "needs_review", "can_output": False, "review_required": True}])
def test_both_transports_withhold_draft(monkeypatch, decision):
    monkeypatch.setattr(api, "run_retrieve", lambda *args, **kwargs: {"answer": "DRAFT", "final_decision": decision})
    payload = api.RetrieveRequest(query="question")
    assert api.retrieve(payload)["answer"] == ""

    async def collect():
        response = await api.retrieve_stream(payload)
        return [frame async for frame in response.body_iterator]

    frames = asyncio.run(collect())
    assert frames[-1].startswith("event: result") and "DRAFT" not in "".join(frames)


def test_local_budget_checked_before_inference():
    from src.generator.llm_provider import OllamaProvider
    assert OllamaProvider().generate("x" * 8192).status == "context_budget_exceeded"


def test_local_evidence_preserves_complete_ranked_prefix():
    first = {"id": "a", "text": "first"}
    second = {"id": "b", "text": "中" * 2000}
    assert evidence_generator.fit_local_evidence("q", [first, first, second]) == [first]
    assert evidence_generator.fit_local_evidence("q", [second]) == [second]
