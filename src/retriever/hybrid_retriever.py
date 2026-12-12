import json
import os
from functools import lru_cache
from pathlib import Path
from time import perf_counter

import numpy as np

from src.agents.agent_trace import build_agent_trace, build_final_decision
from src.generator.evidence_generator import generate_answer
from src.graph.graph_store import (
    build_adjacency,
    build_edge_lookup,
    build_relation_lookup,
    expand_entities,
    find_entity_paths,
    load_triples,
)
from src.retriever.bm25 import BM25Index
from src.retriever.conversation import CLARIFICATION, resolve_followup
from src.retriever.postgres_textbooks import postgres_enabled, search_textbooks
from src.retriever.rank_fusion import reciprocal_rank_fusion, rerank_sections
from src.retriever.section_reranker import QUERY_SECTION_TERMS, rerank_hits_by_query_terms
from src.reviewer.evidence_coverage import missing_named_terms, requested_detail_needs_review
from src.reviewer.policy_checker import check_policy_risk
from src.reviewer.source_checker import check_answer_sources
from src.router.display_router import MODE_EVIDENCE_CARDS, build_display_route
from src.utils.runtime_audit import record_audit_event, record_corpus_version
from src.vector.embedding_provider import QwenEmbeddingProvider
from src.vector.faiss_store import FaissVectorStore
from src.vector.local_bge import retrieve_local_bge


PROJECT_NAME = "多智能体赋能的跨模态零幻觉交互式思政教育系统"
TEAM_MODE = "team"
MOCK_MODE = "mock"
LOCAL_MODE = "local"
FAISS_VECTOR_BACKEND = "faiss"
BM25_TEXT_BACKEND = "bm25"
VECTOR_BACKEND_ENV = "DACHUANG_VECTOR_BACKEND"
FAISS_INDEX_DIR_ENV = "DACHUANG_FAISS_INDEX_DIR"
VECTOR_TOP_K = 3
GRAPH_TOP_K = 3
ALPHA = 0.7
VECTOR_WEIGHT = ALPHA
GRAPH_WEIGHT = 1 - ALPHA
REPO_ROOT = Path(__file__).resolve().parents[2]
FORMAL_CHUNKS_PATHS = (
    REPO_ROOT / "data" / "processed" / "text_chunks_sizheng_v1.jsonl",
    REPO_ROOT / "data" / "processed" / "text_chunks_sizheng_v2.jsonl",
    REPO_ROOT / "data" / "processed" / "text_chunks_sizheng_v3.jsonl",
    REPO_ROOT / "data" / "processed" / "text_chunks_sizheng_v4.jsonl",
    REPO_ROOT / "data" / "processed" / "text_chunks_sizheng_v5.jsonl",
)
DEMO_TRIPLES_PATH = REPO_ROOT / "data" / "graph" / "triples_demo.jsonl"

# 当前阶段用固定词表演示 query -> entities 的流程，后续替换为真实实体识别。
MOCK_ENTITY_MAP = {
    "抗日战争时期党的干部教育": "干部教育",
    "党的干部教育": "干部教育",
    "干部教育": "干部教育",
    "遵义会议": "遵义会议",
    "黎平会议": "黎平会议",
    "长征": "长征",
    "毛泽东": "毛泽东",
    "与妻书": "与妻书",
    "林觉民": "林觉民",
    "抗日战争": "抗日战争",
    "抗战": "抗日战争",
    "嘉兴南湖": "嘉兴南湖",
    "井冈山": "井冈山",
    "延安": "延安",
    "延安整风": "整风运动",
    "红色家书": "红色家书",
    "家书": "红色家书",
    "精神": "革命精神",
    "革命精神": "革命精神",
    "张闻天": "张闻天",
    "宣传鼓动工作提纲": "《党的宣传鼓动工作提纲》",
    "党的宣传鼓动工作提纲": "《党的宣传鼓动工作提纲》",
    "中共中央宣传部": "中共中央宣传部",
    "新式整军运动": "新式整军运动",
    "人民解放军": "人民解放军",
    "国民党起义投诚部队": "被俘、起义部队",
    "国民党投诚部队": "被俘、起义部队",
    "起义投诚部队": "被俘、起义部队",
    "国民党军队": "国民党军队",
    "马克思主义传播": "马克思主义",
    "潮流": "滔滔滚滚的潮流",
    "党的一大": "党的一大",
    "三湾改编": "三湾改编",
    "人民军队": "人民军队",
    "中国人民解放军": "中国人民解放军",
    "被俘和起义部队": "被俘、起义部队",
}

