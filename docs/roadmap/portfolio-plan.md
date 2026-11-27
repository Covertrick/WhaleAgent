# 从「研究型 Agent」到「可演示的求职项目」：缺口分析与实施规划

> 本文只写代码里能验证的事实，每条结论带 `文件:行号`。
> 目标岗位假设：Agent / LLM 应用 / 大模型工程（偏工程落地，不要求训模型）。

---

## 0. 先纠正三个判断

| 你的判断 | 实际情况 | 证据 |
|---|---|---|
| 没有界面 | 有，但**默认关闭**、不在默认依赖里、且是「终端用户看板」不是「过程查看器」 | `config.py:134` `ADMIN_PORT` 默认 `"0"`；`requirements.txt` 中 fastapi/uvicorn/itsdangerous 全被注释 |
| 没有前后端 | 有后端（FastAPI，约 30 个端点）和一个 400 行单文件 Vue3 CDN 页面；**前端只消费 7 个端点**，`/harness/runs` 这组后端写好了但前端一行没接 | `admin/static/dashboard.html:8-10`（unpkg 引入 Vue，无构建）；`admin/server.py:120-137`（只有 `/dash` 一个页面路由） |
| 记忆压缩 / RAG 没实现 | 都实现了，但都是**「能跑通」级别**，缺算法深度与量化证据 | 见第 2、3 节 |

真正成立的那句是：**「没办法展示详细过程」**。这不是前端问题，是**数据没被记录**的问题——见 1.3。

---

## 1. 界面 / 过程可视化：到底缺什么

### 1.1 现在的形态

- 单文件 `dashboard.html`，Vue3 从 unpkg CDN 全局引入，无构建、无路由、无组件拆分、无 store；切页靠 `tab` 状态 + `v-show`（`:71-76`）。
- 只有一个页面 `/dash`。全站 30 个接口，前端用到 7 个：`/metrics`、`/api/me`、`/api/knowledge`、`/api/schedules`、`/api/vault`。
- 面板能力：指标卡、待办看板、知识网络图（ECharts）、记忆检索。**是给 QQ 用户看自己的数据，不是给开发者看 Agent 怎么想。**

### 1.2 三个真实缺陷

1. **`/harness/runs` 有实现，前端没接。** `admin/server.py:62-113` 注册了 run 列表/详情，`harness/trace.py:23-66` 也组装好了 `status/text/reply/intents/decisions`，但 dashboard 里没有任何入口。
2. **认证不隔离。** Magic Link 只校验签名，**没有 owner 校验**（`admin/server.py:46-56`）；`/metrics`、`/plugins`、`/harness/runs`、vault 读写对所有持链接者共享。默认 `ADMIN_BIND=0.0.0.0`（`config.py:140`）、默认开 cloudflare 隧道（`:142`）。secret 未配置时回退到硬编码 `"tiny-qq-agent-dev"`（`admin/auth.py:20-22`）——可伪造 token。
3. **前端两个真 bug**：ECharts 在 `v-show` 隐藏的 tab 里 `init`，且无 resize 监听 → 图表常空白；`setStatus/delSched` 等写操作无 try/catch → 失败静默。

### 1.3 为什么「详细过程」展示不出来（核心结论）

**不是 UI 缺失，是 trace 数据缺失。** 分三层：

| 数据 | 状态 |
|---|---|
| Intent 账本（skill/status/effect_class/recovery/usage） | ✅ 有，`harness/trace.py:8-20` |
| 决策序列（kind/reason_codes/target_nodes/observation_keys） | ⚠️ 只有 EGAA 的 QQ 路径落盘（`application/run_driver.py:192-204`）；**ReAct 路径的 decisions 在 `core/loop.py:105-107` 直接丢弃** |
| 工具返回内容 | ❌ sidecar 只存 `tool+arguments`，content 被丢（`run_driver.py:91`） |
| 模型输入/输出、每步 token | ❌ 完全不落盘。`usage.db` 连 `run_id` 列都没有（`observability/usage.py:34-46`），token 无法归因到某一步 |
| 计划图 DAG / 证据槽 | ❌ 只在内存（`policies/egaa.py`），无落盘 |
| 实时流 | ❌ 无 SSE/WebSocket，前端只有「刷新」按钮（`dashboard.html:56`） |

**结论：即使把前端做出来，现在也只有「账本」，没有「过程」。必须先补 trace 写入。**

### 1.4 缺口清单

| 缺什么 | 严重度 | 人日 |
|---|---|---|
| 统一 Trace Schema + 每步落盘（ReAct/EGAA 共用） | 阻断 | 3 |
| Run 列表 + 详情页（后端已有，纯前端） | 阻断 | 1.5 |
| 逐步时间线（step / 决策 / 工具 / 耗时 / token） | 阻断 | 2.5 |
| token 归因到 run/step（usage 表加 run_id/phase） | 高 | 1.5 |
| 工具结果摘要 + 证据槽快照落盘 | 高 | 2.5 |
| 计划图 DAG 可视化（复用 ECharts） | 中 | 2 |
| SSE 实时 + 轮询兜底 | 中 | 1.5 |
| 修认证（owner 校验、强制 secret、默认 127.0.0.1） | 阻断（对外演示前必须） | 1 |
| 修 ECharts 0 宽 + 补 loading/错误态 + CDN 本地化 | 中 | 1 |

---

