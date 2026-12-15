import "./study.css";
import { AnswerActions } from "./components/AnswerActions";
import { type FormEvent, useEffect, useState } from "react";
import { ContractErrorState } from "./components/ContractErrorState";
import { RequestErrorState } from "./components/RequestErrorState";
import { DecisionGate } from "./components/DecisionGate";
import { LEARNING_QUESTION } from "./components/LearningFlowView";
import { stopActiveNarration } from "./lib/narration";
import type { RetrieveStage } from "./lib/retrieveStream";
import {
  MockRetrieveDataSource,
  fetchTextbooks,
  type MockScenarioId,
  type RetrieveDataSource,
  type TextbookOption,
} from "./data/retrieveDataSource";
import { AppError, isAppError } from "./lib/errors";
import { validateRetrieveResponse } from "./lib/responseBoundary";
import type { RetrieveRequest, RetrieveResponse } from "./types/backend";
import { TARGET_GRADES, type TargetGrade } from "./types/contract";

const mockScenarios: { id: MockScenarioId; label: string }[] = [
  { id: "approved_evidence", label: "引用证据" },
  { id: "approved_timeline", label: "时空地图" },
  { id: "approved_digital_human", label: "数字讲解" },
  { id: "needs_review", label: "待复核" },
  { id: "blocked", label: "暂不可回答" },
  { id: "character_safe_fallback", label: "Character Safe Fallback" },
];

type RuntimeState =
  | { kind: "idle" }
  | { kind: "loading"; stage?: RetrieveStage }
  | { kind: "success"; response: RetrieveResponse }
  | { kind: "contract_error"; error: AppError }
  | { kind: "transport_error"; error: AppError };

type SubmittedQuery = {
  request: RetrieveRequest;
  scenarioId: MockScenarioId;
};

interface AppProps {
  dataSourceFactory?: (scenarioId: MockScenarioId) => RetrieveDataSource;
}

const defaultDataSourceFactory = (scenarioId: MockScenarioId) =>
  new MockRetrieveDataSource(scenarioId);

const stageLabels: Record<RetrieveStage, string> = {
  retrieval: "正在检索证据",
  generation: "正在生成回答",
  review: "正在复核回答与引用",
};

