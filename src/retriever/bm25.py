"""Small in-memory BM25 index for the formal textbook corpus."""

from collections import Counter, defaultdict
import math
import re
import unicodedata


_WORD = re.compile(r"[\u3400-\u9fff]+|[a-z]+|[0-9]+")


def tokenize(text: str) -> list[str]:
    """Use overlapping Han bigrams and whole Latin or numeric words."""
    tokens = []
    for word in _WORD.findall(unicodedata.normalize("NFKC", text).casefold()):
        if "\u3400" <= word[0] <= "\u9fff":
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
        else:
            tokens.append(word)
    return tokens


class BM25Index:
    def __init__(self, documents: dict[str, str]):
        self.lengths = {}
        postings = defaultdict(list)
        for doc_id, text in documents.items():
            terms = Counter(tokenize(text))
            self.lengths[doc_id] = terms.total()
            for term, count in terms.items():
                postings[term].append((doc_id, count))
        size = len(documents)
        self.average_length = sum(self.lengths.values()) / max(size, 1) or 1.0
        self.postings = dict(postings)
        self.idf = {term: math.log1p((size - len(hits) + 0.5) / (len(hits) + 0.5))
                    for term, hits in self.postings.items()}

    def search(self, query: str, top_k: int) -> list[tuple[str, float]]:
        if top_k <= 0:
            return []
        k1, b = 1.2, 0.75
        scores: dict[str, float] = defaultdict(float)
        for term in dict.fromkeys(tokenize(query)):
            for doc_id, count in self.postings.get(term, ()):
                length_factor = 1 - b + b * self.lengths[doc_id] / self.average_length
                scores[doc_id] += self.idf[term] * count * (k1 + 1) / (count + k1 * length_factor)
        return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
