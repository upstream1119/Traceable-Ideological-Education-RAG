import { AppError, isAppError } from "../lib/errors";
import { readRetrieveStream, type RetrieveStage } from "../lib/retrieveStream";
import type {
  AgentTraceStep,
  Citation,
  CitationUsed,
  HybridHit,
  PolicyCheck,
  RetrieveRequest,
  RetrieveResponse,
  SourceCheck,
} from "../types/backend";
import type { DisplayRoute, FinalDecisionStatus } from "../types/contract";

export interface RetrieveDataSource {
  retrieve(request: RetrieveRequest): Promise<RetrieveResponse>;
  retrieveStream?(request: RetrieveRequest, options: StreamOptions): Promise<RetrieveResponse>;
}

interface StreamOptions {
  signal: AbortSignal;
  onProgress: (stage: RetrieveStage) => void;
}

export interface TextbookOption {
  textbook_id: string;
  title: string;
  chapters: { chapter_id: string; title: string }[];
}

const scopeId = /^[0-9a-f]{64}$/;

export async function fetchTextbooks(signal: AbortSignal): Promise<TextbookOption[]> {
  const response = await fetch(`${resolveApiBaseUrl()}/textbooks`, { signal });
  if (!response.ok) throw new Error("教材目录读取失败");
  const { textbooks } = await response.json();
  if (!Array.isArray(textbooks) || textbooks.some((book) =>
    !book || typeof book.textbook_id !== "string" || !scopeId.test(book.textbook_id)
    || typeof book.title !== "string" || !Array.isArray(book.chapters) || book.chapters.some((chapter: TextbookOption["chapters"][number]) =>
      !chapter || typeof chapter.chapter_id !== "string" || !scopeId.test(chapter.chapter_id) || typeof chapter.title !== "string"))) {
    throw new Error("教材目录格式异常");
  }
  return textbooks;
}

const DEFAULT_RETRIEVE_TIMEOUT_MS = import.meta.env.VITE_LOCAL_MODEL === "1" ? 135_000 : 45_000;

function resolveApiBaseUrl(configuredBaseUrl = import.meta.env.VITE_API_BASE_URL): string {
  const baseUrl = configuredBaseUrl?.trim();
  if (!baseUrl) {
    throw new AppError(
      "transport",
      "api_base_url_missing",
      "缺少 VITE_API_BASE_URL，无法连接真实 /retrieve。",
    );
  }
  try {
    const parsed = new URL(baseUrl, window.location.origin);
    if (!(baseUrl.startsWith("/") && !baseUrl.startsWith("//")) && !/^https?:\/\//i.test(baseUrl)) throw new Error("scheme");
    if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) throw new Error("shape");
  } catch {
    throw new AppError("transport", "invalid_api_base_url", "API地址配置无效；请使用不含凭证、查询参数或片段的HTTP(S)地址或站内路径。");
  }

  return baseUrl.replace(/\/+$/, "");
}

export type MockScenarioId =
  | "approved_evidence"
  | "approved_timeline"
  | "approved_digital_human"
  | "needs_review"
  | "blocked"
  | "character_safe_fallback";

const mockCitation: Citation = {
  doc: "中国共产党思想政治教育史",
  section: "第一章 中国共产党成立与思想政治教育的历史开端",
  page: 21,
};

const pendingPageCitation: Citation = {
  doc: "中国共产党思想政治教育史（待复核）",
  section: "建党初期相关章节",
  page: null,
};

const baseSourceCheck: SourceCheck = {
  status: "pass",
  issues: [],
  checked_citation_count: 1,
};

const basePolicyCheck: PolicyCheck = {
  status: "pass",
  risk_types: [],
  issues: [],
  review_required: false,
  max_severity: "none",
  review_items: [],
  suggestion: "",
  feedback_collection: {},
};

const baseAgentTrace: AgentTraceStep[] = [
  {
    agent: "retriever",
    role: "检索",
    status: "success",
    summary: { hit_count: 1 },
  },
  {
    agent: "policy_checker",
    role: "政治红线审查",
    status: "success",
    summary: { review_required: false },
  },
];

function makeCitationUsed(citation: Citation = mockCitation): CitationUsed {
  return {
    id: "chunk_sizheng_v1_001",
    title: "中国共产党成立与思想政治教育的历史开端",
    source: "中国共产党思想政治教育史",
    citation,
    hybrid_score: 0.91,
  };
}

