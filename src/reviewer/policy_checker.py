PASS_STATUS = "pass"
WARNING_STATUS = "warning"
NEED_REVIEW_STATUS = "need_review"
SEVERITY_NONE = "none"
SEVERITY_LOW = "low"
SEVERITY_MEDIUM = "medium"
SEVERITY_HIGH = "high"
SEVERITY_ORDER = {
    SEVERITY_NONE: 0,
    SEVERITY_LOW: 1,
    SEVERITY_MEDIUM: 2,
    SEVERITY_HIGH: 3,
}

DECISION_OPTIONS = [
    "通过",
    "需要修改",
    "需要专家复核",
    "不能输出",
]
ANNOTATION_REQUIRED_FIELDS = [
    "decision",
    "reason",
    "corrected_suggestion",
]

ABSOLUTE_CLAIM_PHRASES = [
    "唯一原因",
    "必然导致",
    "完全证明",
    "彻底解决",
    "毫无问题",
    "永远正确",
    "不可能出错",
]

HISTORICAL_CONTEXT_TERMS = [
    "国民党被俘",
    "起义部队",
    "投诚部队",
    "阶级斗争",
    "政治路线",
]

FEEDBACK_LABEL_OPTIONS = [
    "通过",
    "证据不足",
    "表述不够稳妥",
    "历史语境不清",
    "政治动员维度不全",
    "结论超出材料",
    "需要专家复核",
]

POLICY_REVIEW_DIMENSIONS = [
    {
        "id": "evidence_alignment",
        "name": "证据支撑",
        "description": "判断回答中的结论是否能被当前 citation 证据支撑。",
    },
    {
        "id": "citation_integrity",
        "name": "溯源完整性",
        "description": "判断 citation 的文献、章节、页码是否足够完整。",
    },
    {
        "id": "expression_safety",
        "name": "表述稳妥性",
        "description": "判断是否存在绝对化、扩大化或不够严谨的政治表述。",
    },
    {
        "id": "historical_context",
        "name": "历史语境",
        "description": "判断回答是否交代清楚历史阶段、对象和语境。",
    },
    {
        "id": "mobilization_completeness",
        "name": "政治动员完整性",
        "description": "判断政治动员、鼓舞士气等回答是否覆盖理想信念、组织纪律、宣传鼓动和生活关怀等必要维度。",
    },
    {
        "id": "expert_feedback",
        "name": "专家反馈",
        "description": "记录赵老师或研究生标注时关注的审查理由。",
    },
]

EVIDENCE_BOUNDARY_PHRASES = [
    "仅依据当前检索到的证据",
    "仅依据给定证据",
    "只依据给定证据",
    "根据当前检索到的证据",
    "根据给定证据",
    "证据显示",
    "从材料看",
]

MOBILIZATION_REVIEW_TERMS = [
    "长征",
    "政治动员",
    "鼓舞士气",
    "士气",
    "部队战斗力",
]

MOBILIZATION_DIMENSION_TERMS = {
    "ideal_belief": [
        "理想信念",
        "革命目标",
        "革命理想",
        "革命信念",
        "革命精神",
        "信仰",
        "为什么而战",
    ],
    "organization_discipline": [
        "组织建设",
        "连队党支部",
        "党支部",
        "组织纪律",
        "纪律",
        "党员模范",
        "组织整顿",
    ],
    "propaganda_mobilization": [
        "宣传鼓动",
        "政治宣传",
        "政治工作",
        "思想动员",
        "战前动员",
        "政治动员",
    ],
    "life_care": [
        "关心战士生活",
        "生活关怀",
        "生活保障",
        "阶级友爱",
        "草鞋",
        "粮食",
        "伤病员",
    ],
}


def _build_feedback_collection(
    stage: str,
    recommended_reviewer: str,
    expert_review_priority: str,
) -> dict:
    return {
        "stage": stage,
        "recommended_reviewer": recommended_reviewer,
        "expert_review_priority": expert_review_priority,
        "review_dimensions": POLICY_REVIEW_DIMENSIONS,
        "label_options": FEEDBACK_LABEL_OPTIONS,
        "decision_options": DECISION_OPTIONS,
        "required_fields": ANNOTATION_REQUIRED_FIELDS,
    }


def _contains_any(text: str, phrases: list[str]) -> list[str]:
    return [phrase for phrase in phrases if phrase in text]


