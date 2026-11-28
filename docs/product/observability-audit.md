# 可观测性审计（第一轮，只审计与设计）

> 基线：`dev` @ `eb4352f`，284 个测试通过，工作区干净。
> 本文只描述**仓库里真实存在**的数据与接口；不存在的一律标 `NOT_RECORDED`。

---

## 0. 一句话结论

> **R2 已完成**：TaskState 持久化（`harness/obs/state/*.jsonl` + `events/*.jsonl`）、
> 查询层（`agent/state/query.py`）、九个只读 API + SSE（含 `Last-Event-ID`）、
> vault `content_sha256`、`evidence.read/stale/refreshed` 事件。
> 前端（R3）尚未开始；FastAPI 路由仍未在真实进程验证。

展示能力的地基是有的（Trace JSONL、Intent 账本、TaskState、Vault），但有三处硬缺口：

1. **TaskState 与其版本历史只在内存里**（`agent/state/store.py`，`_states` / `_history` / `_events` 都是进程内 list，有 50/2000 条上限），**重启即丢**；
2. **证据链没有任何事件**：全仓没有 `evidence.read/stale/refreshed` 的 emit，EGAA 的证据槽只活在内存；
3. **事件分成两条不相交的流**：trace JSONL 与 `TaskStateStore._events`，没有统一 `run_id` 关联。

所以第一版 State Inspector / Evidence Inspector **如果现在就写前端，只能伪造数据**。
必须先补记录层与查询层，再谈 UI。

---

## 1. 真实数据源清单

| 数据源 | 路径 / 模块 | 是否持久化 | 关联键 | 可信度 |
| --- | --- | --- | --- | --- |
| Harness Run + Intent 账本 | `harness/runs/{run_id}.json` | ✅ 原子写 | `run_id` | 高（执行真相） |
| 会话通知 | `harness/sessions/{key}.json` | ✅ | `session_key` | 高 |
| Trace | `harness/traces/{trace_id}.jsonl` | ✅ 追加写 | `trace_id`（通道内 = `run_id`） | 高 |
| EGAA 决策 sidecar | `harness/decisions/{run_id}.json` | ✅ | `run_id` | 中（只在 EGAA QQ 路径写） |
| TaskState + 历史 + 事件 | `agent/state/store.py` 内存 | ❌ **进程内** | `task_id` | 高但易失 |
| 长期记忆 | `memory/{scope}/memories.jsonl` | ✅ | `scope` | 中 |
| Vault 文件与块 | `vault.db`（`vault_files` / chunks） | ✅ | `path` | 中（**无内容哈希**） |
| Token 用量 | `usage.db` | ✅ | **无 run_id** | 低（无法归因） |
| 评测结果 | `evals/*/results.json` + 冻结集 | ✅ | 任务 id | 高 |

**Intent 记录字段**（`harness/store.py:72`）：`intent_id / run_id / skill / version / args_hash / idempotency_key / status / effect_class / recovery / started_at / finished_at / result_digest(≤240) / error / usage`。

注意：**没有** `operation_id` 字段（用 `intent_id` 充当）、**没有** `receipt_verified`、**没有** `residual_race`。

---

## 2. 现有 API（`agent/admin/server.py`）

| 方法 路径 | 返回 | 权限 |
| --- | --- | --- |
| `GET /health` | ok | 公开 |
| `GET /metrics` | 记忆/向量/发送/harness 计数 | operator |
| `GET /plugins`、`POST /plugins/{name}/reload` | 插件 | operator |
| `GET /harness/runs`、`/harness/runs/{id}` | Run 列表 / 详情（含 intents + decisions） | operator |
| `GET /api/traces`、`/api/traces/{id}`、`/api/traces/{id}/stream` | trace 列表 / 详情 / **SSE** | operator |
| `POST /api/chat`、`GET /api/chat/history`、`POST /api/chat/reset`、`GET /api/chat/{run_id}` | 网页聊天 | operator |
| `GET /api/me`、`/api/magic/issue` | 身份 / 续签 | owner |
| `GET /dash` | 控制台单页 | — |

**没有** `/api/runs`、`/state`、`/state/history`、`/state/diff`、`/evidence`、`/plans`、`/intents`、`/events`。
现有 SSE 只推 trace 记录，且 trace 与 state 事件不同源。

---

## 3. 已经存在的状态变化记录