## 2. 记忆压缩：算法层面缺什么

### 2.1 现在的算法（`agent/compaction/compactor.py`）

四级管道，全部按**字符数**触发：

1. `tool_result_budget`：本轮工具结果合计 > 200000 字符，从最长的开始落盘，单条 > 30000 字符落盘留 2000 字预览（`:14-16, 60-101`）
2. `snip_compact`：消息数 > 50，保留头 3 条 + 尾部，中间归档成一条 marker（`:103-130`）
3. `micro_compact`：已消费的旧工具结果压成一行占位，保留最近 3 条（`:132-161`）
4. 总字符 > 50000 → `compact_history` 调一次 LLM 生成自由文本摘要（`:239-241`）

### 2.2 五个硬伤（面试会被追着问）

1. **用字符数当 token。** `estimate_chars = len(json.dumps(messages))`（`:28-31`），全仓无 tiktoken。中英混排误差 2–3 倍；而 system 里的记忆召回本身就占 20000 字符（`memory/memory.py:33`），等于 40% 预算给了「不可压缩」部分还没分开记账。
2. **摘要无结构、无校验、无回溯。** prompt 只有一句「保留：当前目标、已做决定、涉及文件、剩余工作、用户约束」（`:176-180`），输出自由文本，`max_tokens=2000`；摘要为空就写 `"(空摘要)"`。没有 JSON schema，没有字段级校验，没有「摘要漏了用户禁止的方案」的检测。
3. **摘要前就已经丢信息。** `summary_input` 超 80000 字符时保留头 1/4 + 尾 3/4，中间直接丢（`:163-172`）。中间恰恰是工具观察最密集的一段。
4. **主动压缩会吞掉刚返回的结果。** `compact_history` 直接重建为 `[system, 一条摘要]`（`:216-217`），本轮刚拿到的工具结果也一起没了。
5. **归档只写不读。** `transcript_*.jsonl` 全仓无读取方（`:52-58`）——存了不能回放、不能回灌、不能做 RAG。

### 2.3 长期记忆的问题（`agent/memory/memory.py`）

- 存储：一条记忆一个 md + frontmatter，重建 `MEMORY.md` 索引（`:134-172`）
- 召回：**让 LLM 从目录里挑编号**（`:301-334`），失败回退正则子串匹配（`:282-299`）。无 embedding。
- 去重：规范化后**严格相等**才判重（`:90-131`），冲突时直接拒写，**不保留「较新修正」**
- **`scope` 字段写了不落盘**（`:136-145`）→ 记忆实际是全局的，跨会话互相污染
- 无衰减、无过期；条数 > 10 才整库重写合并（`:465-552`）
- 讽刺的是：仓库里已有带向量 + 14 天半衰期的 `knowledge/store.py:259-372`，但**只服务 QQ 侧，Coding CLI 用的还是 memory.py**

### 2.4 量化证据：零

- `tests/` 全目录 grep `compact` 无命中
- eval 的 F 类只有 2 条，只断言文件和工具，不测压缩行为
- 项目自己的文档承认：「紧凑计划没有做真实模型对照。不能把这次 token 下降说成提示压缩的结果」（`docs/evaluation/v3-failure-attribution.md:13`）

### 2.5 缺口清单

| 缺什么 | 性质 | 人日 | 面试价值 |
|---|---|---|---|
| token 计数（tiktoken / provider 回填）+ 预算分层（system/memory/history/tool） | 工程 | 2 | 高 |
| 结构化压缩状态：`{goal, constraints[], decisions[], files[], todos[], open_questions[]}` + JSON schema + 校验重试 | 算法 | 3 | 最高 |
| 分段 map-reduce 摘要（不再头尾截断） | 算法 | 2 | 高 |
| 不可压缩槽位（用户约束/未完成 todo 永不进摘要） | 算法 | 1.5 | 高 |
| 压缩后质量验收：约束保留率 / 事实召回率，压缩前后 A/B | 评测 | 3 | 最高 |
| 主动压缩保留最近 N 轮工具对 | 工程 | 0.5 | 中 |
| transcript 回灌：归档可加载、可检索 | 工程 | 2 | 中 |
| 记忆合并成一层：scope 落盘 + 向量召回 + 冲突保留较新 + 衰减 | 算法 | 4 | 高 |

---

## 3. RAG 检索：算法层面缺什么

### 3.1 现状（这条链路比记忆好，工程完整度高）

- 向量层：`sqlite-vec` 可选（`vector/store.py:42-55`），失败回退 BLOB + 手写余弦全表扫（`:270-285`）。**无 ANN**，本质都是暴力扫。
- embedding：默认 `BAAI/bge-small-zh-v1.5`（512 维），维度运行时探测（`embedding.py:47-48`）；失败回退 384 维哈希（`:22`）。
- 切块：只有 Vault 真做了——按 `^#{1,3}` 标题切、`max_chars=800/overlap=80`（`vault/parse.py:34-66`），元数据只有 `path/chunk_ix/title`。知识卡片和群文件**不分块**（`files/index.py:57-67` 只索引文件名 + 一句话摘要）。
- 召回：纯向量。`min_score=0.32`、取 `top_k*5` 候选、时间衰减 0.35–1.0、空结果且 floor>0.18 时降阈值重试（`knowledge/store.py:259-372`）。
- **全仓无 `fts5` / `bm25` / `rerank` / query 改写**（grep 0 命中）。
- 进 prompt：记忆作为 untrusted 块，最多 3 条、硬截断 2000 字（`channel/prompts.py:111-131`）；**无引用标注**，反而禁止念出 file_id/哈希（`:55`），所以模型无源可引。
- 评测：**没有任何 recall@k / MRR / nDCG**。`smoke_test.py:66-76` 只断言群聊/私聊可见性。

