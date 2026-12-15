# 本地启动与异常恢复

## 本机双教材与千问

在已有环境中启动 Docker Desktop，再从仓库根目录执行

```powershell
conda activate dachuang_2026
python scripts/run_local.py --profile local
```

- 日常使用复用 `zhizheng-pg-lab-postgres-1`。启动器可以启动已停止的该容器，不创建第二个实例。已有数据库应使用 `data/postgres/compose.test.yml` 和 `compose.local.yml` 叠加配置，将 5432 映射至本机 127.0.0.1:15432。连接池最多 4 条连接，密码由环境变量 ZHIZHENG_PG_LAB_PASSWORD 或 outputs/postgres/lab-password.env 提供。保留原命名卷，迁移前先备份。
- 本机需已有 BGE 编码环境、模型目录、Ollama 程序及权重。换机时检查 ZHIZHENG_BGE_PYTHON、ZHIZHENG_BGE_PATH、ZHIZHENG_OLLAMA、ZHIZHENG_MODELS。默认端口依次为编码 18196、模型 11435、后端 8000、网页 5179。
- 等待模型预热和 ready 成功再打开网页。/health 检查进程，/ready 检查教材检索、编码与模型清单。模型预热最多等待 120 秒，本地生成和复核各限 60 秒，页面共等 135 秒。在线模式仍分别为 18 秒与 45 秒。
- 只有通过复核的回答可以输出和复制。取消请求会停止网页等待，在下一次进度回调中止后续流程，已进入的推理可能继续运行。反馈含问题、引用编号和原因，仅保存在当前标签页的 sessionStorage，最多 50 条。最近五次问答在页面内存中，点选可回看，切换教材、章节或新建会话后清空。追问只传明确主题，遇到歧义请写出名称。
- 需要诊断时追加 `--trace`。追踪可能包含问题、模型草稿及教材内容，仅留本机。模型报告实际用量时记录 Token 数。8192 上下文中为输出保留 900，输入按 UTF-8 字节保守估算，优先保留完整高排名证据，过长时提示复核。
- Ctrl+C 退出本次启动的服务。数据库独立保留，可用 `docker stop zhizheng-pg-lab-postgres-1` 停止。只有独立空库验收才使用 `scripts/verify_v2_delivery.py --isolated`，结束时移除该次容器，保留数据卷。

## 早期配置与历史验收

