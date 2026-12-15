import json
from unittest.mock import patch

import pytest

from src.generator.llm_provider import OLLAMA_MODELS, answer_schema, get_llm_provider, review_schema
from src.reviewer.semantic_checker import EvidenceAlignmentError, validate_meeting_date


@pytest.mark.parametrize("model", OLLAMA_MODELS)
def test_ollama_local_structured_chat(monkeypatch, model):
    monkeypatch.setenv("DACHUANG_OLLAMA_MODEL", model)
    provider = get_llm_provider("ollama")
    provider.system_prompt = "教材选句"
    provider.response_format = answer_schema(True, ["E1S1"])
    with patch("src.generator.llm_provider.http.client.HTTPConnection") as connect:
        conn = connect.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"done": True, "message": {"content": '{"quote_ids":["E1S1"]}'}})
        result = provider.generate("长征")
        connect.assert_called_once_with("127.0.0.1", 11435, timeout=18)
        method, path, body, headers = conn.request.call_args.args
        assert (method, path) == ("POST", "/api/chat")
        data = json.loads(body)
        assert data["model"] == model and "Authorization" not in headers
        assert data["format"]["properties"]["quote_ids"]["items"]["enum"] == ["E1S1"]
        assert data["messages"][0]["content"] == "教材选句"
        assert result.status == "success" and result.provider_name == "ollama:" + model
        assert conn.close.called
        response.read.return_value = b'{"done":true,"done_reason":"length"}'
        assert provider.generate("问题").status == "truncated_response"
        conn.request.side_effect = TimeoutError
        assert provider.generate("问题").status == "timeout"


def test_ollama_rejects_external_models(monkeypatch):
    monkeypatch.setenv("DACHUANG_OLLAMA_MODEL", "other-cloud")
    with patch("src.generator.llm_provider.http.client.HTTPConnection") as connect:
        assert get_llm_provider("ollama").generate("问题").status == "invalid_model"
        connect.assert_not_called()


def test_review_schema_preserves_negative_decisions():
    schema = review_schema(True, 3)["properties"]
    assert schema["answers_question"] == {"type": "boolean"}
    assert schema["checks"]["minItems"] == schema["checks"]["maxItems"] == 3
    assert "causality_supported" in schema["checks"]["items"]["required"]


def test_meeting_date_requires_event_alignment():
    query = "遵义会议在什么时候召开？"
    quote = "1935年1月7日，红军攻克遵义，1月15日至17日，中共中央在此召开政治局扩大会议，即遵义会议。"
    validate_meeting_date(query, [{"text": "1935年1月15日至17日。", "supports": [{"quote": quote}]}])
    for answer, source in [
        ("1935年1月7日。", quote),
        ("1935年2月28日。", "1935年2月28日，在遵义召开团以上干部会议，正式传达了遵义会议精神。"),
    ]:
        with pytest.raises(EvidenceAlignmentError):
            validate_meeting_date(query, [{"text": answer, "supports": [{"quote": source}]}])