### 3.2 用户画像：存在、在用，但不是「个性化系统」

- 字段：昵称 / 偏好 / 重要日期 / 备注（`knowledge/profile.py:17-24`）
- 抽取：每条回复后 daemon 线程调一次 LLM，`remember=true` 才写（`channel/router.py:336-350`、`knowledge/harvest.py:38-59`）
- 注入：**每轮无条件注入** system（`channel/prompts.py:98-104`），不受记忆门控影响
- 问题：
  - `upsert_preference` 全仓无调用方（`profile.py:76`）
  - 画像**不参与召回排序**、不被任何工具读取 —— 只影响「怎么说」，不影响「查什么」
  - 无去重/冲突/过期；`notes` 只 append 且限 20 条
  - 全局每轮注入 → 与「按需检索」相比是固定 token 成本

### 3.3 缺口清单

| 缺什么 | 性质 | 人日 | 面试价值 |
|---|---|---|---|
| 检索评测集（60–100 query）+ recall@5 / MRR 脚本 | 评测 | 2 | **最高** |
| 混合检索：SQLite FTS5 + 向量 + RRF 融合 | 工程 | 3 | 高 |
| rerank（bge-reranker 小模型，或 LLM 打分 top-20） | 算法 | 3 | 高 |
| query 改写 / 多查询 / HyDE | 算法 | 2 | 中高 |
| 引用标注 `[n]` + 「无来源则拒答」硬约束 | 工程 | 2 | 高 |
| chunk 元数据补 source/time/section + 过滤下推 | 工程 | 1.5 | 中 |
| 画像参与召回（偏好 → 过滤/加权）+ 写入冲突消解 | 算法 | 2 | 中高 |
| ANN（sqlite-vec / hnswlib） | 工程 | 3 | 低（数据量小，收益低） |

---

## 4. 你已有的算法资产（别重复造）

| 已有 | 说明 | 在求职里的价值 |
|---|---|---|
| ReAct 循环 | `policies/react.py` | 基线，人人都有 |
| Plan-and-Execute + 计划 DAG | EGAA：`algorithms/types.py` `PlanNode` | 中高 |
| 证据槽 + 三值前置条件 | `VALID/INVALID/UNKNOWN/SUPERSEDED`，`algorithms/evidence.py` | **高**，少见 |
| 确定性决策器（不靠模型重规划） | `algorithms/controller.py:114-265` | **高** |
| 失效传播 / 局部修复 | `invalidation.py`、`repair.py` | 高 |
| 幂等 + 账本 + UNKNOWN 语义 | `harness/runtime.py`、`store.py` | **很高**，这是差异化 |
| 故障注入矩阵 | `tests/harness/test_fault_matrix.py` | 很高 |
| 自建 benchmark + 统计区间 | `evals/statebench/v3`，288 次，bootstrap CI | **最高**，这是你最硬的资产 |
| 沙箱（AST / 子进程） | `harness/sandbox/` | 中 |
| 技能契约 + 插件版本冻结 | `harness/registry.py` | 中 |

**判断：你缺的不是「更多 agent 算法」，而是把上面这些变成「看得见 + 量得出」的闭环。**

---

## 5. 还需要补的 Agent 算法（按 ROI 排序）

### 第一梯队（做，能显著提升项目说服力）

1. **结构化状态压缩（state summarization）**
   不是新算法，是把「自由文本摘要」升级成「带 schema 的状态机」：goal / constraints / decisions / artifacts / open_items，每项带来源 step。对比实验：摘要 token 降幅 vs 关键约束保留率。

2. **Reflexion-lite：失败经验记忆 + 召回**
   失败 Run 结束后写一条「教训」（条件 → 错误 → 正确做法），进向量库；下次同类任务先召回。**这个能直接接你的 StateBench**：用同一套 48 题跑「有/无反思记忆」，报成功率差与 CI。这是把「记忆」和「评测」打通的最强闭环，也是简历上最亮的一条。

3. **混合检索 + rerank**
   FTS5（BM25）+ 向量 + RRF，再叠一个 rerank。产出 recall@5 / MRR / P95 延迟三张表。

4. **引用溯源与拒答**
   检索结果带 `[n]` 与 source，prompt 硬约束「无来源必须说不知道」。这是 RAG 岗必问的幻觉治理。

### 第二梯队（有余力再做）

5. **工具检索（Tool RAG）**：工具数 > 20 时按 query 语义选工具子集。你已有 `harness/registry.py`，改造成本低。
6. **成本感知路由**：简单任务 → ReAct（便宜快），复杂/不可逆 → EGAA（贵但稳）。你已经有 802 vs 5131 token/成功任务的数据，这个路由**有实验依据**，不是拍脑袋。
7. **结构化输出 + 校验重试**：所有 LLM 出 JSON 的地方（计划、harvest、synthesis）统一 schema + 失败重试 + 降级。
8. **不确定性校准（ask vs act）**：已有 `UNKNOWN` 语义，扩展到「信息不足时先问一句」而不是硬做。
9. **子任务并行**：`tools/task.py` 有子 agent，但没有并行 + 结果汇总。

