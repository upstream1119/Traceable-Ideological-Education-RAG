"""Generate from scoped evidence, check sources and apply the final policy."""

from time import perf_counter

from src.agents.agent_trace import build_agent_trace, build_final_decision
from src.reviewer.evidence_coverage import requested_detail_needs_review
from src.reviewer.policy_checker import check_policy_risk
from src.reviewer.source_checker import check_answer_sources
from src.utils.runtime_audit import record_audit_event


def run_answer_workflow(query_text, answer_hits, hybrid_hits, query_entities, display_route,
                        *, pg_profile, rrf_profile, on_progress, generate_answer):
    started = perf_counter()
    if on_progress is not None and answer_hits:
        on_progress("generation")
    review_started = None

    def begin_review():
        nonlocal review_started
        if review_started is not None:
            return
        review_started = perf_counter()
        if on_progress is not None:
            on_progress("review")

    generated = generate_answer(
        query_text, answer_hits, on_review=begin_review,
        evidence_first=pg_profile,
        target_grade=display_route["target_grade"], focus_entities=query_entities,
    )
    begin_review()
    record_audit_event(
        "generation_complete", duration_ms=round((review_started - started) * 1000, 3),
        mode=generated.get("generator_mode"), provider=generated.get("generator_provider"),
        provider_status=generated.get("provider_status"), used_fallback=generated.get("used_fallback"),
        failure_stage=generated.get("failure_stage"),
        citation_ids=[citation["id"] for citation in generated["citations_used"]],
    )
    started = review_started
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

    return generated, source_check, policy_check, agent_trace, final_decision