RELATION_TYPE_WEIGHTS = {
    "起草": 0.22,
    "成立": 0.2,
    "任部长": 0.18,
    "确定": 0.18,
    "首创": 0.18,
    "采取": 0.16,
    "开展": 0.16,
    "服从": 0.16,
    "需要": 0.14,
    "传播": 0.14,
    "宣传": 0.14,
    "是": 0.1,
    "关联": 0.04,
}
DEFAULT_RELATION_WEIGHT = 0.08


def _count_keyword_hits(keywords: list[str], content: str) -> int:
    return sum(1 for keyword in keywords if keyword and keyword in content)


@lru_cache(maxsize=1)
def _load_demo_knowledge_base() -> list[dict]:
    items: list[dict] = []
    for chunks_path in FORMAL_CHUNKS_PATHS:
        if not chunks_path.exists():
            continue
        with chunks_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                item.setdefault("entities", [])
                item.setdefault("tags", [])
                item.setdefault("related_entities", item.get("entities", []))
                item.setdefault("topic", "")
                items.append(item)
    return items


@lru_cache(maxsize=1)
def _load_demo_triples() -> list[dict]:
    return load_triples(DEMO_TRIPLES_PATH)


@lru_cache(maxsize=1)
def _load_demo_adjacency() -> dict[str, list[str]]:
    return build_adjacency(_load_demo_triples())


@lru_cache(maxsize=1)
def _load_demo_relation_lookup() -> dict[tuple[str, str], str]:
    return build_relation_lookup(_load_demo_triples())


@lru_cache(maxsize=1)
def _load_demo_edge_lookup() -> dict[tuple[str, str], dict]:
    return build_edge_lookup(_load_demo_triples())


def _resolve_mode() -> str:
    requested_mode = os.getenv("DACHUANG_RETRIEVE_MODE", TEAM_MODE).strip().lower()
    if requested_mode == LOCAL_MODE:
        return LOCAL_MODE
    local_ack = os.getenv("DACHUANG_LOCAL_MOCK_ACK", "").strip()
    if requested_mode == MOCK_MODE and local_ack == "1":
        return MOCK_MODE
    return TEAM_MODE


def _resolve_vector_backend() -> str:
    return os.getenv(VECTOR_BACKEND_ENV, "").strip().lower()


def _resolve_faiss_index_dir() -> Path | None:
    index_dir = os.getenv(FAISS_INDEX_DIR_ENV, "").strip()
    return Path(index_dir) if index_dir else None


def extract_query_entities(query: str, corpus: list[dict] | None = None) -> list[str]:
    corpus = _load_demo_knowledge_base() if corpus is None else corpus
    entities: list[str] = []
    for keyword, entity in MOCK_ENTITY_MAP.items():
        if keyword in query and entity not in entities:
            entities.append(entity)
    for item in corpus:
        for entity in item.get("entities", []):
            if entity in query and entity not in entities:
                entities.append(entity)
    if not entities or set(entities).issubset({"思想政治教育", "政治教育"}):
        for item in corpus:
            for tag in item.get("tags", []):
                if (
                    len(tag) >= 2
                    and tag in query
                    and tag in item.get("title", "")
                    and tag not in entities
                ):
                    entities.append(tag)
    return entities


def _score_vector_hit(query: str, query_entities: list[str], item: dict) -> float:
    score = 0.0
    text = item.get("text", "")
    title = item.get("title", "")
    citation_section = item.get("citation", {}).get("section", "")
    tags = item.get("tags", [])
    topic = item.get("topic", "")

    search_content = _build_search_content(item)
    matched_entities = _matched_entities(query_entities, search_content)
    score += min(len(matched_entities) * 0.35, 0.7)
    text_hits = _count_keyword_hits(query_entities, text)
    title_hits = _count_keyword_hits(query_entities, title)
    section_hits = _count_keyword_hits(query_entities, citation_section)
    score += min(text_hits * 0.18, 0.36)
    score += min(title_hits * 0.2, 0.4)
    score += min(section_hits * 0.12, 0.24)
    if any(tag in query for tag in tags):
        score += 0.1
    if topic and topic in query:
        score += 0.1
    if query and query in text:
        score += 0.15
    return min(score, 0.99)


