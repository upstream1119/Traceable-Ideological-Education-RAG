import pytest

from src.generator.evidence_generator import generate_answer


@pytest.mark.parametrize(
    ("question", "hits", "expected"),
    [
        (
            "从遵义会议解决的主要问题，到会后中央红军如何摆脱围追堵截，教材分别怎么讲？",
            [
                ("meeting", "遵义会议集中解决了军事和组织问题。"),
                ("action", "会后中央红军通过战略行动摆脱围追堵截。"),
                ("context", "中央红军此前到达湘江。"),
            ],
            ["meeting", "action"],
        ),
        (
            "湘江战役、黎平会议与遵义会议的先后顺序是什么？",
            [
                ("earlier", "湘江战役后，中央政治局在黎平举行会议。"),
                ("later", "1935年1月15日至17日召开遵义会议。"),
                ("commentary", "遵义会议在历史上有重要意义。"),
            ],
            ["earlier", "later"],
        ),
    ],
)
def test_template_cites_distinct_parts_of_a_composite_question(
    monkeypatch, question, hits, expected
):
    monkeypatch.setenv("DACHUANG_GENERATOR_MODE", "template")
    candidates = [{"id": key, "text": body, "hybrid_score": 0.9} for key, body in hits]
    answer = generate_answer(question, candidates)
    assert [citation["id"] for citation in answer["citations_used"]] == expected
