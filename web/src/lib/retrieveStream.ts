import type { RetrieveResponse } from "../types/backend";
import { AppError } from "./errors";

export type RetrieveStage = "retrieval" | "generation" | "review";

export async function readRetrieveStream(
  response: Response,
  onProgress: (stage: RetrieveStage) => void,
): Promise<RetrieveResponse> {
  const contentType = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (contentType !== "text/event-stream" || !response.body) {
    throw new AppError("transport", "invalid_stream", "问答服务没有返回有效的进度流。");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        throw new AppError("transport", "stream_incomplete", "连接在收到最终结果前结束。");
      }
      buffer += decoder.decode(value, { stream: true });
      let separator = /\r?\n\r?\n/.exec(buffer);
      while (separator) {
        const frame = buffer.slice(0, separator.index);
        buffer = buffer.slice(separator.index + separator[0].length);
        const lines = frame.split(/\r?\n/);
        const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        if (event === "progress" || event === "result" || event === "error") {
          const payload = lines.filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
          let data;
          try {
            data = JSON.parse(payload);
          } catch {
            throw new AppError("transport", "invalid_json", "问答进度流包含无法解析的内容。");
          }
          if (event === "result") return data as RetrieveResponse;
          if (event === "error") {
            throw new AppError("transport", "stream_error",
              typeof data?.message === "string" ? data.message : "问答处理失败，请重试。");
          }
          const stage = data?.stage;
          if (stage === "retrieval" || stage === "generation" || stage === "review") {
            onProgress(stage);
          }
        }
        separator = /\r?\n\r?\n/.exec(buffer);
      }
      if (buffer.length > 4_000_000) {
        throw new AppError("transport", "invalid_stream", "问答进度流超出可接收范围。");
      }
    }
  } finally {
    void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