def _build_search_content(item: dict) -> str:
    citation = item.get("citation", {})
    fields = [
        item.get("title", ""),
        item.get("text", ""),
        item.get("topic", ""),
        citation.get("section", ""),
        " ".join(item.get("entities", [])),
        " ".join(item.get("related_entities", [])),
    ]
    return " ".join(field for field in fields if field)


def _matched_entities(entities: list[str], content: str) -> list[str]:
    return [entity for entity in entities if entity and entity in content]


@lru_cache(maxsize=None)
def _entity_document_frequency(entity: str) -> int:
    if not entity:
        return 0
    return sum(
        1
        for item in _load_demo_knowledge_base()
        if entity in _build_search_content(item)
    )


def _score_specific_entity_matches(
    query_entities: list[str],
    direct_matches: list[str],
) -> float:
    score = 0.0
    for entity in direct_matches:
        if entity not in query_entities or len(entity) < 4:
            continue
        document_frequency = _entity_document_frequency(entity)
        if document_frequency <= 0:
            continue
        score += min(0.12 / document_frequency, 0.08)
    return min(score, 0.12)


def _relation_weight(relation: str) -> float:
    for relation_type, weight in RELATION_TYPE_WEIGHTS.items():
        if relation_type in relation:
            return weight
    return DEFAULT_RELATION_WEIGHT


def _filter_valid_graph_paths(
    paths: list[dict],
    query_entities: list[str],
    related_entities: list[str],
) -> list[dict]:
    query_set = set(query_entities)
    related_set = set(related_entities)
    valid_paths: list[dict] = []

    for path in paths:
        nodes = path.get("path", [])
        relations = path.get("relations", [])
        hops = path.get("hops", 0)
        if not nodes or hops <= 0:
            continue
        if hops > 2 or len(nodes) != hops + 1 or len(relations) != hops:
            continue
        if nodes[0] not in query_set or nodes[-1] not in related_set:
            continue
        if len(set(nodes)) != len(nodes):
            continue
        valid_paths.append(path)

    return valid_paths


def _score_graph_paths(paths: list[dict]) -> float:
    score = 0.0
    for path in paths:
        hops = path.get("hops", 0)
        hop_score = 0.26 if hops == 1 else 0.16
        relation_score = sum(_relation_weight(relation) for relation in path.get("relations", []))
        score += hop_score + relation_score / max(hops, 1)
    return min(score, 0.3)


def _score_graph_hit(
    query_entities: list[str],
    expanded_entities: list[str],
    item: dict,
    adjacency: dict,
    relation_lookup: dict,
    edge_lookup: dict,
) -> tuple[float, list[str], list[dict]]:
    score = 0.0
    content = _build_search_content(item)
    direct_matches = _matched_entities(query_entities, content)
    expanded_matches = _matched_entities(
        [entity for entity in expanded_entities if entity not in query_entities],
        content,
    )

    score += min(len(direct_matches) * 0.34, 0.45)
    score += min(len(expanded_matches) * 0.06, 0.18)
    score += _score_specific_entity_matches(query_entities, direct_matches)
    if direct_matches and expanded_matches:
        score += 0.05

    related_entities = []
    for entity in direct_matches + expanded_matches:
        if entity not in related_entities:
            related_entities.append(entity)

    graph_paths = _filter_valid_graph_paths(
        find_entity_paths(
            query_entities,
            related_entities,
            adjacency,
            relation_lookup,
            max_hops=2,
            edge_lookup=edge_lookup,
        ),
        query_entities,
        related_entities,
    )
    score += _score_graph_paths(graph_paths)

    return min(score, 0.99), related_entities, graph_paths


def retrieve_vector(query: str, query_entities: list[str], top_k: int = VECTOR_TOP_K) -> list[dict]:
    """Compatibility field for the rule, experimental BM25, or FAISS retrieval path."""
    backend = _resolve_vector_backend()
    if backend == BM25_TEXT_BACKEND:
        return _retrieve_bm25(query, top_k)
    if backend == FAISS_VECTOR_BACKEND:
        faiss_hits = _retrieve_faiss_vector(query, top_k=top_k)
        if faiss_hits:
            return faiss_hits

    return _retrieve_rule(query, query_entities, top_k)