### 不要做（明确劝退）

- **自训 embedding / 自训小模型**：求职项目里性价比极低，面试官也只看你懂不懂评测。
- **HNSW/faiss**：你的数据量级全表扫就够了，做了也讲不出收益。
- **多 Agent 花架子**（角色扮演式协作）：容易被追问出空壳。
- **继续扩 QQ 人设/生活助手功能**：与 agent 岗相关性低，摊薄叙事。
- **重写成 React + 完整 SPA**：除非你投全栈岗。Agent 岗要的是「能点的 trace 查看器」，不是设计系统。

---

## 6. 三阶段实施规划

### P0：可演示闭环（约 1 周，最高优先级）

目标：**跑一条任务，浏览器里能看到它每一步在干什么，含 token 与工具参数。**

| 任务 | 改动点 | 验收 |
|---|---|---|
| 统一 Trace Schema | 新增 `agent/observability/trace_writer.py`；`runs/{run_id}/trace.jsonl`，每行 `{step, ts, kind, reason_codes, tool, args_digest, result_digest, tokens, latency_ms, messages_digest}` | ReAct 与 EGAA 两条路径都产出 trace.jsonl |
| 打通 ReAct 决策落盘 | `core/loop.py:105` 保留 `EngineResult`，交给 writer | ReAct 的 decisions 不再丢失 |
| usage 归因 | `observability/usage.py` 加 `run_id, phase` 列 | 能按 run 汇总 token |
| 后端只读 API | `admin/server.py` 加 `GET /api/runs`、`/api/runs/{id}`、`/api/runs/{id}/trace`、`SSE /api/runs/{id}/stream` | curl 能拿到 8 步时间线 |
| 前端 Run Inspector | `dashboard.html` 新增 tab：左侧步骤列表、右侧 step 详情、顶部 token/耗时/状态徽章 | 点开一条 run 能逐 step 展开 |
| 安全 | owner 校验、secret 必填、默认 bind `127.0.0.1` | 无 secret 启动即报错 |
| 修 bug | ECharts resize + try/catch + CDN 本地化 | 图表必现，写操作失败有提示 |

**Demo 脚本（3 分钟）**：发一条「整理项目资料 + 建提醒」→ 打开 `/dash#runs` → 点最新 run → 演示：① 第 2 步「发现上线窗口变更 → OBSERVE」② 第 5 步「工具参数 + 返回摘要」③ 第 7 步「UNKNOWN 状态，未重放不可逆动作」④ 顶部 token 成本。

### P1：上下文与记忆深度（约 2 周）

- token 真实计数 + 预算分层
- 压缩 v2：结构化状态 + schema 校验 + 不可压缩槽位 + 分段 map-reduce
- 压缩评测：20 条长会话，指标 `constraint_retention` / `fact_recall` / `token_reduction`
- 记忆统一：`memory.py` 合并进 `knowledge/store`（scope 落盘、向量召回、冲突保留较新、衰减）
- **验收产出**：README 一张表 —— 压缩前后 token、约束保留率、事实召回率

### P2：RAG 深度与量化（约 2 周）

- 混合检索（FTS5 + 向量 + RRF）+ rerank
- 引用标注 + 拒答约束
- 检索评测集 60 query，产出 recall@5 / MRR / 延迟对比表（pure-vector vs hybrid vs hybrid+rerank）
- **验收产出**：README 一张对比图 + 一段「为什么混合检索在这里有效」

### P3：差异化闭环（可选，约 1 周）

- Reflexion-lite + StateBench A/B（有/无反思记忆）
- 计划图 DAG 可视化（复用 trace）
- 成本感知路由（用已有 token 数据做依据）

---

## 7. 简历与面试包装

### 7.1 一句话定位

> 一个为「状态会变的多步任务」设计的 Agent 运行时：证据槽 + 三值前置条件 + 幂等账本，崩溃后能区分「没做」和「不确定做没做」；自建 StateBench v3（288 次）与故障注入矩阵验证。

### 7.2 三条 bullet（建议）

1. 设计并实现证据感知的多步 Agent 运行时，用「计划 DAG + 证据版本 + 三值前置条件」把过期写入从 14 次降到 4 次（同 benchmark，p<0.05）。
2. 自建 StateBench v3 评测（48 题 × 3 策略 × 2 次）与 bootstrap 置信区间流程，定位出 EGAA 的真实瓶颈是计划表达力而非刷新频率，据此否决了「增加刷新次数」的优化方向。
3. 实现上下文压缩与分层记忆：结构化状态摘要 + 约束保留率评测，压缩后 token 下降 X% 而关键约束保留率 Y%。

### 7.3 面试必须准备的三个「追问防御」

| 会被问 | 现在的答案 | 补完之后 |
|---|---|---|
| 为什么 EGAA 成功率 58/96 还不如 ReAct 80/96？ | 「成本低 6.4 倍」——弱 | 「按成本路由：简单任务走 ReAct，不可逆写走 EGAA；单任务分摊 802 vs 5131 token」+ 路由后的混合指标 |
| 压缩会不会丢关键信息？ | 没有数据 —— 致命 | constraint_retention / fact_recall 表 + 结构化不可压缩槽位 |
| 检索效果怎么证明？ | 没有量化 —— 致命 | recall@5 / MRR 对比表 + 引用溯源 |