export default function App({
  dataSourceFactory = defaultDataSourceFactory,
}: AppProps) {
  const [scenarioId, setScenarioId] =
    useState<MockScenarioId>("approved_evidence");
  const [queryDraft, setQueryDraft] = useState("");
  const [targetGrade, setTargetGrade] = useState<TargetGrade | null>(null);
  const [submittedQuery, setSubmittedQuery] =
    useState<SubmittedQuery | null>(null);
  const [runtimeState, setRuntimeState] = useState<RuntimeState>({ kind: "idle" });
  const [contextQuestion, setContextQuestion] = useState("");
  const [replay,setReplay] = useState<SubmittedQuery | null>(null);
  const [history, setHistory] = useState<Array<{submission: SubmittedQuery; result: RetrieveResponse; topic: string}>>([]);
  const apiMode = import.meta.env.VITE_RETRIEVE_MODE === "api";
  const textbookFilters = apiMode && import.meta.env.VITE_TEXTBOOK_FILTERS === "1";
  const [textbooks, setTextbooks] = useState<TextbookOption[] | null>(null);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [catalogAttempt, setCatalogAttempt] = useState(0);
  const [textbookId, setTextbookId] = useState("");
  const [chapterId, setChapterId] = useState("");
  const selectedTextbook = textbooks?.find((book) => book.textbook_id === textbookId);

  useEffect(() => {
    if (!textbookFilters) return;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      setCatalogFailed(true);
      controller.abort();
    }, 15_000);
    fetchTextbooks(controller.signal)
      .then((catalog) => { if (!controller.signal.aborted) setTextbooks(catalog); })
      .catch(() => { if (!controller.signal.aborted) setCatalogFailed(true); })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [textbookFilters, catalogAttempt]);

  function clearScopedResult() {
    stopActiveNarration();
    setSubmittedQuery(null);
    setRuntimeState({ kind: "idle" });
    setContextQuestion("");
    setHistory([]);
    setReplay(null);
  }

  useEffect(() => {
    if (!submittedQuery) {
      return;
    }

    let active = true;
    const controller = new AbortController();
    const dataSource = dataSourceFactory(submittedQuery.scenarioId);

    setRuntimeState({ kind: "loading" });
    const request = dataSource.retrieveStream
      ? dataSource.retrieveStream(submittedQuery.request, {
          signal: controller.signal,
          onProgress: (stage) => { if (active) setRuntimeState({ kind: "loading", stage }); },
        })
      : dataSource.retrieve(submittedQuery.request);
    request
      .then((response) => {
        if (!active) {
          return;
        }

        const boundaryResult = validateRetrieveResponse(response);
        if (boundaryResult.ok) {
          const result = boundaryResult.data;
          if (apiMode && !result.clarification) {
            const topic = result.effective_query ? submittedQuery.request.previous_question ?? "" : submittedQuery.request.query.slice(0, 4096);
            setContextQuestion(topic);
            setHistory(old => [{submission: submittedQuery, result, topic}, ...old].slice(0, 5));
          }
          if (apiMode) setQueryDraft(draft => draft.trim() === submittedQuery.request.query ? "" : draft);
          setRuntimeState({ kind: "success", response: result });
          return;
        }

        setRuntimeState({ kind: "contract_error", error: boundaryResult.error });
      })
      .catch((error: unknown) => {
        if (!active) {
          return;
        }

        setRuntimeState({
          kind: "transport_error",
          error: isAppError(error)
            ? error
            : new AppError("transport", "unknown_transport_error", String(error)),
        });
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [apiMode, dataSourceFactory, submittedQuery]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const query = queryDraft.trim();
    if (!query || (textbookFilters && textbooks === null)) {
      return;
    }

    stopActiveNarration();
    setSubmittedQuery({
      request: {
        query,
        target_grade: targetGrade,
        ...(selectedTextbook && { textbook_id: selectedTextbook.textbook_id }),
        ...(chapterId && { chapter_id: chapterId }),
        ...(apiMode && contextQuestion && { previous_question: contextQuestion }),
      },
      scenarioId,
    });
  }
  function retrySubmittedQuery() {
    const snapshot = submittedQuery ?? replay;
    if (!snapshot) return;
    stopActiveNarration();
    setSubmittedQuery({ ...snapshot, request: { ...snapshot.request } });
  }

  const idle = runtimeState.kind === "idle";
  const busy = runtimeState.kind === "loading";
  return (
    <main className={`app-shell study ${idle ? "welcome" : "reading"}`}>
      <header className="app-header">
        <h1><span aria-hidden="true">证</span>智证思政</h1>
        <div className="session-tools">
          {history.length > 0 && <details><summary>最近提问 · {history.length}</summary>
            <div>{history.map(({submission,result,topic}, index) => <button key={index} type="button" onClick={event => {
              stopActiveNarration();
              setSubmittedQuery(null);
              setReplay(submission);
              setContextQuestion(topic);
              setQueryDraft("");
              setTargetGrade(submission.request.target_grade ?? null);
              setRuntimeState({kind:"success",response:result});
              event.currentTarget.closest("details")?.removeAttribute("open");
            }}>{submission.request.query}</button>)}</div>
          </details>}
          <button type="button" onClick={() => {clearScopedResult();setQueryDraft("");}}>新建会话</button>
        </div>
      </header>
      {idle && <div className="intro">
        <div className="landscape" aria-hidden="true"><i/><b/><em/></div>
        <h2>今天，想从哪段历史读起？</h2>
        <p>基于知识图谱与证据审查，按教材提问，随时回看原文</p>
      </div>}
      <form className="composer" aria-label="教材问答" onSubmit={handleSubmit}>
        <textarea id="query-draft" aria-label="查询问题" rows={idle ? 3 : 2}
          placeholder={contextQuestion ? "继续追问，或输入新问题…" : "输入你的问题，例如：遵义会议在什么时候召开？"}
          value={queryDraft} onChange={event => {stopActiveNarration();setQueryDraft(event.target.value);}}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (!busy) event.currentTarget.form?.requestSubmit();
            }
          }} />
        <div className="filters">
        {!apiMode && <label htmlFor="mock-scenario">
          演示场景
          <select
            id="mock-scenario"
            aria-label="演示场景"
            value={scenarioId}
            onChange={(event) => { stopActiveNarration(); setScenarioId(event.target.value as MockScenarioId); }}
          >
            {mockScenarios.map((scenario) => (
              <option key={scenario.id} value={scenario.id}>
                {scenario.label}
              </option>
            ))}
          </select>
        </label>}
        <label htmlFor="target-grade">
          目标学段
          <select
            id="target-grade"
            aria-label="目标学段"
            value={targetGrade ?? ""}
            onChange={(event) => {
              stopActiveNarration();
              setTargetGrade(
                event.target.value ? (event.target.value as TargetGrade) : null,
              );
            }}
          >
            <option value="">不限定</option>
            {TARGET_GRADES.map((grade) => (
              <option key={grade} value={grade}>
                {{ primary: "小学", junior_high: "初中", senior_high: "高中", university: "大学" }[grade]}
              </option>
            ))}
          </select>
        </label>
        {textbookFilters && <>
          <label htmlFor="textbook">教材
            <select id="textbook" value={textbookId} disabled={!textbooks}
              onChange={(event) => {
                clearScopedResult();
                setTextbookId(event.target.value);
                setChapterId("");
              }}>
              <option value="">全部教材</option>
              {textbooks?.map((book) => <option key={book.textbook_id} value={book.textbook_id}>{book.title}</option>)}
            </select>
          </label>
          <label htmlFor="chapter">章节
            <select id="chapter" value={chapterId} disabled={!selectedTextbook?.chapters.length}
              onChange={(event) => { clearScopedResult(); setChapterId(event.target.value); }}>
              <option value="">全部章节</option>
              {selectedTextbook?.chapters.map((chapter) =>
                <option key={chapter.chapter_id} value={chapter.chapter_id}>{chapter.title}</option>)}
            </select>
          </label>
          {!textbooks && <div role="status">
            {catalogFailed ? <>
              <p>暂时无法读取教材目录。</p>
              <button type="button" onClick={() => {
                setCatalogFailed(false);
                setCatalogAttempt((attempt) => attempt + 1);
              }}>重试读取目录</button>
            </> : <p>正在读取教材目录……</p>}
          </div>}
        </>}
        {busy ? <button type="button" className="send" onClick={() => {
          stopActiveNarration();setSubmittedQuery(null);setRuntimeState({kind:"idle"});
        }}>取消请求</button> : <button type="submit" className="send" disabled={!queryDraft.trim() || (textbookFilters && !textbooks)}>
          提交查询<span aria-hidden="true"> ↑</span>
        </button>}
        </div>
      </form>
      {contextQuestion && <p className="topic-line">当前会话主题问题：{contextQuestion}</p>}
      {idle && <section className="suggestions" aria-label="示例问题">
        {["遵义会议在什么时候召开？","长征形成了什么精神？",LEARNING_QUESTION].map((q,i) =>
          <button key={q} type="button" onClick={() => {setQueryDraft(q);document.getElementById("query-draft")?.focus();}}>
            <span aria-hidden="true">{["历史事件","概念理解","专题练习"][i]} ↗</span>{q}
          </button>)}
      </section>}
      {busy && <div role="status" className="progress-line">
        {Object.entries(stageLabels).map(([key,label]) => <span key={key} aria-current={runtimeState.stage === key ? "step" : undefined}>{label}</span>)}
      </div>}
      {runtimeState.kind === "success" ? (
        runtimeState.response.clarification ? (
          <p role="status">{runtimeState.response.clarification}</p>
        ) : <>
          {runtimeState.response.effective_query && <p>本次按「{runtimeState.response.effective_query}」检索。</p>}
          <div className="result-bar">
            <strong>{runtimeState.response.query}</strong>
            {(submittedQuery || replay) && <button type="button" onClick={retrySubmittedQuery}>重新查询</button>}
            {runtimeState.response.final_decision.status === "approved" &&
              <AnswerActions key={runtimeState.response.query + runtimeState.response.answer} result={runtimeState.response}/>}
          </div>
          <DecisionGate response={runtimeState.response} />
        </>
      ) : null}
      {runtimeState.kind === "contract_error" ? (
        <><ContractErrorState error={runtimeState.error} /><button type="button" onClick={retrySubmittedQuery}>重试上次查询</button></>
      ) : null}
      {runtimeState.kind === "transport_error" ? (
        <RequestErrorState error={runtimeState.error} onRetry={retrySubmittedQuery} />
      ) : null}
    </main>
  );
}
