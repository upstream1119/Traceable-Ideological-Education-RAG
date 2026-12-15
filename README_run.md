# 多智能体赋能的跨模态零幻觉交互式思政教育系统 - 开发指南

当前本机双教材入口见[本地启动与异常恢复](docs/local_runtime.md)。使用 `python scripts/run_local.py --profile local` 启动，检索与回答审核分别由 `src/retriever/hybrid_retriever.py` 和 `src/answer_workflow.py` 负责。

## ⚙️ 1. 环境准备（当前：Windows 本地试运行）
确保你已经安装 Conda，并在 PowerShell 执行：
```powershell
conda activate dachuang
pip install fastapi uvicorn faiss-cpu networkx pyyaml
```

## 🛠️ 2. 执行纪律：先 Sample，后全量
为了保证数据质量，严禁跳过质检步骤！提交任何数据样本（Sample）或全量数据前，必须在本地运行质检脚本：

```powershell
# 示例：校验你清洗出来的 events.jsonl
python src/utils/validate_jsonl.py data/processed/events.jsonl
```

注意：只有终端打印出 ✅ 质检通过！，才允许将数据提交给组长验收。如果报错，请对照 configs/schema.yaml 自行修改。

提交 GraphSim 三元组前，还必须检查 `source_chunk_ids` 是否真实存在于正式知识库：

```powershell
python src/utils/validate_triples.py `
  --triples data/graph/triples_demo.jsonl `
  --chunks data/processed/text_chunks_sizheng_v1.jsonl `
           data/processed/text_chunks_sizheng_v2.jsonl