### 7.4 主动说的短板（显示判断力）

- 无 ANN，数据量到 10 万块需要换索引
- 检索评测集是自建、样本量小，不是第三方基准
- 单机 SQLite，没做多租户隔离下的并发压测

---

## 8. 优先级总表（如果只有两周）

| 顺序 | 事项 | 人日 | 理由 |
|---|---|---|---|
| 1 | Trace Schema + 落盘 | 3 | 一切可视化的前提 |
| 2 | Run Inspector 前端 | 4 | 面试时的「唯一 3 分钟」 |
| 3 | token 归因 + 压缩前后对比 | 3 | 把压缩从「有代码」变成「有数据」 |
| 4 | 检索评测集 + recall@5 | 2 | 把 RAG 从「有链路」变成「有指标」 |
| 5 | 混合检索 + rerank | 3 | 指标提升的最直接来源 |
| — | 合计 | ~15 人日 | 正好两周 |

**一句话：先把「过程」记下来并展示出来，再把「压缩」和「检索」各自补一张量化表。功能不要再加了。**

---

## 9. P0 落地记录（2026-11-27）

### 9.1 改了什么

| 文件 | 改动 |
|---|---|
| `agent/observability/trace_store.py`（新） | trace 写入器 + 读侧（列表/详情/SSE 增量）。JSONL，一条 trace 一个文件 |
| `agent/engine/runner.py` | 每一步 emit `step.start / model.step / decision / tool.start / tool.end`；EGAA 额外 emit `plan.snapshot`；统一 `run.finish` |
| `agent/core/llm.py` | 每次 API 返回的 usage 归到当前 step |
| `agent/core/loop.py` | 新增 `trace_channel`：CLI 显式开启，评测/单测默认不落文件 |
| `agent/main.py` | Coding CLI 传 `trace_channel="cli"` |
| `agent/admin/server.py` | 新增 `GET /api/traces`、`/api/traces/{id}`、`/api/traces/{id}/stream`(SSE)；运维面加 `require_operator` |
| `agent/admin/auth.py` | 删掉「无 secret 回退 API_KEY / 硬编码串」；新增 `is_operator`、`validate_secret` |
| `agent/admin/__main__.py`（新） | `python -m agent.admin` 本机签 admin 链接 |
| `agent/admin/static/dashboard.html` | 新增「运行」页签（列表 + 按轮次时间线 + 实时 SSE + token/上下文峰值），修 ECharts 0 宽与写操作静默失败 |
| `agent/config.py` | `ADMIN_BIND` 默认改为 `127.0.0.1` |
| `scripts/seed_demo_traces.py`（新） | 离线造两条轨迹，不调模型不连 QQ |
| `tests/observability/test_trace.py`（新） | 6 条用例：事件序列、工具结果、ReAct 决策不丢、EGAA 计划快照、嵌套深度、缺失 trace |

### 9.2 怎么跑

```bash
pip install fastapi uvicorn itsdangerous      # 已写进 requirements.txt
python scripts/seed_demo_traces.py            # 造两条演示轨迹（可选）
python -m agent.admin                         # 打印 admin 链接
python -m agent                               # 或只起控制台：QQ_ADMIN_PORT=8787
# 打开 http://127.0.0.1:8787/dash →「运行」
```

`.env` 需要 `QQ_ADMIN_PORT`（>0）与 `QQ_ADMIN_SECRET`；两者缺一，控制台不启动或拒绝签会话。

### 9.3 已验证 / 未验证

**已验证**

- `python -m unittest tests.observability.test_trace` 6/6 通过
- 事件序列真实落盘：`run.start → (step.start → model.step → decision → tool.start → tool.end)×N → run.finish`
- ReAct 的 decisions 不再丢（此前 `core/loop.py` 直接丢弃）
- `context_chars` 随工具结果增长（演示轨迹：271 → 5848 → 6054），压缩效果可被观察
- 单测/评测不再污染真实 runtime（无 Run 且未显式给 channel 时不写文件）

**未验证**

- FastAPI 路由未在真实进程里跑过：当前沙箱到 PyPI 的 pip 下载被阻断，`fastapi/uvicorn` 装不上。
  `agent/admin/server.py` 只做了 `py_compile` 与导入路径检查；`/api/traces*` 的响应体由已通过单测的
  `trace_store.list_traces / read_trace` 直接产生，路由层只是包装。
  你在本机装完依赖后，第一件事应是 `curl -s localhost:8787/api/traces -H "Cookie: ..."` 验一次。

### 9.4 P1 入口

按第 6 节：token 真实计数与预算分层 → 压缩 v2（结构化状态 + schema 校验）→ 压缩前后对比表。
现在的 `model.step.context_chars` 已经提供了「压缩是否生效」的观测点，P1 只需补 token 口径与质量指标。

---

## 10. P1 / P2 落地记录（2026-11-27）

### 10.1 P1：上下文压缩量化

**新增**

- `agent/compaction/tokens.py`：优先 tiktoken，缺失时用 CJK/ASCII 分开估；provider 返回真实
  `prompt_tokens` 时用 EWMA 在线校准比例（`llm.py` 每轮调用 `calibrate`）。
- `agent/compaction/state.py`：`CompressionState{goal, constraints, decisions, artifacts, open_items, facts}`
  规则抽取（离线可用）+ `extract_state_llm` 的 JSON schema 校验重试。
  `constraints` 是**不可压缩槽位**，只从用户消息取、按原话保留。
