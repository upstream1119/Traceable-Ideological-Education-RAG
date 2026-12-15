import { useState } from "react";
import type { RetrieveResponse } from "../types/backend";

export function AnswerActions({result}: {result: RetrieveResponse}) {
  const [message,setMessage] = useState("");
  const [reasons,setReasons] = useState(false);
  function save(reason:string) {
    try {
      const key = "zhizheng.feedback";
      const old = JSON.parse(sessionStorage.getItem(key) ?? "[]");
      const record = {at: Date.now(),reason, citations: result.citations_used.map(c => c.id),
        provider:result.generator_provider, question:result.query};
      sessionStorage.setItem(key, JSON.stringify([record,...old].slice(0,50)));
      setReasons(false);
      setMessage("已在当前标签页记录反馈");
    } catch { setMessage("浏览器未能保存反馈"); }
  }
  return <>
    <button type="button" onClick={async () => {
      try { await navigator.clipboard.writeText(result.answer); setMessage("回答已复制"); }
      catch { setMessage("请选中正文手动复制"); }
    }}>复制回答</button>
    <button type="button" onClick={() => save("有帮助")}>有帮助</button>
    <button type="button" aria-expanded={reasons} onClick={() => setReasons(!reasons)}>需改进</button>
    {reasons && ["事实有误","答非所问","引用不符","表述不清"].map(reason =>
      <button key={reason} type="button" onClick={() => save(reason)}>{reason}</button>)}
    <small role="status">{message}</small>
  </>;
}