```

该脚本只做校验，不会自动修改三元组或 chunk。出现 `source_chunk_id 不存在` 时，必须回到原文重新确认关系证据，禁止只按编号猜测替换。

## 🌐 3. 本地接口预览（Mock 环境）
当你需要调试后端接口时，启动 FastAPI 服务：

```powershell
uvicorn src.api.main:app --reload
```

服务启动后，可以在浏览器访问 http://127.0.0.1:8000/docs 查看自动生成的 API 文档。
后续迁移到实验室 WSL2 时，命令基本不变，仅终端环境切换。

## 🧪 4. FAISS 向量检索冒烟实验

确认 `.env.local` 中已经配置 `DASHSCOPE_API_KEY` 后，可以运行：

```powershell
D:\anaconda\envs\dachuang_2026\python.exe -X utf8 scripts\run_embedding_faiss_smoke_test.py --limit 10 --top-k 5
```

默认索引语料：

```text
data/processed/text_chunks_sizheng_v1.jsonl
data/processed/text_chunks_sizheng_v2.jsonl
```

输出目录：

```text
outputs/vector_experiments/2026-06-faiss-smoke/
```

主要输出：

- `index.faiss`
- `metadata.json`
- `results.jsonl`
- `summary.md`

注意：该命令会调用阿里云百炼 `text-embedding-v4`，会产生少量 API token 消费。除非正在做负责人验收或正式实验记录，组员不要重复重建索引；若 chunk 数据、模型和维度未变化，应优先使用 `--reuse-index-dir` 复用已有索引。

## 5. 可选启用 FAISS 后端

默认 `/retrieve` 仍使用轻量文本召回，保证组员本地能稳定运行。负责人验收真实 FAISS 链路时，可以临时启用：

```powershell
$env:DACHUANG_RETRIEVE_MODE="mock"
$env:DACHUANG_LOCAL_MOCK_ACK="1"
$env:DACHUANG_VECTOR_BACKEND="faiss"
$env:DACHUANG_FAISS_INDEX_DIR="outputs\vector_experiments\2026-06-faiss-smoke\20260623_213511"
uvicorn src.api.main:app --reload
```

启用后，`retrieve_vector()` 会优先读取：

```text
DACHUANG_FAISS_INDEX_DIR/index.faiss
DACHUANG_FAISS_INDEX_DIR/metadata.json
```

如果索引目录不存在、API key 缺失、Embedding 调用失败或维度不匹配，系统会自动回退到原来的轻量召回，不会破坏 `/retrieve` 返回契约。

## BM25 文本召回对照

BM25 通过词项频率、逆文档频率和文档长度为教材片段打分。当前按连续汉字做重叠二元组，数字和拉丁词保留为完整词项。只在 `DACHUANG_VECTOR_BACKEND=bm25` 时选择实验文本召回，向量侧结果沿用 `vector_hits` 响应字段。BM25 分数按本次查询最高分归一化，再接入现有图谱融合。

在仓库根目录运行以下命令可对照原 40 题和 24 道补充题。脚本强制本地模板，不调用外部 Embedding 或生成服务。实验的工程检查退步记录在 `results.json`，实验模式退出码表示运行是否完成。

```powershell
python -B scripts/run_v1_retrieval_baseline.py --suite acceptance --text-backend rule
python -B scripts/run_v1_retrieval_baseline.py --suite acceptance --text-backend bm25
python -B scripts/run_v1_retrieval_baseline.py --suite supplement --text-backend rule
python -B scripts/run_v1_retrieval_baseline.py --suite supplement --text-backend bm25
```

2026-12-04 的补充题融合 Recall@3 为 69.44% → 94.44%，前 3 条找齐必需证据由 11/18 提到 17/18；原 40 题的宏平均 Recall@3 为 91.67% → 90.28%，工程检查 40/40 → 37/40，其中 `v1qa_039` 从阻断变为模板通过。BM25 保留为可复跑对照，默认规则召回适合继续验收。

## 本地 BGE 向量召回对照

`scripts/run_local_vector_comparison.py` 用相同题集比较规则、BM25 和本地 BGE + FAISS，分别记录单路及加入同一图谱候选后的结果。每路最多取 3 条，向量路用精确余弦相似度，直接对比标注证据 ID。对照只执行检索，报告中的无标注证据题用于观察候选，无法由此推断最终门控。

依次用大创环境执行 `prepare <输出目录>`，用已有 Sentence Transformers 环境执行 `encode <输出目录> --model-path <本地BGE快照目录>`，最后用大创环境执行 `compare <输出目录>`。三个阶段均通过 `python -B scripts/run_local_vector_comparison.py` 调用。编码强制离线，跨环境通过输入和向量文件交接，复跑请使用新目录。生成的索引和查询向量来自同一本地模型。

## 候选融合与章节重排对照

生成本地 BGE 对照结果后，可以复用其候选运行以下对照。脚本按片段 ID 合并各路候选，用固定参数 `k=60` 比较 RRF，并在四路 RRF 排名上额外比较现有章节规则重排。输出各路贡献与逐题排名，保留 V1.0 加权融合为对照。

```powershell
python -B scripts/run_retrieval_fusion_comparison.py outputs/vector_comparison/2026-12-04-bge-small-zh-v1.5
```

该对照只评估排序与证据覆盖。无证据标签题有候选的比例是排查线索，选型还需独立核对生成与最终门控。

2026-12-04 补充对照保留等权四路 RRF 为 V1.1 候选。等权前三条找齐原集 36/36、补充集 17/18；扩大到前六条仍为同样结果。向量贡献乘以 1.05 后，找齐原集 35/36、补充集 18/18。两种排序都找齐 53/54，漏题不同。章节规则重排未提升前三条的必需证据覆盖。后续以等权方案验证无证据题的生成和最终门控，再决定运行配置。

## 启动 V1.1 四路 RRF 与章节重排

V1.1 选用等权四路 RRF 与章节重排。使用下列 V1.1 启动命令验证后续功能，V1.0 启动入口用于复跑旧基线。

先按上文生成 308 条教材的本地 BGE 对照索引。使用两个 Python 环境分别运行编码器和问答服务：编码器使用已有 PyTorch／Sentence Transformers 的环境，问答服务使用大创的 FAISS 环境。编码器仅监听 `127.0.0.1:18196`。

```powershell
# 在支持 Sentence Transformers 的环境中运行，替换为生成索引时使用的模型快照
python -B scripts/run_bge_encoder.py <本地BGE快照目录>
```

```powershell
# 在另一个终端的大创环境中启动问答服务
python -B scripts/run_local.py --retrieval-profile rrf --bge-index-dir outputs/vector_comparison/2026-12-04-bge-small-zh-v1.5
```

每路取前三条，等权 RRF 按片段 ID 去重并求和，随后应用现有章节规则重排。响应保留逐路名次、融合分、章节加分和教材引用。启用该配置后，模型快照或教材索引不匹配、编码端断开或超时会返回 HTTP 503。启动命令默认用 V1.0 检索，可为历史验收保留对照。

本地模板联调的 64 题前三条与离线排序一致。门控修复前原工程验收为 36/40。修复后复用已生成的真实本地 BGE 向量，原 40 题恢复为 40/40，4 道无证据题阻断，补充集 6 道证据缺口题均待复核。覆盖规则针对当前可识别的未匹配术语与具体细节，当前证据来自本地模板复验。RRF 仍通过显式配置启用。

在固定的 24 道补充题中，18 道有标注证据的题用于计算宏平均 Recall@3。V1.0 的 69.44% 提升到 V1.1 的 94.44%，前三条找齐必需证据的题数由 11/18 增至 17/18。原 40 题工程回归通过。后续开发转向 PostgreSQL + pgvector 的教材与章节过滤、批量更新和持久化。

## 2.0 教材库首次导入与章节查询

首版使用三张表组织教材、章和片段。样本来自同一本正式教材，共 308 条片段、11 个章级目录。片段主键沿用已有 ID；教材和章的初始 ID 从书名、章标题确定性生成。完整章节路径与 PDF 页码仍保存在片段上。改目录名或区分同名版本时，需在后续入库管理中保留身份映射。

```powershell
python -B scripts/prepare_postgres_textbooks.py outputs/vector_comparison/2026-12-04-bge-small-zh-v1.5 outputs/postgres/first-import
```

脚本核对 BGE 输入、快照与 512 维向量，生成事务导入和查询示例。使用新输出目录复跑。教学初验使用单独的练习数据库，服务端须先安装 pgvector。配置连接后，在仓库根目录依次运行，示例以 psql 已配置连接环境为前提：

```powershell
psql -X -v ON_ERROR_STOP=1 -f data/postgres/01_schema.sql
psql -X -v ON_ERROR_STOP=1 -f outputs/postgres/first-import/import.psql
psql -X -v ON_ERROR_STOP=1 -f outputs/postgres/first-import/search_example.psql
```

导入先按教材、章节、片段顺序写入，以片段 ID 处理重复项。查询用 JOIN 关联出处，按教材、章与向量快照筛选，再按余弦距离取前三。

2026-12-07 已在本机 Docker 练习库验证首次导入 308 条、重复导入、外键错误后的回滚和数据库重启。重启后的实查 CSV 与验收记录位于 `outputs/postgres/2026-12-07-live-chapter-query.csv` 和 `outputs/postgres/2026-12-07-db-receipt.json`。已有练习库可在 Ubuntu 终端运行 `bash scripts/run_postgres_textbook_lab.sh query` 查看同一查询。

### 独立练习库验收

在已有 Docker Compose 的 Ubuntu 终端进入仓库根目录。练习库使用独立的命名数据卷，数据库端口只在容器网络内可用。将 `ZHIZHENG_PG_LAB_PASSWORD` 在当前会话设为本地练习密码后，再执行下列命令。首次执行要求练习库内没有 `zhizheng` schema，验收会留存数据，避免覆盖已有结果。

```bash
docker compose -f data/postgres/compose.test.yml up -d --wait
python3 -B scripts/verify_postgres_textbooks.py import --compose \
  --database zhizheng_textbook_test --receipt outputs/postgres/first-db-receipt.json