def _matched_mobilization_dimensions(text: str) -> list[str]:
    matched = []
    for dimension, terms in MOBILIZATION_DIMENSION_TERMS.items():
        if _contains_any(text, terms):
            matched.append(dimension)
    return matched


def _needs_mobilization_completeness_review(text: str) -> bool:
    topic_hits = _contains_any(text, MOBILIZATION_REVIEW_TERMS)
    if "长征" not in topic_hits:
        return False
    if not any(term in topic_hits for term in ["政治动员", "鼓舞士气", "士气", "部队战斗力"]):
        return False

    matched_dimensions = _matched_mobilization_dimensions(text)
    life_only = matched_dimensions == ["life_care"]
    return life_only or len(matched_dimensions) < 3


def _add_issue(
    issues: list[str],
    risk_types: list[str],
    review_items: list[dict],
    risk_type: str,
    issue: str,
    severity: str,
    suggestion: str,
    expert_focus: str,
    dimension: str,
) -> None:
    if risk_type not in risk_types:
        risk_types.append(risk_type)
    issues.append(issue)
    review_items.append(
        {
            "risk_type": risk_type,
            "dimension": dimension,
            "severity": severity,
            "reason": issue,
            "suggestion": suggestion,
            "expert_focus": expert_focus,
        }
    )


def _max_severity(review_items: list[dict]) -> str:
    max_level = SEVERITY_NONE
    for item in review_items:
        severity = item.get("severity", SEVERITY_NONE)
        if SEVERITY_ORDER.get(severity, 0) > SEVERITY_ORDER[max_level]:
            max_level = severity
    return max_level


def _build_result(
    status: str,
    risk_types: list[str],
    issues: list[str],
    review_items: list[dict],
    suggestion: str,
    reviewer: str,
    priority: str,
    stage: str = "rule_seed",
) -> dict:
    return {
        "status": status,
        "risk_types": risk_types,
        "issues": issues,
        "review_required": status != PASS_STATUS,
        "max_severity": _max_severity(review_items),
        "review_items": review_items,
        "suggestion": suggestion,
        "feedback_collection": _build_feedback_collection(
            stage=stage,
            recommended_reviewer=reviewer,
            expert_review_priority=priority,
        ),
    }