def _retrieve_rule(query, query_entities, top_k, corpus=None):
    scored_hits = []
    rank_keys = {}
    for item in (_load_demo_knowledge_base() if corpus is None else corpus):
        score = _score_vector_hit(query, query_entities, item)
        if score <= 0:
            continue
        matches = _matched_entities(query_entities, _build_search_content(item))
        rank_keys[item["id"]] = (
            round(score, 3),
            len(matches),
            _score_specific_entity_matches(query_entities, matches),
        )
        scored_hits.append(
            {
                "id": item["id"],
                "source": item["source"],
                "title": item["title"],
                "text": item["text"],
                "citation": item["citation"],
                "vector_score": round(score, 3),
            }
        )
    scored_hits.sort(key=lambda hit: rank_keys[hit["id"]], reverse=True)
    return scored_hits[:top_k]


@lru_cache(maxsize=1)
def _load_bm25_index():
    return _build_bm25_index(_load_demo_knowledge_base())


def _build_bm25_index(corpus):
    records = {item["id"]: item for item in corpus}
    index = BM25Index({doc_id: _build_search_content(item) for doc_id, item in records.items()})
    return records, index


def _retrieve_bm25(query: str, top_k: int, corpus=None) -> list[dict]:
    records, index = _load_bm25_index() if corpus is None else _build_bm25_index(corpus)
    ranked = index.search(query, top_k)
    if not ranked:
        return []
    highest_score = ranked[0][1]
    hits = []
    for doc_id, score in ranked:
        item = records[doc_id]
        hits.append({
            **{field: item[field] for field in ("id", "source", "title", "text", "citation")},
            # The existing fusion consumes bounded scores. Normalize within this query.
            "vector_score": round(0.99 * score / highest_score, 6),
        })
    return hits


def _retrieve_faiss_vector(query: str, top_k: int = VECTOR_TOP_K) -> list[dict]:
    index_dir = _resolve_faiss_index_dir()
    if not query or index_dir is None:
        return []

    index_path = index_dir / "index.faiss"
    metadata_path = index_dir / "metadata.json"
    if not index_path.exists() or not metadata_path.exists():
        return []

    embedding_result = QwenEmbeddingProvider().embed([query])
    if embedding_result.status != "success" or not embedding_result.vectors:
        return []

    try:
        store = FaissVectorStore.load(index_path, metadata_path)
        hits = store.search(
            np.asarray(embedding_result.vectors[0], dtype="float32"),
            top_k=max(top_k, 5),
        )
    except (OSError, RuntimeError, ValueError):
        return []

    return rerank_hits_by_query_terms(query, hits)[:top_k]


def retrieve_graph(query_entities: list[str], top_k: int = GRAPH_TOP_K, *,
                   corpus=None, graph_evidence_ids=None) -> list[dict]:
    """
    第二路召回：知识图谱召回 (Graph Retrieval)
    架构师视角：基于实体间的明确关系进行游走。优点是“极其精准，逻辑严密（零幻觉底座）”，缺点是“缺乏语义泛化”。
    未来改造：接入真实的 Neo4j 图数据库，使用 Cypher 语句查询 1-hop 或 2-hop 关系节点。
    """
    if graph_evidence_ids is None:
        adjacency = _load_demo_adjacency()
        relations = _load_demo_relation_lookup()
        edges = _load_demo_edge_lookup()
    else:
        triples = []
        for triple in _load_demo_triples():
            sources = [chunk_id for chunk_id in triple["source_chunk_ids"] if chunk_id in graph_evidence_ids]
            if sources:
                triples.append({**triple, "source_chunk_ids": sources})
        adjacency = build_adjacency(triples)
        relations = build_relation_lookup(triples)
        edges = build_edge_lookup(triples)
    expanded_entities = expand_entities(query_entities, adjacency, max_hops=2)
    scored_hits = []
    for item in (_load_demo_knowledge_base() if corpus is None else corpus):
        score, related_entities, graph_paths = _score_graph_hit(
            query_entities,
            expanded_entities,
            item,
            adjacency,
            relations,
            edges,
        )
        if score <= 0:
            continue
        scored_hits.append(
            {
                "id": item["id"],
                "related_entities": related_entities,
                "graph_paths": graph_paths,
                "graph_score": round(score, 3),
            }
        )
    scored_hits.sort(key=lambda hit: hit["graph_score"], reverse=True)
    return scored_hits[:top_k]