- `compactor.compact_structured`：约束原样保留 + 状态字段 + 最近 5 条原文；
  压缩发生时 emit `compact` 轨迹事件，前端「对话/运行」页签能看到降幅。
- `evals/compaction/`：6 条长对话，约束与关键事实放在中段。

**结果**（`python -m evals.compaction.evaluate`）

| 组合 | 压缩前 token | 压缩后 token | token 降幅 | 约束保留率 | 事实召回率 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `baseline` | 10644 | 10644 | 0.0% | 100.0% | 100.0% |
| `legacy/naive` | 10644 | 2724 | 74.4% | 20.0% | 25.0% |
| `structured/naive` | 10644 | 6169 | 42.0% | **100.0%** | 75.0% |
| `legacy/empty` | 10644 | 553 | 94.8% | 0.0% | 0.0% |
| `structured/empty` | 10644 | 4104 | 61.4% | **100.0%** | 75.0% |

一句话：**多花约 1.5 倍 token，换 100% 的约束保留**；即使摘要模型完全失效，
结构化路径也不会丢用户约束。完整报告见 `docs/evaluation/compaction.md`。

### 10.2 P2：混合检索

**新增**

- `agent/knowledge/hybrid.py`：FTS5 `trigram` 索引（中文无需分词）、RRF 融合、字面 rerank。
  短于 3 字的查询（「回滚」）trigram 匹配不到，自动退化成子串扫描。
- `KnowledgeStore.recall`：`QQ_RETRIEVAL=vector|hybrid|hybrid_rerank`，默认 `hybrid`；
  可见性/kind/归档过滤在融合前生效，RRF 分数不再套余弦阈值。
- `evals/retrieval/`：24 篇合成语料 + 16 条查询（8 关键词 / 8 改写）。

**结果**（`python -m evals.retrieval.evaluate`）

| 模式 / 类型 | recall@5 | MRR@10 |
| --- | ---: | ---: |
| `vector/keyword` | 87.5% | 0.312 |
| `hybrid/keyword` | **100.0%** | 0.354 |
| `vector/paraphrase` | 0.0% | 0.000 |
| `hybrid/paraphrase` | 12.5% | 0.025 |
| `hybrid_rerank/paraphrase` | **25.0%** | **0.250** |

关键词组从 87.5% 提到 100%；rerank 主要提升排序质量（paraphrase MRR 0.025 → 0.250）。
改写组整体偏低，因为离线只有哈希嵌入，没有语义模型——这一点写在报告里，不粉饰。

### 10.3 网页通道

- `agent/channel/turn.py`：`open_turn` / `execute_turn` 把「开 Run → 冻结 Policy → Engine → 收口」
  抽成通道无关的一步；QQ 与 Web 共用，两条入口不会分叉出第二套运行时。
- `agent/channel/web.py`：会话历史复用 `SESSIONS`，工具沿用 QQ 白名单去掉两个必须 OneBot 发送的；
  一轮在后台线程跑，`runtime.activate(run)` 把 Run 绑进该线程的 contextvar。
- `POST /api/chat` 立刻返回 `run_id`，前端订阅已有的 `/api/traces/{id}/stream` 渲染每一步；
  `run.finish` 现在带完整 `reply`，`GET /api/chat/{run_id}` 做轮询兜底。
- 控制台新增「对话」页签：左聊天右轨迹，桌面双栏、手机可切换。

### 10.4 全量测试

`tests/` 共 **154** 个用例全部通过（engine / harness / algorithm / application / channel /
architecture / observability / compaction / retrieval / statebench）。

---

## 11. AgentBench v1 + Task State Memory（2026-11-27 续）

目标从「证明代码能跑」换成「证明算法有贡献」。先建评测，再写算法。

### 11.1 AgentBench v1

- `evals/agentbench/dataset.py`：60 条多轮任务，六类各 10（add / update / scope /
  correction / constraint / distractor）。`freeze()` 写盘并记 sha256，`load()` 校验；
  改数据必须重新 freeze，评测不会读到未冻结版本。
- `evals/agentbench/policies.py`：五个策略**共用同一个规则抽取器**，差异只在状态管理：
  `full_history` / `vector_memory` / `hybrid_memory` / `structured` / `state_engine`。
- `evals/agentbench/metrics.py`：fact_accuracy / constraint_satisfaction /
  conflict_resolution / memory_precision / task_completion / context_tokens。
  冲突消解按「旧值是否以非法身份复活」判定，允许旧值在新状态中以另一作用域合法存在。
- `evals/agentbench/inspect.py`：逐条列失败样本，不只报平均分。

结果（`python -m evals.agentbench.evaluate`）：

| 策略 | 事实 | 约束 | 冲突 | 精确 | 完成 | token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| full_history | 83.3% | 100% | 100% | 83.3% | 83.3% | 21 |
| vector_memory | 59.2% | 100% | 76.7% | 63.3% | 55.0% | 18 |
| hybrid_memory | 59.2% | 100% | 76.7% | 63.3% | 55.0% | 18 |
| structured | 91.7% | 100% | 100% | 91.7% | 83.3% | 14 |
| **state_engine** | **100%** | **100%** | **100%** | **100%** | **100%** | 23 |