| 变化 | 现在记录在哪 | 事件类型 |
| --- | --- | --- |
| 状态被提交 | `TaskStateStore._events`（内存） | `state.updated` |
| CAS 冲突 | 同上 | `state.conflict` |
| 计划创建 | trace | `plan.created`（Orchestrator 路径） |
| 计划失效 | trace | `plan.invalidated`（含 `fact_changed:...` 原因） |
| EGAA 初始计划 | trace | `plan.snapshot`（仅开局一次） |
| 压缩发生 | trace | `compact`（`tokens_before/after`） |
| 工具被选 | trace | `tool.selected`（`reason/risk/irreversible/executed`） |
| 恢复决策 | trace | `recovery.selected`（`action/kind`） |
| 工具执行 | trace | `tool.start` / `tool.end`（含 `result_preview`、`intent`） |
| 编排阶段 | trace | `stage.start` / `stage.end` |
| 运行开始/结束 | trace | `run.start` / `run.finish` / `run.error` |

---

## 4. 缺失的状态变化事件（`NOT_RECORDED`）

| 需要展示 | 现状 | 影响 |
| --- | --- | --- |
| `EVIDENCE_READ` | ❌ 无 emit | Evidence Inspector 无法建立「读了什么」 |
| `EVIDENCE_STALE` / `EVIDENCE_REFRESHED` | ❌ 无 emit | 无法展示「为什么重读」 |
| 来源内容哈希 | ❌ `vault_files` 只有 `mtime/tags` | 无法证明两次读取的是不同修订 |
| `INTENT_STARTED` 独立事件 | ⚠️ 只有账本字段 `started_at` | 时间线要靠轮询账本补齐 |
| `RECEIPT_VERIFIED` | ❌ 无字段 | 无法区分「成功」与「收到回执」 |
| `residual_race` | ❌ 只在文档里 | 账本无法展示 |
| `TASK_STATE_UPDATED` 进 trace | ❌ 只进内存 list | 时间线缺最关键一环 |
| 计划节点状态流转 | ❌ 只有开局 `plan.snapshot` | DAG 只能画初始图，画不出 `DONE/INVALIDATED` |
| TaskState 跨重启历史 | ❌ 内存 | **State Inspector 直接不可用** |
| `run_id ↔ task_id` 关联 | ❌ 无字段 | 无法从 Run 跳 Task，反之亦然 |

---

## 5. 可复用的前端能力

`agent/admin/static/dashboard.html`（约 1500 行，单文件 Vue3 + CDN）已有：

- tab 切换框架、Toast、modal、移动端适配；
- 运行页：trace 时间线（model/decision/tool/plan/compact/recovery 分组、展开 args/result、实时 SSE 开关）；
- 对话页：左聊天右轨迹、EventSource 生命周期管理；
- 待办/知识/记忆/Vault 的读写面板。

可复用：SSE 连接管理、时间线分组渲染、JSON 折叠视图、状态徽章、响应式布局。
需重建：导航结构（现在是 6 个 tab 平铺，目标是左侧分区导航）、六个专属 Inspector 页。

---

## 6. 需要新增的后端能力（按优先级）

| 优先级 | 能力 | 说明 |
| --- | --- | --- |
| P0 | TaskState 持久化 | `events/{run_id}.jsonl` + `state/{task_id}.jsonl`（版本快照），启动可回放 |
| P0 | 统一事件 schema | 全部写一个 `AgentEvent` 流，带 `run_id / sequence / state_version / evidence_ids / plan_id / intent_id` |
| P0 | `GET /api/runs`、`/api/runs/{id}` | 以 Run 为中心的入口，关联 trace/task/intents |
| P0 | `GET /api/runs/{id}/intents` | 从账本映射，补 `operation_id`=intent_id、`receipt` 状态 |
| P0 | `GET /api/runs/{id}/state` + `/state/history` + `/state/diff` | 从持久化快照读；diff 由后端算 |
| P1 | Evidence 事件与索引 | 读取时 emit `evidence.read`（含 path、mtime、可选 sha256），失效时 emit `evidence.stale` |
| P1 | `GET /api/runs/{id}/plans` | 从 trace 的 `plan.*` + 节点流转重建 DAG |
| P1 | `GET /api/runs/{id}/events`（SSE） | `Last-Event-ID` 续传、服务端序号、去重 |
| P2 | Run Replay | 按事件序列逐步重建视图；只回放已记录事件，不重跑模型/工具 |

---

## 7. 数据关联与一致性风险

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| R1 双事件流 | trace 与 `state._events` 互不相关 | 统一写入一个 append-only 流，trace 保留为兼容视图 |
| R2 状态易失 | 重启后 State Inspector 空白 | P0 持久化；旧 run 标注 `NOT_RECORDED` 而不是编造 |
| R3 证据无 id | 无法把「读取」连到「计划节点」 | 引入 `evidence_id`，读取时生成并写入事件 |
| R4 UNKNOWN 语义 | 账本有 `status=unknown` 与 `recovery`，但无核验细节 | UI 只呈现后端字段，**不得**自行归为成功/失败 |
| R5 幂等键 ≠ 回执 | `idempotency_key` 只保证「同参数不重放」 | Ledger 明确区分「执行过」与「收到回执」 |
| R6 隐私 | trace 的 `args` / `result_preview` 可能含敏感内容 | 查询层统一脱敏；按 Run 隔离，禁止跨会话读取 |
| R7 前端推导 | 让前端从 JSONL 自行推状态 | 状态只由后端投影器给出，前端只渲染 |