def fuse_results(vector_hits: list[dict], graph_hits: list[dict], knowledge_base: list[dict]) -> list[dict]:
    """
    融合层：多路召回合并与重排 (Reranking & Fusion)
    架构师视角：采用加权线性组合机制，兼顾“语义丰富度”与“事实准确性”。
    """
    vector_by_id = {hit["id"]: hit for hit in vector_hits}
    graph_by_id = {hit["id"]: hit for hit in graph_hits}
    fused_ids = sorted(set(vector_by_id) | set(graph_by_id)) # 取两路结果的并集（去重）
    hybrid_hits = []

    for hit_id in fused_ids:
        vector_hit = vector_by_id.get(hit_id)
        graph_hit = graph_by_id.get(hit_id)
        item = next(
            (entry for entry in knowledge_base if entry["id"] == hit_id),
            vector_hit,
        )
        if item is None:
            continue
        vector_score = vector_hit["vector_score"] if vector_hit else 0.0
        graph_score = graph_hit["graph_score"] if graph_hit else 0.0
        # 核心打分公式：通过 VECTOR_WEIGHT(0.7) 和 GRAPH_WEIGHT(0.3) 调节双路比重，答辩时可强调此参数的可调优性。
        hybrid_score = round(
            vector_score * VECTOR_WEIGHT + graph_score * GRAPH_WEIGHT,
            3,
        )
        hybrid_hits.append(
            {
                "id": hit_id,
                "source": item["source"],
                "title": item["title"],
                "text": item["text"],
                "citation": item["citation"],
                "vector_score": vector_score,
                "graph_score": graph_score,
                "related_entities": graph_hit.get("related_entities", []) if graph_hit else [],
                "graph_paths": graph_hit.get("graph_paths", []) if graph_hit else [],
                "hybrid_score": hybrid_score,
            }
        )

    hybrid_hits.sort(key=lambda hit: hit["hybrid_score"], reverse=True)
    return hybrid_hits


def retrieve_rrf(query, entities, graph_hits, corpus, *, postgres_hits=None):
    scoped_corpus = corpus if postgres_hits is not None else None
    vector_hits = retrieve_local_bge(query, corpus, VECTOR_TOP_K) if postgres_hits is None else postgres_hits
    vector_route = "bge_faiss" if postgres_hits is None else "bge_pgvector"
    routes = {
        "rule": _retrieve_rule(query, entities, VECTOR_TOP_K, scoped_corpus),
        "bm25": _retrieve_bm25(query, VECTOR_TOP_K, scoped_corpus),
        vector_route: vector_hits,
        "graph": graph_hits,
    }
    corpus_by_id = {item["id"]: item for item in corpus}
    ranking = reciprocal_rank_fusion({name: [hit["id"] for hit in hits] for name, hits in routes.items()})
    reranked = rerank_sections(query, ranking, corpus_by_id)
    graph_by_id = {hit["id"]: hit for hit in graph_hits}
    vector_by_id = {hit["id"]: hit["vector_score"] for hit in vector_hits}
    hybrid_hits = []
    for hit in reranked:
        doc_id = hit["id"]
        item, graph = corpus_by_id[doc_id], graph_by_id.get(doc_id, {})
        hybrid_hits.append({
            **{key: item[key] for key in ("id", "source", "title", "text", "citation")},
            "vector_score": vector_by_id.get(doc_id, 0.0),
            "graph_score": graph.get("graph_score", 0.0),
            "related_entities": graph.get("related_entities", []),
            "graph_paths": graph.get("graph_paths", []),
            "hybrid_score": hit["score"],
            "rrf_score": hit["rrf_score"],
            "section_boost": hit["section_boost"],
            "route_ranks": hit["routes"],
        })
    return vector_hits, hybrid_hits


def _attach_existing_graph_metadata(corpus):
    originals = {item["id"]: item for item in _load_demo_knowledge_base()}
    evidence_ids = set()
    for item in corpus:
        old = originals.get(item["id"])
        if (old and old["text"] == item["text"] and old["title"] == item["title"]
                and all(str(old["citation"].get(field)) == str(item["citation"][field])
                        for field in ("doc", "section", "page"))):
            evidence_ids.add(item["id"])
            for field in ("entities", "related_entities", "tags", "topic"):
                item[field] = old[field]
    return evidence_ids


