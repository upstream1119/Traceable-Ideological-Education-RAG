import pytest

from src.api.main import RetrieveRequest, retrieve
from src.retriever import hybrid_retriever


@pytest.mark.parametrize(("query", "previous", "expected"), [
    ("那它对长征有什么影响？", "遵义会议有什么意义？", "遵义会议对长征有什么影响？"),
    ("这次会议在哪里召开？", "遵义会议有什么意义？", "遵义会议在哪里召开？"),
    ("那后来呢？", "遵义会议有什么意义？", "关于遵义会议，后来呢？"),
    ("延安整风有什么特点？", "遵义会议有什么意义？", "延安整风有什么特点？"),
    ("那它有什么影响？", "遵义会议和长征是什么关系？", None),
    ("这次会议的决定是什么？", "黎平会议和遵义会议如何比较？", None),
    ("那它有什么影响？", None, None),
])
def test_context_rewrite(query, previous, expected):
    assert hybrid_retriever.resolve_followup(query, previous, hybrid_retriever.MOCK_ENTITY_MAP) == expected


def test_followup_search_uses_current_scope_and_preserves_original_question(monkeypatch):
    monkeypatch.setenv("DACHUANG_RETRIEVE_MODE", "local")
    monkeypatch.setenv("DACHUANG_RETRIEVAL_PROFILE", "postgres")
    monkeypatch.setenv("DACHUANG_GENERATOR_MODE", "template")
    monkeypatch.delenv("DACHUANG_AUDIT_ENABLED", raising=False)
    book, chapter = "a" * 64, "b" * 64
    calls = []

    def search(query, *args):
        calls.append((query, *args))
        return [], []

    monkeypatch.setattr(hybrid_retriever, "search_textbooks", search)
    result = retrieve(RetrieveRequest(query="那它对长征有什么影响？", previous_question="遵义会议有什么意义？",
                                      textbook_id=book, chapter_id=chapter))
    assert calls == [("遵义会议对长征有什么影响？", book, chapter, hybrid_retriever.VECTOR_TOP_K)]
    assert result["query"] == "那它对长征有什么影响？"
    assert result["effective_query"] == "遵义会议对长征有什么影响？"
    assert not result["citations_used"] and result["final_decision"]["status"] == "blocked"

    calls.clear()
    result = retrieve(RetrieveRequest(query="那它对长征有什么影响？", textbook_id=book, chapter_id=chapter))
    assert not calls and result["clarification"]
    assert result["answer"] == "" and result["final_decision"]["can_output"] is False