function makeHybridHit(citation: Citation = mockCitation): HybridHit {
  return {
    id: "chunk_sizheng_v1_001",
    source: "中国共产党思想政治教育史",
    title: "中国共产党成立与思想政治教育的历史开端",
    text: "FE-B2 Mock evidence snippet，仅用于验证证据展示结构。",
    citation,
    vector_score: 0.82,
    graph_score: 0.68,
    related_entities: ["中国共产党", "思想政治教育"],
    graph_paths: [],
    hybrid_score: 0.91,
  };
}

function makePolicyCheck(overrides: Partial<PolicyCheck> = {}): PolicyCheck {
  return {
    ...basePolicyCheck,
    ...overrides,
  };
}

function makeRoute(overrides: Partial<DisplayRoute> = {}): DisplayRoute {
  return {
    intent_type: "knowledge_qa",
    target_grade: null,
    presentation_mode: "evidence_cards",
    timeline_ids: [],
    landmark_ids: [],
    narrative_character: null,
    ...overrides,
  };
}

function makeResponse({
  answer,
  finalDecisionStatus,
  finalDecisionReason,
  route,
  citation = mockCitation,
  policyCheck,
}: {
  answer: string;
  finalDecisionStatus: FinalDecisionStatus;
  finalDecisionReason: string;
  route: DisplayRoute;
  citation?: Citation;
  policyCheck?: PolicyCheck;
}): RetrieveResponse {
  return {
    status: "success",
    project: "dachuang-light-web-display",
    query: "FE-B2 Mock scenario query",
    query_entities: [],
    vector_hits: [],
    graph_hits: [],
    hybrid_hits: [makeHybridHit(citation)],
    answer,
    citations_used: [makeCitationUsed(citation)],
    generator_mode: "mock",
    generator_provider: null,
    provider_status: "mock",
    used_fallback: false,
    source_check: baseSourceCheck,
    policy_check: policyCheck ?? basePolicyCheck,
    agent_trace: baseAgentTrace,
    final_decision: {
      status: finalDecisionStatus,
      can_output: finalDecisionStatus === "approved",
      review_required: finalDecisionStatus !== "approved",
      reason: finalDecisionReason,
    },
    display_route: route,
  };
}

export function getMockRetrieveResponse(
  scenarioId: MockScenarioId,
): RetrieveResponse {
  switch (scenarioId) {
    case "approved_evidence":
      return makeResponse({
        answer: "FE-B2 Mock approved evidence answer。",
        finalDecisionStatus: "approved",
        finalDecisionReason: "mock approved",
        route: makeRoute(),
      });
    case "approved_timeline":
      return makeResponse({
        answer: "FE-B2 Mock timeline answer，前端只展示后端返回的时空资产 ID。",
        finalDecisionStatus: "approved",
        finalDecisionReason: "mock approved",
        route: makeRoute({
          intent_type: "spatiotemporal",
          presentation_mode: "timeline_map",
          timeline_ids: ["timeline_sizheng_1921_foundation_001"],
          landmark_ids: ["landmark_1921_jiaxing_nanhu_001"],
        }),
        citation: pendingPageCitation,
      });
    case "approved_digital_human":
      return makeResponse({
        answer: "FE-B2 Mock digital human runtime narration。",
        finalDecisionStatus: "approved",
        finalDecisionReason: "mock approved",
        route: makeRoute({
          intent_type: "character_narrative",
          target_grade: "senior_high",
          presentation_mode: "digital_human",
          narrative_character: "张闻天",
        }),
      });
    case "needs_review":
      return makeResponse({
        answer: "FE-B2 Mock answer hidden while needs_review。",
        finalDecisionStatus: "needs_review",
        finalDecisionReason: "mock review required",
        route: makeRoute(),
        policyCheck: makePolicyCheck({
          status: "needs_review",
          issues: ["mock policy review item"],
          review_required: true,
          max_severity: "medium",
          suggestion: "进入人工复核。",
        }),
      });
    case "blocked":
      return makeResponse({
        answer: "FE-B2 Mock answer hidden while blocked。",
        finalDecisionStatus: "blocked",
        finalDecisionReason: "mock blocked",
        route: makeRoute(),
        policyCheck: makePolicyCheck({
          status: "blocked",
          issues: ["mock blocked policy item"],
          review_required: true,
          max_severity: "high",
          suggestion: "禁止输出。",
        }),
      });
    case "character_safe_fallback":
      return makeResponse({
        answer: "FE-B2 Mock character safe fallback answer。",
        finalDecisionStatus: "approved",
        finalDecisionReason: "mock approved fallback",
        route: makeRoute({
          intent_type: "character_narrative",
          presentation_mode: "evidence_cards",
          narrative_character: null,
        }),
      });
  }
}

