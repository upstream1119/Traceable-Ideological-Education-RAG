import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import App from "./App";
import {
  createRuntimeRetrieveDataSource,
  getMockRetrieveResponse,
  MockRetrieveDataSource,
} from "./data/retrieveDataSource";
import type { RetrieveDataSource } from "./data/retrieveDataSource";
import type { RetrieveResponse } from "./types/backend";
import { AppError } from "./lib/errors";

function submitQuery(query = "测试问题"): void {
  fireEvent.change(screen.getByLabelText("查询问题"), {
    target: { value: query },
  });
  fireEvent.click(screen.getByRole("button", { name: "提交查询" }));
}

describe("App Shell", () => {
  it.each(["PostgreSQL 教材库无法读取", "本地 BGE 编码器不可用"])(
    "shows an SSE dependency error on the page: %s",
    async (message) => {
      vi.stubEnv("VITE_RETRIEVE_MODE", "api");
      vi.stubEnv("VITE_TEXTBOOK_FILTERS", "0");
      vi.stubEnv("VITE_API_BASE_URL", "/api");
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
        `event: error\ndata: ${JSON.stringify({ message })}\n\n`,
        { headers: { "Content-Type": "text/event-stream" } },
      )));
      try {
        render(<App dataSourceFactory={createRuntimeRetrieveDataSource} />);
        submitQuery("遵义会议有什么意义？");
        await screen.findByLabelText("请求错误");
        fireEvent.click(screen.getByText("查看错误详情"));
        expect(screen.getByText(message)).toBeVisible();
        expect(screen.getByRole("button", { name: "重试上次查询" })).toBeEnabled();
        expect(screen.queryByLabelText("正式回答")).not.toBeInTheDocument();
      } finally {
        vi.unstubAllEnvs();
        vi.unstubAllGlobals();
      }
    },
  );

  it("sends the selected scope only on submission and clears a stale chapter when changing books", async () => {
    vi.stubEnv("VITE_RETRIEVE_MODE", "api");
    vi.stubEnv("VITE_TEXTBOOK_FILTERS", "1");
    vi.stubEnv("VITE_API_BASE_URL", "/api");
    const book = "a".repeat(64);
    const nextBook = "b".repeat(64);
    const chapter = "c".repeat(64);
    const catalog = { textbooks: [
      { textbook_id: book, title: "第一本教材", chapters: [{ chapter_id: chapter, title: "第二章 长征" }] },
      { textbook_id: nextBook, title: "另一本教材", chapters: [] },
    ] };
    const fetchStub = vi.fn().mockImplementation((path: string) => Promise.resolve(
      path.endsWith("/textbooks") ? new Response(JSON.stringify(catalog)) : new Response(
        `event: result\ndata: ${JSON.stringify(getMockRetrieveResponse("approved_evidence"))}\n\n`,
        { headers: { "Content-Type": "text/event-stream" } },
      ),
    ));
    const queryPosts = () => fetchStub.mock.calls.filter(([path]) => path === "/api/retrieve/stream");
    vi.stubGlobal("fetch", fetchStub);
    try {
      render(<App dataSourceFactory={createRuntimeRetrieveDataSource} />);
      await screen.findByRole("option", { name: "第一本教材" });
      fireEvent.change(screen.getByLabelText("教材"), { target: { value: book } });
      fireEvent.change(screen.getByLabelText("章节"), { target: { value: chapter } });
      expect(queryPosts()).toHaveLength(0);
      submitQuery("长征形成了什么精神？");
      await screen.findByLabelText("EvidenceCardsView");
      expect(queryPosts()).toHaveLength(1);
      expect(JSON.parse(queryPosts()[0][1].body)).toMatchObject({
        query: "长征形成了什么精神？", textbook_id: book, chapter_id: chapter,
      });

      fireEvent.change(screen.getByLabelText("教材"), { target: { value: nextBook } });
      expect(screen.getByLabelText("章节")).toHaveValue("");
      expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
      expect(queryPosts()).toHaveLength(1);
      submitQuery("长征形成了什么精神？");
      await screen.findByLabelText("EvidenceCardsView");
      expect(queryPosts()).toHaveLength(2);
      expect(JSON.parse(queryPosts()[1][1].body)).toEqual({
        query: "长征形成了什么精神？", target_grade: null, textbook_id: nextBook,
      });
    } finally {
      vi.unstubAllEnvs();
      vi.unstubAllGlobals();
    }
  });

  it("retains the explicit topic through follow-ups and drops it for a new conversation", async () => {
    vi.stubEnv("VITE_RETRIEVE_MODE", "api");
    const topic = "遵义会议有什么意义？";
    const followup = "那它有什么影响？";
    const effective = "遵义会议有什么影响？";
    const retrieve = vi.fn().mockResolvedValue(getMockRetrieveResponse("approved_evidence"))
      .mockResolvedValueOnce(getMockRetrieveResponse("approved_evidence"))
      .mockResolvedValueOnce({ ...getMockRetrieveResponse("approved_evidence"), effective_query: effective });
    try {
      render(<App dataSourceFactory={() => ({ retrieve })} />);
      submitQuery(topic);
      await screen.findByText(`当前会话主题问题：${topic}`);
      submitQuery(followup);
      await screen.findByText(`本次按「${effective}」检索。`);
      expect(retrieve).toHaveBeenLastCalledWith({ query: followup, target_grade: null, previous_question: topic });
      expect(screen.getByText(`当前会话主题问题：${topic}`)).toBeInTheDocument();
      submitQuery("延安整风有什么特点？");
      await screen.findByText("当前会话主题问题：延安整风有什么特点？");
      fireEvent.click(screen.getByRole("button", { name: "新建会话" }));
      submitQuery(followup);
      await waitFor(() => expect(retrieve).toHaveBeenLastCalledWith({ query: followup, target_grade: null }));
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("retries the submitted snapshot only on click, keeping a new draft unsubmitted", async () => {
    const retrieve = vi.fn().mockRejectedValueOnce(new AppError("transport", "network_error", "后端暂不可用"))
      .mockResolvedValueOnce(getMockRetrieveResponse("approved_evidence"));
    const dataSource: RetrieveDataSource = { retrieve };
    render(<App dataSourceFactory={() => dataSource} />);
    submitQuery("原来的问题");
    await screen.findByLabelText("请求错误");
    expect(screen.queryByLabelText("正式回答")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("小红军数字讲解员")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("查询问题"), { target: { value: "新的草稿" } });
    fireEvent.change(screen.getByLabelText("目标学段"), { target: { value: "university" } });
    expect(retrieve).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "重试上次查询" }));
    await screen.findByLabelText("EvidenceCardsView");
    expect(retrieve).toHaveBeenLastCalledWith({ query: "原来的问题", target_grade: null });
    expect(retrieve).toHaveBeenCalledTimes(2);
  });
  it("does not retrieve before explicit submission", () => {
    const retrieve = vi.fn().mockResolvedValue(
      getMockRetrieveResponse("approved_evidence"),
    );
    const dataSource: RetrieveDataSource = { retrieve };

    render(<App dataSourceFactory={() => dataSource} />);

    expect(screen.getByLabelText("查询问题")).toBeInTheDocument();
    expect(retrieve).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("查询问题"), {
      target: { value: "草稿问题" },
    });
    fireEvent.change(screen.getByLabelText("目标学段"), {
      target: { value: "senior_high" },
    });
    fireEvent.change(screen.getByLabelText("演示场景"), {
      target: { value: "approved_digital_human" },
    });

    expect(retrieve).not.toHaveBeenCalled();
  });

  it("submits the trimmed query and selected target_grade through DataSource", async () => {
    const retrieve = vi.fn().mockResolvedValue(
      getMockRetrieveResponse("approved_evidence"),
    );
    const dataSource: RetrieveDataSource = { retrieve };

    render(<App dataSourceFactory={() => dataSource} />);

    fireEvent.change(screen.getByLabelText("查询问题"), {
      target: { value: "  请面向高中生介绍党的一大  " },
    });
    fireEvent.change(screen.getByLabelText("目标学段"), {
      target: { value: "senior_high" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交查询" }));

    await waitFor(() =>
      expect(retrieve).toHaveBeenCalledWith({
        query: "请面向高中生介绍党的一大",
        target_grade: "senior_high",
      }),
    );
  });

  it("submits null when target_grade is not selected", async () => {
    const retrieve = vi.fn().mockResolvedValue(
      getMockRetrieveResponse("approved_evidence"),
    );
    const dataSource: RetrieveDataSource = { retrieve };

    render(<App dataSourceFactory={() => dataSource} />);
    submitQuery();

    await waitFor(() =>
      expect(retrieve).toHaveBeenCalledWith({
        query: "测试问题",
        target_grade: null,
      }),
    );
  });

  it("renders the default Mock path after submission", async () => {
    render(<App />);

    expect(
      screen.getByRole("heading", {
        name: "智证思政",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/基于知识图谱与证据审查/)).toBeInTheDocument();
    submitQuery();
    expect(await screen.findByLabelText("EvidenceCardsView")).toBeInTheDocument();
  });

  it("uses the selected Mock scenario after submitting the same request", async () => {
    render(<App />);

    fireEvent.change(screen.getByLabelText("演示场景"), {
      target: { value: "approved_digital_human" },
    });
    submitQuery("请用人物叙事介绍张闻天");

    expect(await screen.findByLabelText("DigitalHumanView")).toBeInTheDocument();
    expect(screen.getByText("张闻天")).toBeInTheDocument();
  });

  it("fails closed when Response Boundary rejects a response", async () => {
    const invalidResponse = getMockRetrieveResponse(
      "approved_evidence",
    ) as unknown as Record<string, unknown>;
    delete invalidResponse.display_route;

    const invalidDataSource: RetrieveDataSource = {
      async retrieve() {
        return invalidResponse as unknown as RetrieveResponse;
      },
    };

    render(<App dataSourceFactory={() => invalidDataSource} />);
    submitQuery();

    expect(await screen.findByLabelText("数据契约异常")).toBeInTheDocument();
    expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
    expect(screen.queryByText("FE-B2 Mock approved evidence answer。")).not.toBeInTheDocument();
  });

  it.each([
    {
      name: "malformed answer",
      mutate(response: Record<string, unknown>) {
        response.answer = { text: "非法回答" };
      },
    },
    {
      name: "malformed timeline asset ID",
      mutate(response: Record<string, unknown>) {
        (response.display_route as Record<string, unknown>).timeline_ids = ["timeline_001", {}];
      },
    },
    {
      name: "malformed landmark asset ID",
      mutate(response: Record<string, unknown>) {
        (response.display_route as Record<string, unknown>).landmark_ids = ["landmark_001", {}];
      },
    },
  ])("fails closed before rendering $name", async ({ mutate }) => {
    const invalidResponse = getMockRetrieveResponse(
      "approved_evidence",
    ) as unknown as Record<string, unknown>;
    mutate(invalidResponse);

    const invalidDataSource: RetrieveDataSource = {
      async retrieve() {
        return invalidResponse as unknown as RetrieveResponse;
      },
    };

    render(<App dataSourceFactory={() => invalidDataSource} />);
    submitQuery();

    expect(await screen.findByLabelText("数据契约异常")).toBeInTheDocument();
    expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
    expect(screen.queryByText("FE-B2 Mock approved evidence answer。")).not.toBeInTheDocument();
  });

  it("shows a transport error for an invalid explicit runtime mode", async () => {
    render(
      <App
        dataSourceFactory={(scenarioId) =>
          createRuntimeRetrieveDataSource(scenarioId, "invalid")
        }
      />,
    );
    submitQuery();

    expect(await screen.findByLabelText("请求错误")).toBeInTheDocument();
    expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
  });

  it("shows a transport error when api mode lacks its base URL", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    try {
      render(
        <App
          dataSourceFactory={(scenarioId) =>
            createRuntimeRetrieveDataSource(scenarioId, "api")
          }
        />,
      );
      submitQuery();

      expect(await screen.findByLabelText("请求错误")).toBeInTheDocument();
      expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it.each([
    {
      id: "citation-title-invalid",
      title: {},
      citation: { doc: "doc", section: "section", page: null },
    },
    {
      id: "citation-source-invalid",
      source: {},
      citation: { doc: "doc", section: "section", page: null },
    },
  ])("fails closed before rendering malformed citation metadata", async (citation) => {
    const invalidResponse = getMockRetrieveResponse(
      "approved_evidence",
    ) as unknown as Record<string, unknown>;
    invalidResponse.citations_used = [citation];

    const invalidDataSource: RetrieveDataSource = {
      async retrieve() {
        return invalidResponse as unknown as RetrieveResponse;
      },
    };

    render(<App dataSourceFactory={() => invalidDataSource} />);
    submitQuery();

    expect(await screen.findByLabelText("数据契约异常")).toBeInTheDocument();
    expect(screen.queryByLabelText("EvidenceCardsView")).not.toBeInTheDocument();
    expect(screen.queryByText("FE-B2 Mock approved evidence answer。")).not.toBeInTheDocument();
  });

  it.each([
    ["needs_review", "复核状态"],
    ["blocked", "阻断状态"],
  ] as const)(
    "%s remains outside formal answer and narration after submission",
    async (scenarioId, stateLabel) => {
      render(<App dataSourceFactory={() => new MockRetrieveDataSource(scenarioId)} />);
      submitQuery();

      expect(await screen.findByLabelText(stateLabel)).toBeInTheDocument();
      expect(screen.queryByLabelText("正式回答")).not.toBeInTheDocument();
      expect(screen.queryByLabelText("DigitalHumanView")).not.toBeInTheDocument();
    },
  );
});


it("cancels the current stream and ignores late responses", async () => {
  const retrieveStream = vi.fn(() => new Promise<RetrieveResponse>(() => {}));
  render(<App dataSourceFactory={() => ({retrieve:vi.fn(),retrieveStream})}/>);
  submitQuery();
  fireEvent.click(await screen.findByRole("button",{name:"取消请求"}));
  expect(vi.mocked(retrieveStream).mock.calls).toHaveLength(1);
  expect(screen.queryByLabelText("正式回答")).not.toBeInTheDocument();
  expect(screen.getByLabelText("查询问题")).toHaveValue("测试问题");
});

it("stores feedback for the tab and restores a previous result without another request", async () => {
  vi.stubEnv("VITE_RETRIEVE_MODE", "api");
  const retrieve = vi.fn().mockResolvedValue(getMockRetrieveResponse("approved_evidence"));
  try {
    render(<App dataSourceFactory={() => ({retrieve})}/>);
    submitQuery("第一题");
    fireEvent.click(await screen.findByText("需改进"));
    fireEvent.click(screen.getByText("引用不符"));
    expect(sessionStorage.getItem("zhizheng.feedback")).toContain("引用不符");
    submitQuery("第二题");
    fireEvent.click(await screen.findByText("最近提问 · 2"));
    fireEvent.click(screen.getByRole("button",{name:"第一题"}));
    expect(screen.getByText("当前会话主题问题：第一题")).toBeVisible();
    expect(retrieve).toHaveBeenCalledTimes(2);
  } finally {sessionStorage.removeItem("zhizheng.feedback");vi.unstubAllEnvs();}
});