**必须诚实的一点**：在这批短任务上 state_engine 的 token 是 23，比 full_history 的 21
还多一点。它换来的是完成率 100% vs 83.3%。**token 优势要等更长的任务与预算压缩
（Task-aware Compaction）才体现**，不能在这里宣称「更省」。

### 11.2 Task State Memory Engine

`agent/memory/state_engine.py`：

- 四层：Working（目标）/ Episodic（原始事件）/ Semantic（带 scope 的事实）/ Constraint（带极性）。
- 合并逻辑与抽取解耦：抽取是规则实现（`extract_claims`，可按小句抽多实体、
  做省略指代继承），合并是这个模块的真正算法。
- 三条关键规则：
  1. 同 `key@scope` 不同值 → 覆盖，旧值进 `superseded` 并记原因；
  2. **默认作用域被更具体作用域挤压时提升为 `production`**，而不是判成冲突
     （「数据库」→「生产库」的拆分）；
  3. 负向约束累积、正向约束替换，约束永不参与覆盖。
- `render(budget_tokens)`：约束优先，超预算从最旧事实开始丢，约束永不丢。

接入：`agent/memory/session_state.py` 按会话维护状态机，QQ 与 Web 在组装 system 前
ingest 本轮并渲染「当前任务状态」，`QQ_STATE_MEMORY=0` 可关。

### 11.3 这一轮没做的（按原计划排序）

1. Adaptive Retrieval（查询意图路由 / 检索预算 / 置信度降级）
2. Task-aware Context Optimizer（重要性评分 + 背包式预算选择）
3. Planning & Tool Selection + 失败恢复诊断
4. AgentBench 扩到 300 条、加真实模型组与消融

`tests/` 现在共 **184** 个用例通过，其中 agentbench 30 个。

---

## 12. Adaptive Retrieval（第 3 项，2026-11-27 续）

### 12.1 做了什么

- `agent/knowledge/adaptive.py`：
  - `classify_query` 规则判意图（exact_fact / semantic / constraint / history / default）；
  - `strategy_for` 意图 → 通道组合 + 候选池 + top-k；
  - 置信度 = 两路是否一致（0.6）+ 头部分数间距（0.4）；
  - **降级**：置信度低于 0.45 且只开了一路时，补上另一路重新融合。
- `KnowledgeStore._recall_adaptive`：可见性/kind/归档过滤后走路由，`QQ_RETRIEVAL=adaptive`。
- 评测升级：V1 数据集冻结为 `dataset_v1.py` 并**重跑复现**（43.8/56.2/62.5、MRR
  0.156/0.190/0.302 与旧结果一致）；V2 扩到 36 条查询、五种意图。

### 12.2 结果（V2，36 查询）

| 模式 | 召回率 | MRR | nDCG | 浪费率 | 条数 | token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| vector | 59.7% | 0.639 | 0.582 | 17.1% | 1.5 | 25 |
| hybrid | 77.8% | 0.750 | 0.715 | 72.8% | 5.0 | 82 |
| hybrid_rerank | 79.2% | 0.818 | 0.754 | 72.2% | 5.0 | 82 |
| adaptive | 76.4% | 0.785 | 0.728 | **68.9%** | 4.4 | **71** |

按 query 配对的 bootstrap（2000 次，adaptive − hybrid_rerank）：

| 指标 | 差值 | 95% 区间 |
| --- | ---: | --- |
| 集合召回率 | −2.8 pt | [−6.9, +0.0] |
| nDCG@10 | −2.6 pt | [−6.4, +0.0] |
| 浪费率 | −3.3 pt | [−5.5, −0.9] |
| 上下文 token | −11 | [−15, −7] |

**结论要克制**：召回区间上界是 0，不能宣称召回提升；能站住的是
「召回没有统计上可分辨的下降，同时无关内容少 3.3 个点、token 少 13%」。

### 12.3 过程中修掉的三个评测坑

1. **窗口不公平**：各模式返回条数不同，浪费率不可比 → 统一只看前 5 条并报告平均条数。
2. **召回率口径错**：用「命中一次」当召回，会惩罚「少返回」的系统 →
   改成集合召回（检索到的相关文档 / 全部相关文档）。
3. **样本太小**：8 条改写查询里差 1 条就是 12.5 个百分点 → 扩到 16 条，并加配对 bootstrap。

### 12.4 还没做

- Context Optimizer（第 4 项）、Planning & Tool Selection 与失败恢复（第 5 项）。
- AgentBench 扩到 300 条、真实模型组、模块消融。

---

## 13. Task-aware Context Optimizer（第 4 项，2026-11-27 续）

### 13.1 做了什么

- `agent/compaction/optimizer.py`：
  - 把 messages 切成**块**，assistant(tool_calls) 与其 tool 结果绑成一组，不切开；
  - 打分 `priority = 0.55*relevance + 0.30*importance + 0.15*recency`，
    密度 `priority / tokens**0.6` 只做同分排序；
  - 低于最高分 50% 的块直接不选——**预算当上限，不当目标**；
  - 工具结果、带时间戳/键值对/失败记录的内容加权。
- `compactor.compact_optimized`：状态块先占 40% 预算，其余按优先级选；
  用户最新一句强制保留。`QQ_COMPACT_MODE=optimizer` 启用。
- `CompressionState.render(budget_tokens=...)`：约束永不裁剪，其余按预算裁。
- `state.extract_facts` 补了「观测记录/已核对/结论：」这类通用信号，
  否则第 4 个 probe 永远进不了事实槽位。

