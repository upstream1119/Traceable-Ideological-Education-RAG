"""Resolve supported Chinese follow-ups using the previous question as context."""

import re


_REFERENT = re.compile(
    r"^(?:请问[，,\s]*|(?:那么|那|所以)[，,\s]*)?"
    r"(这次会议|这场会议|该会议|这场运动|这次运动|该运动|这件事|这场事件|"
    r"这个事件|这个人|这个文件|这份文件|这部作品|它|他|她)(?!们|人)"
)
_ELLIPSIS = re.compile(
    r"^(?:那(?:么)?[，,\s]*)?(?:后来呢|然后呢|为什么呢?|"
    r"(?:它的)?(?:背景|意义|原因|结果|影响|主要内容|具体做法|历史意义)(?:是什么|有哪些|呢)?)"
    r"[？?。！!]*$"
)
_GENERIC_ALIASES = {"精神", "革命精神", "潮流", "家书"}
CLARIFICATION = "你想追问哪个人物、事件或文件？请在问题里写出名称。"


def resolve_followup(query: str, previous_question: str | None, aliases: dict[str, str]) -> str | None:
    reference = _REFERENT.match(query)
    if not reference and not _ELLIPSIS.fullmatch(query):
        return query
    if not previous_question:
        return None

    matched = [alias for alias in aliases if alias not in _GENERIC_ALIASES and alias in previous_question]
    candidates = {}
    for alias in sorted(matched, key=len, reverse=True):
        if any(alias in other and alias != other for other in matched):
            continue
        candidates.setdefault(aliases[alias], alias)
    if len(candidates) != 1:
        return None
    subject = next(iter(candidates.values()))
    if reference:
        return subject + query[reference.end():]
    followup = re.sub(r"^那(?:么)?[，,\s]*", "", query)
    return f"关于{subject}，{followup}"