docker compose -f data/postgres/compose.test.yml restart postgres
docker compose -f data/postgres/compose.test.yml up -d --wait
python3 -B scripts/verify_postgres_textbooks.py after-restart --compose \
  --database zhizheng_textbook_test --receipt outputs/postgres/first-db-receipt.json
```

首次验收检查上文的 308 条教材、章节内 SQL 排名、重复导入后的数据指纹，以及写入后故意触发外键错误时的事务回滚。第二次验收查数据库进程启动时间，确认发生过重启，再核对数据指纹和查询结果。

### 在 FastAPI 中使用教材库

保持上面的练习库和本地 BGE 编码器运行。在仓库根目录启动后端，以下使用当前项目已配置的 Python 环境。

```powershell
$env:DACHUANG_RETRIEVE_MODE = "local"
$env:DACHUANG_RETRIEVAL_PROFILE = "postgres"
$env:DACHUANG_GENERATOR_MODE = "template"
python -B -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

本地排查单道题时，在启动前设置 `$env:DACHUANG_AUDIT_ENABLED = "1"`。JSON 与 SSE 的最终结果均包含 `runtime_audit.request_id`，用它可以在 `outputs/runtime_audit/<UTC 日期>/<request_id>.json` 找到记录。记录包含教材范围及其内容指纹、按排名排列的召回候选、实际交给生成的证据、最终引用、审核结论和各阶段耗时。生成阶段耗时包含其内部的模型生成与证据复核，末尾审核耗时对应来源检查与发布门控。审计文件包含问题、原文与模型原始输出，默认只在本地排查时开启。