def _build_response(
    query: str,
    query_entities: list[str],
    vector_hits: list[dict],
    graph_hits: list[dict],
    hybrid_hits: list[dict],
    generated: dict | None = None,
    source_check: dict | None = None,
    policy_check: dict | None = None,
    agent_trace: list[dict] | None = None,
    final_decision: dict | None = None,
    display_route: dict | None = None,
) -> dict:
    generated = generated or {"answer": "", "citations_used": []}
    source_check = source_check or {
        "status": "no_evidence",
        "issues": [],
        "checked_citation_count": 0,
    }
    policy_check = policy_check or {
        "status": "need_review",
        "risk_types": ["not_checked"],
        "issues": ["政治红线审查尚未执行。"],
        "suggestion": "请执行 policy_check 后再输出。",
        "feedback_collection": {
            "stage": "not_started",
            "recommended_reviewer": "等待规则初筛。",
            "expert_review_priority": "high",
            "label_options": [],
        },
    }
    agent_trace = agent_trace or []
    final_decision = final_decision or {
        "status": "blocked",
        "can_output": False,
        "review_required": True,
        "reason": "三智能体闭环尚未完成。",
    }
    display_route = display_route or build_display_route(query, query_entities)
    return {
        "status": "success",
        "project": PROJECT_NAME,
        "query": query,
        "query_entities": query_entities,
        "vector_hits": vector_hits,
        "graph_hits": graph_hits,
        "hybrid_hits": hybrid_hits,
        "answer": generated["answer"],
        "citations_used": generated["citations_used"],
        "generator_mode": generated.get("generator_mode"),
        "generator_provider": generated.get("generator_provider"),
        "provider_status": generated.get("provider_status"),
        "used_fallback": generated.get("used_fallback"),
        "failure_stage": generated.get("failure_stage"),
        "quality_issues": generated.get("quality_issues", []),
        "teaching_adaptation": generated.get("teaching_adaptation"),
        "source_check": source_check,
        "policy_check": policy_check,
        "agent_trace": agent_trace,
        "final_decision": final_decision,
        "display_route": display_route,
    }