> 合入状态：本文涉及的整合功能已通过[PR #51](https://github.com/upstream1119/Traceable-Ideological-Education-RAG/pull/51)进入主线（功能合并提交0d7a2e3）。下文保留各阶段当时的“未提交/未合并”和待办记录，不作为当前Git状态；功能合并不代表真实LLM、来源/坐标、整段音频或生产部署已经验收。当前代码版本以Git为准。

> 2026-11-02 的前后端整合结果见[整合审查](v1_integration_review.md)。下文保留启动阶段实跑记录。

本入口使用现有 Python 环境、Node 和 web/node_modules，不安装依赖，不改私有 .env.local。默认模板与本地 Ollama 模式均不调用付费服务。

## 本地千问

先确认本机独立 Ollama 服务监听 127.0.0.1:11435，且已下载对应模型。可通过 `Invoke-RestMethod http://127.0.0.1:11435/api/tags` 查看模型。以下命令任选一条，切换前按 Ctrl+C 停止上一次启动器。

```powershell
python -B scripts/run_local.py --ollama
python -B scripts/run_local.py --ollama qwen3.5:4b
```

第一条默认使用 `qwen3:4b-instruct-2507-q4_K_M`。两条命令默认使用 V1 检索。要使用双教材过滤，请先启动已导入教材的 PostgreSQL 和本地 BGE 编码服务（18196），再追加 `--retrieval-profile postgres`。

本机模型同时负责回答和证据复核，按阶段约束 JSON 输出。若生成或复核失败，前端不显示正式回答。检查返回的 generator_provider、provider_status、used_fallback 和 final_decision 即可区分模型调用与最终放行。在线千问使用单独的 `--online`，可能消耗额度，与 `--ollama` 互斥。

### 智证 3.0 微调前代码基线（2026-12-13）

本地 Git 标签为 `v3.0.0-pre-sft`，基于 2.0 提交 `00ef8c4`。未加载项目训练的适配器。复现双教材配置时请显式指定检索模式。

```powershell
python -B scripts/run_local.py --retrieval-profile postgres --ollama qwen3:4b-instruct-2507-q4_K_M
```

| 项目 | 对照条件 |
| --- | --- |
| 推理服务 | Ollama 0.40.22，127.0.0.1:11435，使用本机 /api/chat |
| Qwen3 模型清单 SHA-256 | `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` |
| 推理参数 | temperature=0，num_ctx=8192，num_predict=900，单次请求超时设置 18 秒，未指定随机种子 |
| 生成与复核 | 同一模型分两阶段处理，保留选句与改写分支。模型按 JSON 结构返回，网页 SSE 推送阶段进度 |
| 12 月 12 日初测数据 | 2 本教材、12 章、317 个片段，BGE small zh v1.5 快照 `7999e1d3359715c523056ef9478215996d62a620` |

标签仅固定代码和文档。模型权重、教材数据库、私有配置和逐题日志单独保管。此前 8 个请求用于调试。正式评测须另存题集版本、教材快照、候选证据与逐题结果，区分模型回答、模板回退和审核放行。

## 一条命令启动

在仓库根目录打开PowerShell：

```powershell
& D:/anaconda/envs/dachuang_2026/python.exe -B scripts/run_local.py
```

看到ready=true后访问http://127.0.0.1:5179。按Ctrl+C停止本次服务。后端为http://127.0.0.1:8000，前端通过同源/api代理连接，不需要额外CORS配置；127.0.0.1只表示本机，不是局域网或公网部署地址。

先检查环境或更换端口：

```powershell
& D:/anaconda/envs/dachuang_2026/python.exe -B scripts/run_local.py --check-only
& D:/anaconda/envs/dachuang_2026/python.exe -B scripts/run_local.py --api-port 18080 --web-port 15179
```

无参数时启动器使用本地规则检索、模板摘要、API 数据源和同源代理，禁用 FAISS 与运行审计。它不会继承父环境中的 LLM 开关触发收费调用。

## 启动与退出行为

1. 检查当前Python模块、Node、已有Vite依赖及教材/图谱/形象资产。
2. 检查127.0.0.1的前后端端口。冲突就退出并提示换端口，不终止占用者。
3. 同步并验证展示资产，失败不启动服务。
4. 启动本轮Python API和Vite，核对/health及/api/health的status=ok、service=zhizheng-sizheng，再输出ready=true。
5. 服务异常退出、Ctrl+C或指定运行时长结束时，只清理本启动器创建且仍存活的进程及其子进程，不枚举关闭其他服务。

每次在outputs/local_runs/<UTC时间>/保存后端/前端/同步日志与runtime.json。记录仅包含允许的模式、URL、解释器和本轮PID，不导出整个环境或密钥。未就绪不能把“进程已创建”当成启动成功。

web/.env.example用于单独运行Vite时参考；一体启动无需复制文件。DACHUANG_API_PROXY_TARGET在Vite服务端配置代理目标，API地址使用VITE_API_BASE_URL=/api。API Base URL拒绝非HTTP(S)、凭证、查询参数和片段，错误不静默降级为Mock。

## 页面错误与恢复

- 连接中断/HTTP失败/超时/空响应/坏JSON：显示请求错误，移除正式回答和讲解入口，保留输入。
- 配置缺失或非法：提示检查启动配置、重启页面服务，详情中保留错误码；不自动改用模拟答案。
- 矛盾或畸形响应：仍由响应边界进入数据契约异常，不能通过重试按钮绕过校验。
- “重试上次查询”只在用户点击后重发上一次已提交的问题、学段与场景快照，不把当前尚未提交的草稿发送出去。编辑、切学段本身不请求。
- 前端45秒停止等待并取消浏览器请求，不保证服务端任务已立即结束。避免在服务繁忙时连续重复提交。
- 未知时空ID、空图谱、缺原文及地图底图失败继续使用相应模块的空/错状态，不能伪造资产或答案。

## 本轮实际验证

- 一体启动器在18080/15179实际启动，两个健康检查成功，指定3秒后退出并释放端口；记录outputs/local_runs/20261102T124151931337Z/。这是本机已有环境复跑，不是新机器安装验收。
- 真实关闭后端、保持前端在线，页面显示错误且清除旧回答；重启同一后端后手动重试恢复，重发的是上次查询而非新草稿。
- 使用真实缺失启动模式、缺失API Base URL的两个Vite实例，页面分别报配置错误，均0次/retrieve POST，未出现Mock回退。
- 明确受控注入HTTP503、空体、坏JSON、矛盾final_decision及45秒超时，逐项校验无正式输出并可重试恢复。超时通过受控网络与浏览器时钟推进，不当作实际等候45秒或真实后端超时证据。
- 完整一轮浏览器13次POST，另有1次Node健康样例/retrieve调用用于制作异常响应，pageerror为空；所有测试子进程退出后端口已释放。材料在outputs/reviews/2026-11-02-local-runtime/2026-11-02T12-50-12-010Z/。
- 首轮脚本把retrieveDataSource.ts模块请求误计为/retrieve，导致断言中断；缩小为POST且路径末尾/retrieve后通过。首轮目录保留，不把脚本计数问题写成产品故障。
- 后端282通过、5来源跳过、3SWIG警告；前端225项、类型和构建通过，40题再次40/40工程通过：outputs/v1_acceptance/20261102T125230417778Z/。跳过不等于来源核验，规则/template不等于真实LLM质量。

## 下一阶段

当前本地功能与异常处理已可按本文件复跑，代码仍在pengyihan且未提交/推送/合并/部署。下一步整理本轮代码的提交/PR评审范围与剩余内容验收项；付费模型、正式时空坐标/原PDF、完整语音试听及新环境/生产部署验收分别推进。软著材料应来自后续真正验收并冻结的版本，不将本轮本地联通自动认作V1.0发布完成。
