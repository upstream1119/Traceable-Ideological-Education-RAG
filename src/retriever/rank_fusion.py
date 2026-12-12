"""Shared ranking logic for the four-route retrieval profile and its evaluation."""

from collections import defaultdict

from src.retriever.section_reranker import rerank_hits_by_query_terms


RRF_K = 60


def reciprocal_rank_fusion(rankings, *, vector_weight=1.0):
    contributions = defaultdict(dict)
    for route, ids in rankings.items():
        for rank, doc_id in enumerate(dict.fromkeys(ids), 1):
            contributions[doc_id][route] = rank
    candidates = []
    for doc_id, routes in contributions.items():
        score = sum((vector_weight if route == "bge_faiss" else 1.0) / (RRF_K + rank)
                    for route, rank in routes.items())
        candidates.append({"id": doc_id, "score": score, "routes": routes})
    return sorted(candidates, key=lambda item: (-item["score"], item["id"]))


def rerank_sections(query, ranking, corpus):
    if not ranking:
        return []
    highest = ranking[0]["score"]
    hits = [{**corpus[hit["id"]], "rrf_score": hit["score"], "routes": hit["routes"],
             "vector_score": hit["score"] / highest} for hit in ranking]
    return [{"id": hit["id"], "score": hit["vector_score"], "rrf_score": hit["rrf_score"],
             "section_boost": hit["rerank_boost"], "routes": hit["routes"]}
            for hit in rerank_hits_by_query_terms(query, hits)]
