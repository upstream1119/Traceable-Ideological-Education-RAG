import { vi } from "vitest";
import { readRetrieveStream } from "./retrieveStream";
import { getMockRetrieveResponse } from "../data/retrieveDataSource";

function streamResponse(body: BodyInit) {
  return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
}

describe("问答进度流", () => {
  it("handles split UTF-8 text and reports progress before the terminal result", async () => {
    const result = { ...getMockRetrieveResponse("approved_evidence"), answer: "长征精神" };
    const progress: string[] = [];
    let writer!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } });
    const finished = readRetrieveStream(streamResponse(body), (stage) => progress.push(stage));
    const encoder = new TextEncoder();
    writer.enqueue(encoder.encode("event: progress\r\ndata: {\"stage\":\"retrieval\"}\r"));
    writer.enqueue(encoder.encode("\n\r\n: keep-alive\n\n"));
    await vi.waitFor(() => expect(progress).toEqual(["retrieval"]));

    const text = `event: result\ndata: ${JSON.stringify(result)}\n\n`;
    const frame = encoder.encode(text);
    const answerStart = encoder.encode(text.slice(0, text.indexOf(result.answer))).length;
    writer.enqueue(frame.slice(0, answerStart + 1));
    writer.enqueue(frame.slice(answerStart + 1));
    writer.close();
    await expect(finished).resolves.toEqual(result);
  });

  it("rejects a connection that closes without the final result", async () => {
    await expect(readRetrieveStream(streamResponse('event: progress\ndata: {"stage":"review"}\n\n'), vi.fn()))
      .rejects.toMatchObject({ code: "stream_incomplete" });
  });

  it("reports a server error event as a failed request", async () => {
    await expect(readRetrieveStream(streamResponse('event: error\ndata: {"message":"教材库不可用"}\n\n'), vi.fn()))
      .rejects.toMatchObject({ code: "stream_error", message: "教材库不可用" });
  });
});