def retrieve(query: str, target_grade: str | None = None, *,
             textbook_id: str | None = None, chapter_id: str | None = None,
             on_progress=None, previous_question: str | None = None) -> dict:
    """
    大组长总控台：混合检索的总编排器。
    不管底层逻辑以后怎么换，这里的 5 步固定流程（实体->向量->图谱->融合->组装）作为工程契约，绝对不能破！
    """
    original_query = (query or "").strip()
    query_text = resolve_followup(original_query, previous_question, MOCK_ENTITY_MAP)
    if query_text is None:
        response = _build_response(
            original_query, [], [], [], [],
            final_decision={"status": "blocked", "can_output": False, "review_required": True,
                            "reason": CLARIFICATION},
            display_route=build_display_route("", [], target_grade=target_grade),
        )
        return {**response, "clarification": CLARIFICATION}
    mode = _resolve_mode()
    pg_profile = postgres_enabled()
    rrf_profile = pg_profile or (mode == LOCAL_MODE and os.getenv("DACHUANG_RETRIEVAL_PROFILE") == "rrf")

    started = perf_counter()
    profile = "postgres" if pg_profile else "rrf" if rrf_profile else mode
    record_audit_event("retrieval_start", profile=profile)
    if on_progress is not None:
        on_progress("retrieval")
    if pg_profile:
        corpus, pg_hits = search_textbooks(query_text, textbook_id, chapter_id, VECTOR_TOP_K)
        evidence_ids = _attach_existing_graph_metadata(corpus)
        query_entities = extract_query_entities(query_text, corpus)
        graph_hits = retrieve_graph(query_entities, corpus=corpus, graph_evidence_ids=evidence_ids)
        vector_hits, hybrid_hits = retrieve_rrf(query_text, query_entities, graph_hits, corpus,
                                               postgres_hits=pg_hits)
    elif mode in {MOCK_MODE, LOCAL_MODE}:
        # 标准双路召回流水线：
        knowledge_base = _load_demo_knowledge_base()
        record_corpus_version(knowledge_base)
        query_entities = extract_query_entities(query_text)
        graph_hits = retrieve_graph(query_entities)
        if rrf_profile:
            vector_hits, hybrid_hits = retrieve_rrf(query_text, query_entities, graph_hits, knowledge_base)
        else:
            vector_hits = retrieve_vector(query_text, query_entities)
            hybrid_hits = fuse_results(vector_hits, graph_hits, knowledge_base)
    else:
        query_entities = []
        vector_hits, graph_hits, hybrid_hits = [], [], []

    display_route = build_display_route(
        query_text,
        query_entities,
        target_grade=target_grade,
    )
    scoped_request = pg_profile and bool(textbook_id or chapter_id)
    if scoped_request:
        # Static display assets have no verified mapping to the selected database scope.
        display_route.update(presentation_mode=MODE_EVIDENCE_CARDS, timeline_ids=[],
                             landmark_ids=[], narrative_character=None)

    # Keep retrieval diagnostics, but don't generate from unrelated nearest neighbors.
    missing_terms = rrf_profile and missing_named_terms(query_text, hybrid_hits)
    missing_scoped_topic = scoped_request and any(
        term in query_text and not any(term in hit["title"] or term in hit["text"] for hit in hybrid_hits)
        for term in QUERY_SECTION_TERMS
    )
    answer_hits = [] if missing_terms or missing_scoped_topic else hybrid_hits
    record_audit_event(
        "retrieval_complete", duration_ms=round((perf_counter() - started) * 1000, 3),
        vector_ids=[hit["id"] for hit in vector_hits],
        graph_ids=[hit["id"] for hit in graph_hits],
        candidate_ids=[hit["id"] for hit in hybrid_hits],
        route_ranks={hit["id"]: hit["route_ranks"] for hit in hybrid_hits if "route_ranks" in hit},
        generation_candidate_ids=[hit["id"] for hit in answer_hits],
        missing_named_terms=bool(missing_terms), missing_scoped_topic=bool(missing_scoped_topic),
    )
    started = perf_counter()
    if on_progress is not None and answer_hits:
        on_progress("generation")
    generated = generate_answer(
        query_text, answer_hits,
        evidence_first=pg_profile,
        target_grade=display_route["target_grade"], focus_entities=query_entities,
    )
    record_audit_event(
        "generation_complete", duration_ms=round((perf_counter() - started) * 1000, 3),
        mode=generated.get("generator_mode"), provider=generated.get("generator_provider"),
        provider_status=generated.get("provider_status"), used_fallback=generated.get("used_fallback"),
        failure_stage=generated.get("failure_stage"),
        citation_ids=[citation["id"] for citation in generated["citations_used"]],
    )
    started = perf_counter()
    if on_progress is not None:
        on_progress("review")
    source_check = check_answer_sources(
        generated["answer"],
        generated["citations_used"],
    )
    if generated.get("evidence_scope") == "retrieved_evidence":
        source_check["evidence_scope"] = "retrieved_evidence"
    evidence_gaps = list(generated.get("evidence_gaps") or [])
    if rrf_profile:
        cited_ids = {hit["id"] for hit in generated["citations_used"]}
        cited_hits = [hit for hit in answer_hits if hit["id"] in cited_ids]
        if requested_detail_needs_review(query_text, cited_hits):
            evidence_gaps.append("requested_detail_unverified")
    policy_check = check_policy_risk(
        generated["answer"],
        generated["citations_used"],
        source_check,
        evidence_gaps=evidence_gaps,
    )
    agent_trace = build_agent_trace(
        query_entities=query_entities,
        hybrid_hits=hybrid_hits,
        generated=generated,
        source_check=source_check,
        policy_check=policy_check,
    )
    final_decision = build_final_decision(source_check, policy_check)
    record_audit_event(
        "review_complete", duration_ms=round((perf_counter() - started) * 1000, 3),
        decision=final_decision, source_status=source_check.get("status"),
        policy_status=policy_check.get("status"), evidence_gaps=evidence_gaps,
    )

    response = _build_response(
        query=original_query,
        query_entities=query_entities,
        vector_hits=vector_hits,
        graph_hits=graph_hits,
        hybrid_hits=hybrid_hits,
        generated=generated,
        source_check=source_check,
        policy_check=policy_check,
        agent_trace=agent_trace,
        final_decision=final_decision,
        display_route=display_route,
    )
    if original_query != query_text:
        response["effective_query"] = query_text
    return response