---

## 8. 设计：Event Store → Projector → API → SSE → Frontend

```text
写入侧（现有 + 新增）
  engine / orchestrator / routing_executor / harness runtime
        │  AgentEvent(run_id, seq, type, task_state_version, evidence_ids, plan_id, intent_id, payload)
        ▼
  events/{run_id}.jsonl        ← 唯一追加流（新增）
  state/{task_id}.jsonl        ← 版本快照（新增）
  harness/runs/{run_id}.json   ← 账本（保留，作为执行真相）

读取侧
  Projector（后端）──► runs / state / history / diff / evidence / plans / intents
        │
        ├─► GET /api/runs/...
        └─► GET /api/runs/{id}/events (SSE, Last-Event-ID)

前端
  WhaleAgent Control Center（Overview / State / Evidence / Plans / Ledger / Trace / Replay）
  只渲染后端给的状态，不自行从事件推导业务状态
```

`Diff` 由后端计算（字段级 ADD/REMOVE/CHANGE + reason + 来源），不让前端比对 JSON。

---

## 9. 页面结构（与现有 tab 的关系）

| 页面 | 数据来源 | 现在能否做 |
| --- | --- | --- |
| Overview | `runs` + 账本计数 + task 版本 | 部分（缺 run↔task 关联） |
| State Inspector | `state` / `history` / `diff` | **P0 后** |
| Evidence Inspector | `evidence.*` 事件 | **P1 后** |
| Plan Inspector | `plan.*` 事件 | 部分（只有开局快照） |
| Execution Ledger | 账本 intents | 可以（需补 receipt/UNKNOWN 展示口径） |
| Trace Inspector | trace | 可以（现有运行页可复用） |
| Run Replay | 统一事件流 | **P0 后** |

---

## 10. 验收工作流映射（你的 15 步，按现状标注）

| # | 步骤 | 现在能否展示 |
| --- | --- | --- |
| 1 | 用户要求 SQLite | ✅ 账本 + trace |
| 2 | 生产改 PostgreSQL | ✅ state 事件（内存） |
| 3 | 测试继续 SQLite | ✅ 同上 |
| 4 | 更新 Task State | ⚠️ 仅内存，重启丢 |
| 5 | 查看 State Diff | ❌ 无接口 |
| 6 | 读取两份资料 | ⚠️ 只有工具调用，无 evidence 事件 |
| 7 | 资料发生修订 | ⚠️ vault 只有 mtime |
| 8 | 标记旧 Evidence Stale | ❌ 无事件 |
| 9 | 重新读取来源 | ❌ 无事件 |
| 10 | Plan 失效并重生成 | ✅ `plan.invalidated` + `plan.created` |
| 11 | 创建提醒 Intent | ✅ 账本 |
| 12 | 执行结果 UNKNOWN | ✅ 账本 `status=unknown` |
| 13 | 重启服务 | ✅ `recover_open_runs` 会把 STARTED 收成 UNKNOWN |
| 14 | 查看恢复结果 | ⚠️ 有结果，但无恢复事件 |
| 15 | 确认没有重复发送 | ✅ 账本 + 幂等键，可核对 |

15 步里 **现在能完整展示 6 步，部分 5 步，不能 4 步**。这正是第二轮要先补记录层的原因。

---

## 11. 分阶段计划

| 轮 | 内容 | Go/No-Go |
| --- | --- | --- |
| R1（本文） | 审计 + 设计 | 你确认数据缺口与优先级 |
| R2 | 持久化 + 统一事件 + 查询 API（不做 UI） | 重启后 state history 仍在；diff 正确；SSE 可续传 |
| R3 | 六个 Inspector 页面 + 左侧导航 | 页面只渲染后端状态，无前端推导 |
| R4 | README 重构 + 真实截图 | 截图来自真实 Run，标注 NOT_RECORDED 的项 |
| R5 | 15 步端到端验收 | 每步有日志、事件、截图；仍缺的明确写缺口 |

---

## 12. 本轮不做什么

- 不改任何前端与后端代码；
- 不改 README；
- 不动冻结评测数据；
- 不虚构任何 `NOT_RECORDED` 的状态。
