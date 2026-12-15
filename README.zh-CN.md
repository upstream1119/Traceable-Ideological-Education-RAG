# Traceable Ideological Education RAG

当前本机双教材入口见[本地启动与异常恢复](docs/local_runtime.md)。使用 `python scripts/run_local.py --profile local` 启动，检索与回答审核分别由 `src/retriever/hybrid_retriever.py` 和 `src/answer_workflow.py` 负责。

**智证思政 2.0** · [版本范围与验收记录](docs/v2_freeze.md) · [运行指南](README_run.md#20-本机交付验收)

> 2026-11-02整合已通过[PR #51](https://github.com/upstream1119/Traceable-Ideological-Education-RAG/pull/51)合入主线：308条语料、图谱逐边原文、时空ID联动及小红军二维讲解员已接入；40题local/template工程回归通过。真实LLM/学段表达、原PDF与坐标核验仍未完成，不代表V1.0已正式发布。运行与演示入口见[验收说明](docs/v1_acceptance.md)，审查范围见[整合审查](docs/v1_integration_review.md)。下文保留早期基线的历史说明。

[English README](./README.md)

本地一体启动：使用现有环境运行 `python -B scripts/run_local.py`，默认使用模板。加 `--ollama` 使用本机千问，在线千问需显式选择 `--online`。配置、健康检查和恢复操作见[本地运行说明](docs/local_runtime.md)。

面向思政教育的可溯源 KG-RAG 系统，关注 Citation 溯源、多智能体审查、政治安全审查和跨模态学习交互。

本仓库是国家级大学生创新创业训练计划项目的一部分。当前重点是建设可溯源检索后端、稳定 API 契约和面向思政教育材料的证据化回答流程。

> 当前状态：backend-first prototype，并已完成真实 FAISS 冒烟验证。当前实现重点包括检索 API、schema 稳定性、citation 结构、生成骨架、来源检查、规则检查和 demo 验证。FAISS 链路现在可以通过 `DACHUANG_VECTOR_BACKEND=faiss` 临时启用到 `/retrieve`，默认路径仍保持稳定轻量召回。完整跨模态交互、数字人展示和 XR 沙盘流程属于后续阶段。

## 核心能力

当前已实现能力：

- 提供 FastAPI 后端。
- 暴露 `/health` 和 `/retrieve` API。
- 返回稳定的检索响应结构。
- 读取处理后的思政教育文本 chunks。
- 已用 Qwen `text-embedding-v4` + FAISS 对 245 条思政史 chunks 完成冒烟验证。
- 已提供可选 FAISS 向量后端，用于 `retrieve_vector` 验证。
- 使用 schema-driven API contract。
- 包含 graph storage、evidence generation、source checking 和 policy checking 模块。
- 返回确定性 V1 `display_route`，用于证据卡片、时空地图或数字人入口。
- 维护 demo questions 和基础验收测试。
- 将项目交付物与核心代码分离管理。

规划能力：

- 更强的关键词、向量和结构化字段混合检索。
- 在 chunk ID 与 GraphSim triples 完全对齐后，将可选 FAISS 后端升级为默认向量检索路径。
- 围绕人物、事件、地点、时间线和思政概念的知识图谱推理。
- 面向生成、Citation 审查和政治安全审查的多智能体工作流。
- 时间线、地图、事件卡片、数字人或 XR 学习交互。

## 为什么需要这个项目

思政教育材料通常具有时间跨度长、人物事件关系复杂、表达口径要求高等特点。普通开放域聊天机器人可能在没有明确证据的情况下生成看似合理但来源不明的回答，不适合作为教学辅助系统。

本项目遵循 retrieval-first 和 audit-first 工作流：

```text
retrieve evidence -> generate answer -> check citations -> review safety boundary -> display to learners
```

## 系统架构

目标架构：

```text
User Query
    |
    v
Intent Router
    |
    v
Hybrid Retriever
    |
    v
Knowledge Graph Reasoner
    |
    v
Generation Agent
    |
    v
Citation Auditor
    |
    v
Political Safety Auditor
    |
    v
Cross-modal Interaction Layer
```

当前仓库优先实现后端基础。部分下游模块目前是骨架或计划中的集成点，不代表已经完成生产级系统。

## 技术栈

- 后端：FastAPI, Python
- 检索：hybrid retriever scaffold, FAISS-ready dependency
- 图谱模块：NetworkX-ready graph store
- Schema 与配置：YAML, JSON
- 验证与测试：pytest, JSONL validation utilities

## 当前仓库范围

```text
src/                   核心后端代码
configs/               Schema 与接口契约配置
data/                  系统运行 demo 数据
tests/                 验收和模块测试
docs/                  知识库准入说明
team_deliverables/     报告、汇报材料、草稿和团队说明
outputs/               本地输出
README_run.md          本地运行说明
README_architecture.md 检索架构说明
```

正式代码不放 `team_deliverables/`。系统运行数据应放在 `data/`。汇报素材、草稿和团队交付物可以放在 `team_deliverables/`。

## 当前检索实验状态

最新 FAISS 冒烟测试使用：

- `data/processed/text_chunks_sizheng_v1.jsonl`
- `data/processed/text_chunks_sizheng_v2.jsonl`
- `text-embedding-v4`
- 1024 维向量
- L2 归一化后的 `IndexFlatIP`

2026-06-23 基于 245 条 chunks 和 10 道 demo 问题的结果为：

| 指标 | 数值 |
|---|---:|
| Recall@1 | 1.0000 |
| Recall@3 | 1.0000 |
| Recall@5 | 1.0000 |
| MRR | 1.0000 |

注意：这是工程冒烟验收结果，不是正式论文实验结论。该指标包含冒烟脚本中的轻量 section-aware 章节重排，用于处理相近章节的 Top-1 排序问题。当前 FAISS 链路可通过 `DACHUANG_VECTOR_BACKEND=faiss` 和 `DACHUANG_FAISS_INDEX_DIR` 启用，`/retrieve` 仍保持稳定返回契约。

## 快速启动

安装依赖：

```powershell
pip install -r requirements.txt
```

启动 API：

```powershell
uvicorn src.api.main:app --reload
```

打开 API 文档：

```text
http://127.0.0.1:8000/docs
```

健康检查：

```text
GET /health
```

检索接口：

```text
POST /retrieve
```

请求示例：

```json
{
  "query": "请面向高中生介绍延安时期思想政治教育有什么特点？",
  "target_grade": "senior_high"
}
```

`target_grade` 为可选字段，支持 `primary`、`junior_high`、`senior_high` 和 `university`。

运行测试：

```powershell
python -m pytest tests -q
```

## API 契约

当前 `/retrieve` 返回：

- `status`
- `project`
- `query`
- `query_entities`
- `vector_hits`
- `graph_hits`
- `hybrid_hits`
- `answer`
- `citations_used`
- `generator_mode`
- `generator_provider`
- `provider_status`
- `used_fallback`
- `source_check`
- `policy_check`
- `agent_trace`
- `final_decision`
- `display_route`

`vector_hits` 表示向量侧证据候选，`graph_hits` 表示 GraphSim/图谱侧证据候选，`hybrid_hits` 表示融合后的证据块。
`citations_used`、`source_check`、`policy_check`、`agent_trace` 和 `final_decision` 已属于当前三智能体最小链路。
`display_route` 包含 `intent_type`、`target_grade`、`presentation_mode`、`timeline_ids`、`landmark_ids` 和 `narrative_character`。完整 V1 契约见 `docs/display_route_contract.md`。
后续前端或组员联调不要再按旧的 `citations/debug` 字段写。

## 路线图

四学段真实模型验收入口见[运行说明](docs/live_grade_acceptance.md)：默认离线预检，获准后才调用Qwen；当前尚未完成在线质量验收。

| 阶段 | 目标 |
| --- | --- |
| Phase 1 | 建立 KG-RAG 后端、schema、检索接口和验收问题集 |
| Phase 2 | 接入更强的向量检索和知识图谱模块 |
| Phase 3 | 集成生成、Citation 审查和政治安全审查智能体 |
| Phase 4 | 构建时间线、地图和事件卡片交互层 |
| Phase 5 | 探索 XR 沙盘、数字人讲解和课堂演示流程 |

## 安全与使用边界

本系统用于思政教育辅助、教学展示和有来源支撑的知识检索，不替代教师、官方教学材料或最终人工审核。

生成内容应在 Citation 溯源和安全审查之后再用于正式展示。当证据缺失、不匹配或不足时，系统应提示证据不足，而不是生成无来源结论。