### 13.2 结果（6 条长对话，固定预算）

不压缩基线 3490 token。

| 预算 | 方案 | 压缩后 token | 约束 | 事实 | answerable |
| ---: | --- | ---: | ---: | ---: | ---: |
| 400 | structured | 1039 | 100% | 100% | 100% |
| 400 | optimizer | 366 | 100% | 25% | 0% |
| 700 | structured | 1039 | 100% | 100% | 100% |
| 700 | **optimizer** | **651** | 100% | 100% | **100%** |
| 1000 / 1600 | optimizer | 651 | 100% | 100% | 100% |

**结论**：

- 同保留率下 **少约 37% token**（651 vs 1039）；
- **structured 不看预算**，四个预算下都是 1039，预算 400 时超 2.6 倍；
- 预算极紧（400）时 optimizer 先保约束、放弃部分事实——有意的取舍。

### 13.3 过程中发现并修掉的问题

1. 基线取错：用 `prepare()` 的输出当「不压缩」基线，会把 micro 的压缩也算进基线
   （10644→1774 的假象）。改成原始 messages。
2. 预算设成 3200 时四个方案都不触发，表格全等——预算必须落在 `micro` 之后。
3. 纯密度贪心会让「便宜但无关」的短句挤掉高价值工具结果 →
   改成优先级优先、密度同分；回归用例留在 `test_optimizer.py`。
4. 权重把 recency 定成 0.25 时，预算给多少就塞多少（1600 时用 1546）→
   recency 降为 0.15 的 tiebreak，并加 50% 优先级下限。

### 13.4 还没做

- Planning & Tool Selection 与失败恢复诊断（第 5 项）。
- 权重消融、真实摘要模型对照、AgentBench 扩到 300 条。

---

## 14. Planning & Tool Selection + 失败恢复（第 5 项，2026-11-27 续）

### 14.1 做了什么

- `agent/tools/routing.py`：
  - `ToolSpec`（effects / requires / cost / risk / irreversible）；
  - `ToolRouter.select`：`0.55*覆盖 + 0.20*前置满足 − 0.10*成本 − 0.10*风险 − 0.05*失败次数`；
  - 前置不满足时做**一跳前瞻**（先补前置，而不是硬调）；
  - `classify_failure`：timeout / precondition / error / empty → retry / prerequisite /
    alternative / stop；**不可逆 + timeout → stop**。
- `evals/toolbench`：30 条冻结任务（sha256 校验），五种策略，小世界执行器。

### 14.2 结果（30 条冻结任务）

| 策略 | 成功率 | 平均调用 | 失败调用 | 不可逆重试 | 每成功任务成本 |
| --- | ---: | ---: | ---: | ---: | ---: |
| naive_retry | 40.0% | 3.80 | 3.20 | **6** | 4.00 |
| fixed_route | 80.0% | 1.40 | 0.80 | 0 | 1.88 |
| cost_aware | 80.0% | 1.00 | 0.40 | 0 | 1.88 |
| **state_aware** | **100%** | 1.40 | 0.40 | **0** | 2.10 |

- 两个基线都死在 `prerequisite`：没有前瞻，只会硬调然后失败。
- `naive_retry` 对不可逆超时也重试，6 条任务全部触发不安全重放。
- `state_aware` 用约 12% 的额外成本，换来 20 个百分点的成功率，且不安全重试为 0。

### 14.3 同一轮补上的消融（AgentBench）

关掉状态引擎的一条规则，看各规则贡献：

| 变体 | 事实 | 约束 | 冲突 | 完成 |
| --- | ---: | ---: | ---: | ---: |
| state_engine | 100% | 100% | 100% | 100% |
| ablate_scope | 91.7% | 100% | 100% | 83.3% |
| ablate_supersede | 58.3% | 100% | 53.3% | 50.0% |
| ablate_constraint | 100% | 83.3% | 100% | 83.3% |

覆盖（supersede）贡献最大，其次是作用域提升与约束记忆——这正是原计划里假设的三条。

### 14.4 五项完成度与诚实缺口

| 项 | 状态 | 证据 |
| --- | --- | --- |
| AgentBench v1 | 完成 | 60 条冻结 + 5 基线 + 消融 + 原始行 |
| Task State Memory | 完成 | 60 条上 100% 完成率，接入 QQ/Web |
| Adaptive Retrieval | 完成 | 36 查询，浪费率 −3.3pt、token −11，召回区间含 0 |
| Context Optimizer | 完成 | 700 预算下同保留率少 37% token |
| Tool Selection + Recovery | 完成 | 30 条冻结，100% 成功、0 不安全重试 |

缺口（必须写清楚）：

1. 全部是**合成数据 + 规则实现**，没有真实模型组，也没有人工标注任务。
2. 规则抽取器与数据模板同源，存在循环论证风险。
3. Retrieval v2 已补 sha256 冻结（`evals/retrieval/dataset/frozen_v2.json`）；V1 基线靠
   版本化模块 `dataset_v1.py` 复现——它不参与调参，因此不需要再冻结一次。
4. 权重（压缩 0.55/0.30/0.15、工具 0.55/0.20/0.10/0.10/0.05）没有做敏感性分析。
5. 规模小：60 / 36 / 30 条，都远低于原计划的 300 条。
