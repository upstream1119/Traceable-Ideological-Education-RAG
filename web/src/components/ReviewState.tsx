import { SharedEvidencePanel } from "./SharedEvidencePanel";
import type { RetrieveResponse } from "../types/backend";

interface ReviewStateProps {
  response: RetrieveResponse;
}

export function ReviewState({ response }: ReviewStateProps) {
  return (
    <section className="business-state business-state-review" aria-label="复核状态">
      <h2>当前结果需要复核</h2>
      <p>{response.provider_status === "timeout" ? "本地模型未能及时完成回答，请稍后重新查询。" :
        response.provider_status === "context_budget_exceeded" ? "材料过长，请缩小章节范围或拆分问题。" :
        response.final_decision.reason}</p>
      <p className="guardrail-note">正式回答与播报已暂停。</p>
      <SharedEvidencePanel response={response} />
    </section>
  );
}