也可给 `scripts/run_local.py` 传入 `--retrieval-profile postgres` 启动整套应用。网页会显示「教材」和「章节」，换教材后章节恢复为「全部章节」，点击「提交查询」才执行检索。目录读取失败时可在页面重试。独立配置前端时使用 `VITE_RETRIEVE_MODE=api`、`VITE_API_BASE_URL=/api` 和 `VITE_TEXTBOOK_FILTERS=1`。

用 `GET /textbooks` 查询当前教材和章节 ID，再在 `POST /retrieve` 的 JSON 请求体中填写 `query` 以及可选的 `textbook_id`、`chapter_id`。只传教材时搜索整本，只传章节时搜索对应章，两个都传时按交集搜索。无效 ID 格式返回 422，范围不存在返回 404，无法读取练习库、BGE 不可用或向量模型版本不兼容返回 503。带范围的查询以证据卡展示，其地图和人物资产需要另行建立与库内证据的对应关系。

PostgreSQL 在一条 SQL 中返回限定范围内的片段和余弦距离前三。规则、BM25 和图谱从同一片段范围取候选，再走等权 RRF、章节重排、生成和复核。旧图谱边只有在找到范围内且与原版内容、出处一致的片段时才参与查询。限定范围后，如果已有主题词在候选标题和正文中均缺少证据，接口保留候选用于核对，并停止生成正式回答。

本地练习配置通过 WSL 和容器内的 `psql` 查询数据库，使用 `psql` 变量传入筛选值，每次查询启动一个子进程。数据库端口留在容器网络内。正式运行可将这个访问层替换为 PostgreSQL 驱动和连接池。也可用接口文档 `/docs` 发起请求。

### 批量更新教材片段

启动带有 `/encode-documents` 的本地 BGE 编码器，再用当前项目 Python 环境执行：

```powershell
python -B scripts/update_postgres_textbooks.py path/to/revised_chunks.jsonl
```

输入是 UTF-8 JSONL，每行一个完整片段，沿用现有语料的 `id`、`title`、`text`、`citation.doc/section/page` 结构。有实体、标签和主题时保留原字段，它们与正文、标题、章节一起构成向量输入。修订沿用原片段 ID，新增片段应分配新的 ID。只改 PDF 页码会复用现有向量。命令返回 `added`、`updated`、`unchanged`、`reembedded` 四个计数。批次中省略的片段继续保留。

编码在写入前完成，写入时再次核对向量版本和已读取片段的行版本。若准备期间发生并发修改，整批回滚，可重新读取并执行。提交成功后下一次查询就能使用新数据。默认连接 `zhizheng_textbook_test`，也可以在当前会话通过 `DACHUANG_PG_DATABASE` 指定已初始化的隔离验收数据库。

发生变更的增量导入会在同一个事务里记录批次编号、来源摘要和片段前后版本。用 `python -B scripts/restore_textbook_batch.py` 查看台账。需要恢复某批次时，先在独立库验证，再按变更授权执行 `python -B scripts/restore_textbook_batch.py --restore 批次编号`。恢复会撤回该批次新增的片段和空目录。已被后续修改的片段会让恢复整体拒绝。台账从启用后的首次变更开始记录。

2026-12-08 的本机扩库试点使用《中国近现代史纲要（2021年版）》扫描件第五章第二节的遵义会议和长征内容，经 Windows 中文 OCR、逐页对照、按段切分后新增 9 条记录。引用保留 PDF 页码 142–146，对应印刷页码 129–133。练习库现有 2 本书、12 章、317 个片段。真实网页与接口均验证了同题切换教材时引用限定在所选范围。验收材料在本地忽略目录 `outputs/postgres/2026-12-08-textbook-pilot/`。

### 问答进度流