export class MockRetrieveDataSource implements RetrieveDataSource {
  constructor(private readonly scenarioId: MockScenarioId = "approved_evidence") {}

  async retrieve(_request: RetrieveRequest): Promise<RetrieveResponse> {
    return getMockRetrieveResponse(this.scenarioId);
  }
}

class ConfigurationErrorDataSource implements RetrieveDataSource {
  constructor(private readonly error: AppError) {}

  async retrieve(_request: RetrieveRequest): Promise<RetrieveResponse> {
    throw this.error;
  }
}

export class ApiRetrieveDataSource implements RetrieveDataSource {
  constructor(
    private readonly baseUrl?: string,
    private readonly timeoutMs = DEFAULT_RETRIEVE_TIMEOUT_MS,
    private readonly fetchImpl: typeof fetch = fetch,
  ) {}

  retrieve(request: RetrieveRequest): Promise<RetrieveResponse> {
    return this.request(request);
  }

  retrieveStream(request: RetrieveRequest, options: StreamOptions): Promise<RetrieveResponse> {
    return this.request(request, options);
  }

  private async request(request: RetrieveRequest, stream?: StreamOptions): Promise<RetrieveResponse> {
    const baseUrl = resolveApiBaseUrl(this.baseUrl);
    const endpoint = stream ? "/retrieve/stream" : "/retrieve";
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (stream?.signal.aborted) abort();
    stream?.signal.addEventListener("abort", abort, { once: true });
    let timedOut = false;
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, this.timeoutMs);

    try {
      let response: Response;
      try {
        response = await this.fetchImpl.call(window, `${baseUrl}${endpoint}`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...(stream && { Accept: "text/event-stream" }) },
          body: JSON.stringify({
            query: request.query,
            target_grade: request.target_grade ?? null,
            textbook_id: request.textbook_id,
            chapter_id: request.chapter_id,
            previous_question: request.previous_question,
          }),
          signal: controller.signal,
        });
      } catch (error: unknown) {
        if (timedOut) {
          throw new AppError("transport", "request_timeout", "请求 /retrieve 超时。");
        }

        throw new AppError("transport", "network_error", "无法连接问答服务。", error);
      }

      if (!response.ok) {
        throw new AppError(
          "transport",
          "http_status",
          `问答请求失败（HTTP ${response.status}）。`,
          { status: response.status },
        );
      }

      let body: string;
      try {
        if (stream) return await readRetrieveStream(response, stream.onProgress);
        body = await response.text();
      } catch (error: unknown) {
        if (timedOut) {
          throw new AppError("transport", "request_timeout", "请求 /retrieve 超时。");
        }

        if (isAppError(error)) throw error;
        throw new AppError("transport", "response_body_error", "无法读取问答响应。", error);
      }

      if (!body.trim()) {
        throw new AppError("transport", "empty_response", "/retrieve 返回空响应。");
      }

      try {
        return JSON.parse(body) as RetrieveResponse;
      } catch (error: unknown) {
        throw new AppError(
          "transport",
          "invalid_json",
          "/retrieve 返回了无法解析的 JSON。",
          error,
        );
      }
    } finally {
      window.clearTimeout(timeoutId);
      stream?.signal.removeEventListener("abort", abort);
    }
  }
}

export function createRuntimeRetrieveDataSource(
  scenarioId: MockScenarioId,
  mode: string | undefined = import.meta.env.VITE_RETRIEVE_MODE,
): RetrieveDataSource {
  if (mode === "mock") {
    return new MockRetrieveDataSource(scenarioId);
  }

  if (mode === "api") {
    return new ApiRetrieveDataSource();
  }

  return new ConfigurationErrorDataSource(
    new AppError(
      "transport",
      "invalid_retrieve_mode",
      "VITE_RETRIEVE_MODE 必须显式设置为 mock 或 api。",
    ),
  );
}
