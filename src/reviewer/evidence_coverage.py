"""Conservative checks for identifiable gaps in the evidence used by RRF answers."""

import re


_LATIN_TERM = re.compile(r"[a-z][a-z0-9]{2,}", re.IGNORECASE)
_FORMAT_TERMS = {"pdf", "ocr", "json", "mineru"}
_NUMBER = r"(?:\d+(?:[.,]\d+)*|[零一二三四五六七八九十百千万亿两]+)"

# A generic count is not evidence for a different population or event.
_DETAIL_CHECKS = (
    (r"(?:多少|几)(?:名|位|个)?代表.{0,12}(?:出席|参会)|与会人数|参会代表人数",
     rf"{_NUMBER}\s*(?:名|位|个)\s*(?:与会|参会)?代表"),
    (r"多少(?:座|个)城市.{0,12}(?:派代表|参会|出席)|参会城市数量",
     rf"{_NUMBER}\s*(?:座|个)城市.{{0,12}}(?:派代表|参会|出席)"),
    (r"(?:实际)?任命.{0,10}(?:多少|几).{0,8}辅导员",
     rf"(?:任命|聘任).{{0,8}}{_NUMBER}\s*(?:名|位)\s*(?:政治)?辅导员"),
    (r"(?:第一期|首期).{0,12}(?:招收|招了).{0,10}(?:多少|几).{0,8}(?:学员|学生)",
     rf"(?:第一期|首期).{{0,12}}(?:招收|录取).{{0,6}}{_NUMBER}\s*(?:名|位)\s*(?:学员|学生)"),
    # Venue names and exhaustive lists require direct, finer-grained evidence.
    (r"具体会场|会场叫什么|在哪(?:个|一处)会场",
     r"(?:会场(?:设在|位于|为|是|：)|在)[^。；，、]{1,16}(?:会议室|礼堂|会堂|会议中心)"),
    (r"参会.{0,8}(?:高校|院校).{0,8}(?:完整)?名单|参会的(?:高校|院校)有哪些",
     r"(?:参会|出席).{0,8}(?:高校|院校)(?:名单)?(?:包括|如下|为|：)[^。；]{2,}"),
)


def missing_named_terms(query: str, candidates: list[dict]) -> bool:
    requested = {term.casefold() for term in _LATIN_TERM.findall(query)} - _FORMAT_TERMS
    if not requested:
        return False
    found = {term.casefold() for item in candidates for field in ("title", "text")
             for term in _LATIN_TERM.findall(item.get(field) or "")}
    return requested.isdisjoint(found)


def requested_detail_needs_review(query: str, cited_hits: list[dict]) -> bool:
    if not cited_hits:
        return False
    excerpts = [item.get("text") or "" for item in cited_hits]
    return any(re.search(question, query) and not any(re.search(support, text) for text in excerpts)
               for question, support in _DETAIL_CHECKS)