网页提交一次 `POST /retrieve/stream`，请求字段与 `POST /retrieve` 相同。FastAPI 以 `text/event-stream` 返回事件，网页使用 `fetch` 边读边更新进度。原 `POST /retrieve` 继续返回单份 JSON，供评测脚本等使用。

- `progress` 仅包含当前阶段，依次为检索、生成、复核。证据不足而跳过生成时，客户端直接进入复核。
- `result` 是唯一的最终结果。复核通过才包含回答正文。待复核或阻断时正文为空，前端仍走原有决策门控。
- `error` 表示流开启后请求失败。连接中断且未收到最终事件时，网页提示重试。等待期间，服务端按需发送 SSE 注释作为心跳。

生产反向代理需要允许流式响应逐段透传，避免代理缓冲。用户重新提交或换教材范围时，页面中止上一次的读取。后端已经发出的同步模型调用会等调用本身结束，随后停止旧请求的后续阶段。

### 同一会话内连续追问

在网页上先问「遵义会议有什么意义？」，再问「那它对长征有什么影响？」。网页用 `previous_question` 传上一条主题问题。后端通过已有教材实体别名解析指代，再按「遵义会议对长征有什么影响？」重新检索。响应的 `query` 保留原问题，有改写时另返回 `effective_query`。找不到唯一指代时，返回 `clarification` 并停止检索。两个问答接口共用这一逻辑。

当前会话记录最近一条明确的主题问题。连续追问保留同一主题，提交明确的新问题会更新主题。「新建会话」、刷新页面或切换教材和章节时清空上下文。请求只用历史问题解析指代，检索与引用均来自本次指定范围。首版支持常见中文指代和省略问句，其中被指代的实体须在现有别名表中能唯一识别。

### 2.0 逐题评测

保留已导入两本教材的本机数据库，运行 BGE 和 `postgres/template` 的 FastAPI。在项目 Python 环境执行下面的命令，输出目录使用一个新名称。

```powershell
python -B scripts/run_v2_retrieval_evaluation.py --api-base-url http://127.0.0.1:8000 --output outputs/v2_evaluation/new-run
```

评测比较 V1 规则＋图谱、V2 全教材和 V2 限原教材三个配置。40 道原题和 24 道补充题继续使用既有证据标签，其中未标注证据的题只统计决策。V2 全库可能出现未纳入旧标签的新教材证据，需查看逐题结果。独立的 SSE 专项验证教材与章节范围、连续追问、澄清及证据不足。

`run.json` 记录运行配置和输入指纹，`raw-questions.jsonl` 与 `raw-sse.jsonl` 保存逐题原始响应及阶段时间，`per-question.csv`、`metrics.json` 和 `summary.md` 用于核对变化。用这一轮模板结果判断检索和工程行为，答案内容验收另行结合原文。

FAISS 与 pgvector 纯向量对照使用 `scripts/compare_postgres_faiss.py --vectors 本地BGE语料目录 --output 新输出目录`。2026-12-08 固定原教材 308 条和 BGE 查询向量，64 道题的 Top-3、Top-6 顺序各有 64/64 完全一致，最大相似度差约 0.00000064。逐题记录在 `outputs/v2_evaluation/vector-parity-2026-12-08-113719/comparison.json`。

### 2.0 本机交付验收

本机运行需要 Docker Desktop、Ubuntu WSL、项目 Python 和网页依赖，以及已下载的 BGE 快照和能运行该模型的 Python。首次搭建练习环境时，先运行 `scripts/run_postgres_textbook_lab.sh start` 生成本机 Compose 密码文件并准备镜像。首批语料导入文件由上文的 `scripts/prepare_postgres_textbooks.py` 生成，第二本教材使用校对后的 JSONL 批次。

在项目 Python 环境和仓库根目录运行下列命令。将 BGE 路径换成本机位置，使用新输出目录，确保本次验收的三个端口空闲。

```powershell
python -B scripts/verify_v2_delivery.py --isolated `
  --base-import outputs/postgres/2026-12-07-first-import/import.psql `
  --second-book outputs/postgres/2026-12-08-textbook-pilot/textbook-ch05-pilot.jsonl `
  --encoder-python PATH_TO_BGE_PYTHON `
  --snapshot PATH_TO_BGE_SNAPSHOT `
  --output outputs/v2_delivery/new-check