def check_policy_risk(
    answer: str, citations_used: list[dict], source_check: dict,
    *, evidence_gaps: list[str] | None = None,
) -> dict:
    """
    政治红线审查智能体最小原型。
    当前定位为专家反馈数据引擎的规则型初筛，不替代赵老师专家审查。
    """
    issues = []
    risk_types = []
    review_items = []

    if not answer.strip() or not citations_used:
        return {
            "status": NEED_REVIEW_STATUS,
            "risk_types": ["evidence_missing"],
            "issues": ["当前回答缺少可用证据支撑，不建议直接输出。"],
            "review_required": True,
            "max_severity": SEVERITY_HIGH,
            "review_items": [
                {
                    "risk_type": "evidence_missing",
                    "dimension": "evidence_alignment",
                    "severity": SEVERITY_HIGH,
                    "reason": "当前回答缺少可用证据支撑，不建议直接输出。",
                    "suggestion": "请补充检索证据，或交由人工复核。",
                    "expert_focus": "请确认该问题是否需要补充资料后再回答。",
                }
            ],
            "suggestion": "请补充检索证据，或交由人工复核。",
            "feedback_collection": _build_feedback_collection(
                stage="student_initial_label",
                recommended_reviewer="研究生或项目组员先初标，赵老师抽样校准。",
                expert_review_priority="high",
            ),
        }

    source_status = source_check.get("status")
    if source_status in {"fail", "no_evidence"}:
        return _build_result(
            status=NEED_REVIEW_STATUS,
            risk_types=["source_check_failed"],
            issues=["溯源审查未通过，回答来源链条不完整。"],
            review_items=[
                {
                    "risk_type": "source_check_failed",
                    "dimension": "citation_integrity",
                    "severity": SEVERITY_HIGH,
                    "reason": "溯源审查未通过，回答来源链条不完整。",
                    "suggestion": "请先修复 citation，再进行政治红线审查。",
                    "expert_focus": "请确认回答是否存在无来源结论或 citation 挂载错误。",
                }
            ],
            suggestion="请先修复 citation，再进行政治红线审查。",
            reviewer="研究生或项目组员先初标，赵老师抽样校准。",
            priority="high",
            stage="student_initial_label",
        )

    if source_status == "warning":
        _add_issue(
            issues,
            risk_types,
            review_items,
            "source_check_warning",
            "溯源审查存在 warning，需要人工复核来源完整性。",
            SEVERITY_MEDIUM,
            "请核对 citation.page、citation.section 与回答内容是否一致。",
            "请专家或研究生确认引用证据是否足以支撑回答。",
            "citation_integrity",
        )

    if (source_check.get("evidence_scope") != "retrieved_evidence"
            and not _contains_any(answer, EVIDENCE_BOUNDARY_PHRASES)):
        _add_issue(
            issues,
            risk_types,
            review_items,
            "missing_scope_statement",
            "回答缺少证据边界说明，可能让使用者误以为结论已经完全定稿。",
            SEVERITY_MEDIUM,
            "补充“仅依据当前检索证据生成”的限定语。",
            "请专家判断该回答是否容易被误解为无条件定论。",
            "evidence_alignment",
        )

    absolute_claims = _contains_any(answer, ABSOLUTE_CLAIM_PHRASES)
    if absolute_claims:
        _add_issue(
            issues,
            risk_types,
            review_items,
            "unsupported_absolute_claim",
            f"回答出现较绝对的表述：{absolute_claims}。需要确认是否超出材料。",
            SEVERITY_HIGH,
            "删除或弱化绝对化表述，并补充证据边界。",
            "请专家确认这些绝对化表述是否符合教材和政治表达口径。",
            "expression_safety",
        )

    if "drafting_background_missing" in (evidence_gaps or []):
        _add_issue(
            issues, risk_types, review_items,
            "historical_context_needs_review",
            "问题要求起草背景，但当前证据仅能确认时间、机构和主要内容，背景缺少直接证据。",
            SEVERITY_MEDIUM,
            "补充经核验的起草背景直接来源；补充前保持人工复核，不作为完整回答展示或播报。",
            "请分别核对主要内容与背景，不以模型复核通过替代缺失证据。",
            "historical_context",
        )

    if "local_generation_unverified" in (evidence_gaps or []):
        _add_issue(
            issues, risk_types, review_items,
            "local_generation_unverified",
            "本地模型未生成通过复核的回答。",
            SEVERITY_MEDIUM,
            "请查看教材原文或重新提问。",
            "请核对本地模型运行状态和证据覆盖情况。",
            "evidence_alignment",
        )

    if "requested_detail_unverified" in (evidence_gaps or []):
        _add_issue(
            issues, risk_types, review_items,
            "requested_detail_unverified",
            "找到主题相关材料，但引用中缺少可直接核实所问细节的证据。",
            SEVERITY_MEDIUM,
            "补充能直接支持该细节的教材来源，或在复核中明确说明证据缺口。",
            "请核对引文是否支持所问的具体数量、地点或名单。",
            "evidence_alignment",
        )

    context_terms = _contains_any(answer, HISTORICAL_CONTEXT_TERMS)
    if context_terms:
        _add_issue(
            issues,
            risk_types,
            review_items,
            "historical_context_needs_review",
            f"回答涉及需要谨慎处理的历史语境：{context_terms}。建议专家抽样复核。",
            SEVERITY_MEDIUM,
            "补充历史阶段、对象和材料依据，避免脱离语境概括。",
            "请专家确认历史语境和表述边界是否稳妥。",
            "historical_context",
        )

    if _needs_mobilization_completeness_review(answer):
        _add_issue(
            issues,
            risk_types,
            review_items,
            "political_mobilization_needs_review",
            "回答涉及长征政治动员或鼓舞士气，但维度可能不够全面，尤其不能只停留在关心战士生活或生活保障层面。",
            SEVERITY_MEDIUM,
            "补充理想信念、革命目标、组织纪律、宣传鼓动、精神激励和生活关怀等维度。",
            "请专家确认长征政治动员类回答是否完整、稳妥，是否需要补充课堂讲解口径。",
            "mobilization_completeness",
        )

    status = WARNING_STATUS if issues else PASS_STATUS
    return _build_result(
        status=status,
        risk_types=risk_types,
        issues=issues,
        review_items=review_items,
        suggestion="建议保留研究生初标与赵老师抽样校准机制。",
        reviewer="低风险样例由研究生或组员初标，高风险和争议样例交赵老师校准。",
        priority="normal" if status == PASS_STATUS else "medium",
    )
