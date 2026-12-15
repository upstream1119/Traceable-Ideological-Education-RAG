from src.reviewer.evidence_coverage import missing_named_terms, requested_detail_needs_review


def test_unmatched_term_blocks_nearest_neighbors_without_requiring_formatting_terms():
    hits = [{"text": "材料说明了会议议程及教材原文。"}]
    assert missing_named_terms("不存在的fictionalabc理论是什么？", hits)
    assert not missing_named_terms("请核对实际 PDF 页码与 MinerU 段落页码。", hits)


def test_count_must_support_requested_population():
    query = "这场会议一共有多少名代表出席？"
    assert requested_detail_needs_review(query, [{"text": "全国录取学生二十七万余名。"}])
    assert not requested_detail_needs_review(query, [{"text": "会议有120名代表出席。"}])


def test_city_is_not_the_specific_venue():
    query = "会议在北京召开的具体会场叫什么？"
    assert requested_detail_needs_review(query, [{"text": "会议在北京召开。"}])
    assert not requested_detail_needs_review(query, [{"text": "会场设在人民大会堂。"}])