```

此命令复用现有网页启动器，使用单独的 Compose 项目和数据卷。先从空库导入原教材，再导入第二本教材，验证重复导入、按章查询、SSE 和追问。随后停库、重启数据库并核对数据指纹，停编码器并检查错误事件，最后重启网页、API 和编码器并比对引用。验收结束后临时应用和验收容器会停止，验收卷与日志保留。可在输出目录查看 `receipt.json`。

正式在线验收使用 `scripts/run_local.py --retrieval-profile postgres --online`，需另行确认在线模型调用范围和额度。本地模板验收验证工程链路，在线回答质量与在线延迟以实际在线样例为准。

在线验收脚本 `scripts/verify_v2_online.py` 固定提交四个请求。同一道遵义会议题分别限定两本教材，再在第二本追问长征，最后验证旧书证据不足的章节是否阻断。脚本记录 SSE 事件、引用页码、实际生成模式、回退情况与耗时。对模板启动的服务使用 `--template-preflight`。确认额度后，对在线启动的服务使用 `--approved-call-limit 8`，两种模式都需要 `--output` 指向新目录。不要把预检命令指向在线服务。在线语义质量仍需逐条对教材原文核对。

换机复验需要当前代码、基础导入 SQL、第二本教材的校对 JSONL，以及同版本的 BGE 快照。目标机独立配置本地凭据和 Compose 密码，启动后按上面的本机验收命令重跑。记录目标机的运行环境、导入计数、重启前后数据指纹和引用。验收脚本当前的 Windows Docker 路径使用名为 `Ubuntu-26.04` 的 WSL 发行版。

2026-12-08 的本机基线使用 `pengyihan` 工作区（基线提交 `89c99dc` 加当前开发改动）、项目 Python 3.10.20、编码器 Python 3.11.15、Node.js 22.14.0、PostgreSQL 17 与 pgvector 0.8.2。空库导入后共 2 本教材、12 章、317 个片段，重启后数据指纹和查询引用一致，数据库与编码器停机提示通过。回执位于 `outputs/v2_delivery/2026-12-08-111006/receipt.json`，逐题基线位于 `outputs/v2_evaluation/2026-12-08-102702/summary.md`。

同日完成通义千问在线抽检，四个工程场景通过。三条可答题使用在线生成且无回退，端到端耗时 14.34–24.29 秒。错章题缺证据，跳过模型生成并阻断输出。追问正文中「濒临失败」比引用里的「从危难中走出」更强，记录为措辞校准样例。在线回执位于 `outputs/v2_delivery/online-2026-12-08-112032/summary.json`。已知缺口还包括赴朝部队功绩表彰题的融合降位和待指定目标机的跨机器部署复验。

### 2.0 在线回答与原文选句

PostgreSQL 检索配合在线生成时，未指定学段且问题包含“意义、影响、先后、时间顺序、时序”之一时，模型按回答顺序选择 1 至 4 句教材原文。服务端按本次证据目录还原句子并添加引用，复核检查切题性、指代、覆盖和顺序。如果选句无效或任一段未通过复核，整答回退。指定学段和其他题型保留原教学改写。调试时可在 generation_result 中查看 strategy，selection 表示选句，composition 表示改写。

2026-12-12 用 12 月 11 日三道问题的原始检索证据调用 qwen-plus，选句和复核共 6 次。随后用本机 PostgreSQL、BGE 和 FastAPI SSE 重跑检索并回放这 6 次响应，逐题确认选句提示相同，3 题均未回退且引文一致。详见 `outputs/v2_delivery/selection-online-20261212-090635/review.md`。此次分段验证不计作换机复验或整站在线延迟测量。

## 6. 后端对比实验：轻量检索 vs FAISS

在不改变默认 `/retrieve` 行为的前提下，可以运行 10 题小样本对比：

```powershell
D:\anaconda\envs\dachuang_2026\python.exe -X utf8 scripts\run_retrieve_backend_comparison.py `
  --faiss-index-dir outputs\vector_experiments\2026-06-faiss-smoke\20260623_213511 `
  --limit 10
```

输出位于：

```text
outputs/retrieve_experiments/2026-06-backend-comparison/
```

说明：

- lightweight 组不调用 embedding。
- FAISS 组只调用 query embedding，不重建索引。
- 脚本强制 `DACHUANG_GENERATOR_MODE=template`，不调用 LLM。
- 结果用于判断 FAISS 是否具备进入默认检索链路的条件。
