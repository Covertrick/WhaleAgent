# Dreaming Memory v1.0 — S0 审计与设计

> 基线：`dev` @ `bee8f00`，311 个测试通过，工作区干净。
> 本文只做审计与设计，**不改任何记忆数据与代码**。所有「现状」均来自仓库实际代码与运行时文件。
>
> **S1/S2 已落地（影子模式）**：`agent/memory/dreaming/` 提供 `transcript_events` 与 `notes` 两张新表，
> `python -m agent.memory.dreaming.backfill` 已把现有数据回填为 L0/L1；真实 runtime 结果：
> 1362 条 transcript、4 条 note（全部 `CANDIDATE + source_incomplete=1`），复跑幂等。
> 旧 `memory.py` / `knowledge/store.py` 的读写未改，`QQ_MEMORY_DREAMING=0` 默认关闭。
>
> **S3 已落地（确定性 Dreaming）**：`pipeline.py` 五阶段 + 版本发布/回滚 + 注入层，
> `scripts/dreaming_acceptance.py` 的 7 项断言全过（纠错、合并、隔离、注入预算、发布失败保旧、回滚）。
> L2 Wiki 与 LLM 参与的 Consolidate 尚未开始。

---

## 0. 结论摘要

1. **现有记忆是 5 条互不相通的路径**：`memory.py` 的 md 文件、`knowledge/store.py` 的 jsonl+向量、`profile.json`、`TaskState` 的事实槽、`SessionStore` 的对话历史。它们没有统一来源，也没有跨会话整理。
2. **没有知识表示层，也没有后台整理**：`synthesis.py` 只做「把若干记忆合成一张卡片」，没有 Wiki、没有跨笔记链接、没有晋升/降级机制。
3. **可复用的地基已经存在**：`TaskState` 有版本 + CAS + 来源；`trace_store` 有事件流；`vault` 有 `content_sha256`；`agent/state/query.py` 有查询层。Dreaming 应建在这些之上，而不是另造一套。

**核心约束**：TaskState 管「当前任务此刻是什么」，Dreaming 管「跨会话的长期认知」。两者不合并、不互相写。

---

## 1. 当前记忆系统审计

### 1.1 五条路径

| 路径 | 存储 | 写入时机 | 读取方式 | 去重 / 冲突 | 隔离 |
| --- | --- | --- | --- | --- | --- |
| `memory.py` 笔记 | `agent/.runtime/memory/*.md` + `MEMORY.md` 索引 | 每轮 `STOP` 时抽取（`react.py`） | 让模型从索引里挑编号；失败回退正则子串 | 规范化后**严格相等**才判重，冲突直接拒写 | **全局**（`scope` 未落盘） |
| `knowledge/store.py` | `memory/{private_uid\|group_gid}/memories.jsonl` | `remember()` / harvest / 卡片合成 | 向量召回 + `min_score=0.32` + 时间衰减 | 无冲突模型；`archived` 软删 | 按 scope 目录隔离 |
| `profile.json` | `memory/private_{uid}/profile.json` | 每条回复后 daemon 线程 LLM 抽取 | 每轮无条件注入 system | 仅 `not in list` 去重 | 按用户 |
| `TaskState` 事实槽 | `harness/obs/state/*.jsonl` | Orchestrator state 阶段 | 渲染进 system + 计划依赖 | 作用域拆分 / supersede / 版本 | 按 task（会话） |
| `SessionStore` 历史 | `agent/.runtime/sessions/*.json` | 每轮 | 拼进 messages | 无 | 按会话键 |
| Trace / 账本（原始经历） | `harness/traces/*.jsonl`、`harness/runs/*.json` | 每一步 | 控制台 / 查询层 | 不变 | 按 run |

向量后端现状：`vector/knowledge.vec.db` 里 `items=8`；`memory/*.md` 共 5 个文件。

### 1.2 注入点（两处，互不知道对方）

- `agent/channel/prompts.py:99` 注入 profile；`:112` 注入 `kb_search` 命中的记忆（最多 3 条、硬截断 2000 字）。
- `agent/core/loop.py:62` 用 `build_system(load_memories(messages))` 注入 Coding CLI 的记忆索引。

两处预算都没有统一上限，也没有「为什么注入这条」的记录。

### 1.3 能力与缺口

| 能力 | 现状 | 缺口 |
| --- | --- | --- |
| 原始经历保存 | trace + 账本 + 会话历史 | 三处分片，没有统一事件表；无法按用户/会话/时间统一检索 |
| 候选记忆 | `harvest.py` 有 LLM 抽取 | 直接写正式存储，没有 CANDIDATE 状态与验证 |
| 冲突处理 | `TaskState` 有 scope/supersede | 长期记忆没有；两条矛盾事实会并存 |
| 知识表示 | `synthesis.py` 卡片 | 无 Wiki / 无链接 / 无页面版本 |
| 注入预算 | 两处各自截断 | 无 token 预算、无晋升/降级、无来源标注 |
| 整理 | **无** | 没有 Dreaming、没有增量游标、没有版本发布与回滚 |
| 删除传播 | 无 | 内容一旦进 Wiki，无法沿来源删除 |
| 审计 | trace 有 | 记忆变更没有独立审计（谁改的、依据哪条来源） |

---

## 2. 现有数据迁移映射

| 旧数据 | 新层 | 处理 | 风险 |
| --- | --- | --- | --- |
| `memory/*.md`（5 个） | L1 Notes | 迁为 `status=CANDIDATE`、`source_incomplete=true`（无 transcript 引用） | 不能伪装成有原始来源 |
| `memories.jsonl`（含卡片） | L1 Notes | 保留 `id/scope/layer`；`layer=semantic` 的卡片额外标记 `from=card` | 向量库维度可能变 |
| `profile.json` | L1 Notes（类型 `user_preference` / `user_fact`）+ L3 候选 | 偏好进 Notes；称呼/时区类进 Injected | 画像字段宽松，需逐条映射 |
| `TaskState` 快照 | **不迁移** | 保持独立；Dreaming 只读引用 | 迁移会破坏 CAS 语义 |
| `SessionStore` 历史 | L0 Transcripts | 回填为 `transcript_events`（`channel/role/content`） | 缺 run_id，标 `source=legacy_session` |
| `trace/*.jsonl` | L0 Transcripts | 回填（`event_type` 映射）；`seq` 保留 | 事件量大，需游标 |
| `harness/runs/*.json` | L0 Transcripts（执行类） | 回填 intent/执行事件 | 只读，不改账本 |
| `vault` 文件与块 | 来源注册表 | 复用 `content_sha256` 作为来源指纹 | 已有，不需迁移 |

原则：**只新增表，不删旧表；旧数据一律先落 CANDIDATE，验证后才可能晋升。**

---

## 3. 四层架构设计

```mermaid
flowchart TD
  L0["L0 Transcripts<br>append-only 原始事件"] --> D["Dreaming Engine<br>Orient→Gather→Consolidate→Prune→Validate"]
  L0 --> L1["L1 Memory Notes<br>候选 / 已验证 / 失效"]
  L1 --> D
  L1 --> L2["L2 Representations<br>Wiki 页面 + 链接"]
  L2 --> D
  D --> L1
  D --> L2
  D --> L3["L3 Injected Context<br>1000–2000 token 索引"]
  L3 --> S["每轮 system"]
  TS["TaskState（独立）"] -.只读引用.-> D
  D -.禁止写入.-> TS
```

| 层 | 回答的问题 | 不可做什么 |
| --- | --- | --- |
| L0 Transcripts | 过去实际发生了什么 | 不可修改、不可被 Dreaming 覆盖 |
| L1 Notes | 有哪些值得记住的经验 | 不可直接把推测写成事实 |
| L2 Representations | 多条经验之间什么关系 | 不可无来源地生成陈述 |
| L3 Injected | 新会话开局该知道什么 | 不可塞全量、不可超预算 |
| TaskState | 当前任务此刻是什么 | 不可被 Dreaming 写 |

---

## 4. Dreaming 生命周期

### 4.1 五阶段

| 阶段 | 输入 | 输出 | 失败处理 |
| --- | --- | --- | --- |
| A Orient | 游标、新增会话数、冲突队列 | `DreamJob` manifest（范围 + 预算） | 无副作用 |
| B Gather | 范围内 transcripts + 相关 notes + 现有 wiki | 带来源引用的证据包 | 无副作用 |
| C Consolidate | 证据包 | 结构化变更集：新增/合并/修正/降级/链接/injected 候选 | 只写 candidate 版本 |
| D Prune & Promote | 变更集 + 使用频率 + token 预算 | 最终变更集 | 只写 candidate 版本 |
| E Validate & Publish | candidate 版本 | 验证报告 + 原子切换 | 失败则保留旧版本 |

### 4.2 增量触发（不做全量重跑）

| 触发 | 范围 |
| --- | --- |
| 新增 ≥N 会话（默认 10） | 新 transcript + 相关 notes |
| 用户明确纠正 | 该事实的来源链 + 所属 wiki |
| 项目重大变化 | 该项目全部相关记忆 |
| wiki 链接异常 | 相关 representation |
| 每日空闲 | 未处理游标 |
| 手动 | 用户指定范围 |

另有硬限制：最小间隔、单次 token 预算、最大时长、并发 1、重试上限 3、幂等 `dream_id`、可暂停。

### 4.3 Manifest 与版本

```json
{
  "dream_id": "dream_001",
  "input_memory_version": "memory_v12",
  "output_memory_version": "memory_v13",
  "transcript_cursor": 1250,
  "sessions_processed": 10,
  "notes_created": 4, "notes_merged": 3, "notes_corrected": 2, "notes_staled": 1,
  "representations_updated": 2,
  "injected_context_changed": true,
  "token_cost": 18400,
  "validation": "passed",
  "status": "published"
}
```

发布 = 写新 `memory_versions` 行 + 原子切换 `memory_pointers.current`。
旧版本只读可回滚；回滚只切指针，不删数据。

---

## 5. 数据库 Schema（SQLite，新增表，不动旧表）

```sql
-- L0
CREATE TABLE transcript_events (
  event_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, owner_id TEXT NOT NULL,
  session_id TEXT NOT NULL, run_id TEXT DEFAULT '', seq INTEGER DEFAULT 0,
  event_type TEXT NOT NULL, role TEXT DEFAULT '', content TEXT DEFAULT '',
  ts TEXT NOT NULL, channel TEXT DEFAULT '',
  source_kind TEXT NOT NULL,            -- trace|harness|state|evidence|legacy_session
  source_ref TEXT DEFAULT '',            -- 原文件/行标识
  payload_hash TEXT DEFAULT '', related_task_id TEXT DEFAULT ''
);
CREATE INDEX idx_tr_owner_ts ON transcript_events(tenant_id, owner_id, ts);

-- L1
CREATE TABLE notes (
  note_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, owner_id TEXT NOT NULL,
  scope TEXT NOT NULL,                  -- user|project|global
  type TEXT NOT NULL, content TEXT NOT NULL,
  confidence REAL DEFAULT 0.5, importance REAL DEFAULT 0.5,
  status TEXT NOT NULL,                 -- CANDIDATE|VERIFIED|STALE|SUPERSEDED|DISPUTED|ARCHIVED
  source_incomplete INTEGER DEFAULT 0,
  supersedes TEXT DEFAULT '', superseded_by TEXT DEFAULT '',
  valid_from TEXT DEFAULT '', valid_until TEXT DEFAULT '',
  access_count INTEGER DEFAULT 0, last_accessed_at TEXT DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE note_sources (
  note_id TEXT NOT NULL, event_id TEXT NOT NULL, quoted_text TEXT DEFAULT '',
  PRIMARY KEY(note_id, event_id)
);
CREATE TABLE note_links (
  from_note TEXT NOT NULL, to_note TEXT NOT NULL, relation TEXT NOT NULL,
  PRIMARY KEY(from_note, to_note, relation)
);

-- L2
CREATE TABLE representations (
  rep_id TEXT PRIMARY KEY, tenant_id TEXT, owner_id TEXT, kind TEXT,
  title TEXT, path TEXT, content TEXT, version INTEGER DEFAULT 1,
  updated_at TEXT
);
CREATE TABLE representation_links (
  from_rep TEXT, to_rep TEXT, relation TEXT, PRIMARY KEY(from_rep, to_rep, relation)
);

-- L3
CREATE TABLE injected_versions (
  version_id TEXT PRIMARY KEY, tenant_id TEXT, owner_id TEXT,
  content TEXT, token_count INTEGER, created_at TEXT, dream_id TEXT DEFAULT ''
);
CREATE TABLE injected_items (
  version_id TEXT, note_id TEXT, reason TEXT, score REAL,
  PRIMARY KEY(version_id, note_id)
);

-- Dreaming 审计
CREATE TABLE dreams (
  dream_id TEXT PRIMARY KEY, tenant_id TEXT, scope_json TEXT,
  input_version TEXT, output_version TEXT, status TEXT,
  manifest_json TEXT, token_cost INTEGER DEFAULT 0,
  started_at TEXT, finished_at TEXT, error TEXT DEFAULT ''
);
CREATE TABLE dream_changes (
  dream_id TEXT, entity_kind TEXT, entity_id TEXT, change TEXT,
  before_json TEXT, after_json TEXT, reason TEXT, source_event_ids TEXT
);
CREATE TABLE memory_versions (
  version TEXT PRIMARY KEY, dream_id TEXT, created_at TEXT, note_count INTEGER
);
CREATE TABLE memory_pointers (
  tenant_id TEXT, owner_id TEXT, current_version TEXT, PRIMARY KEY(tenant_id, owner_id)
);
```

约束：写 Notes/Representations 必须同时写 `note_sources`；无来源的 note 只能是 `CANDIDATE + source_incomplete=1`，永不晋升。

---

## 6. API 设计（只读 + 手动触发，沿用现有 operator 鉴权）

| 方法 路径 | 内容 |
| --- | --- |
| `GET /api/memory/overview` | 四层计数、当前版本、待整理、最近 dream、injected token |
| `GET /api/memory/notes?status=&type=&q=` | Notes 列表（含来源数、状态） |
| `GET /api/memory/notes/{id}` | 内容 + note_sources + 链接 + 变更史 |
| `GET /api/memory/wiki` / `/wiki/{path}` | 页面列表 / 内容 + 反链 + 来源 |
| `GET /api/memory/injected` | 当前注入内容 + 每行来源 + token |
| `GET /api/memory/transcripts?owner=&since=` | 原始事件检索（分页） |
| `GET /api/memory/dreams` / `/dreams/{id}` | 历史 / manifest + 变更集 |
| `GET /api/memory/diff?from=&to=` | 两个 memory version 的差异 |
| `GET /api/memory/conflicts` | DISPUTED 列表 + 双方来源 |
| `POST /api/memory/dream` | 手动触发（异步，返回 dream_id） |
| `POST /api/memory/rollback` | 切回指定版本（operator） |
| `GET /api/memory/events`（SSE） | 记忆变更实时流 |

---

## 7. Memory Inspector 页面设计（Control Center 新增「记忆」分区）

| 页面 | 展示 | 真实数据来源 |
| --- | --- | --- |
| Memory Overview | 四层计数、版本、待整理、最近 dream、injected token | `/overview` |
| Transcript Explorer | 时间轴 + 过滤 + 展开原始 payload | `/transcripts` |
| Memory Notes | 状态徽章、类型、置信度、来源数、跳转来源 | `/notes` |
| Memory Wiki | 页面列表、反链、孤儿页、失效链接 | `/wiki` |
| Injected Context | 实际内容 + 每行来源 + token 占用条 | `/injected` |
| Dreaming History | manifest 表 + 变更统计 + 失败原因 | `/dreams` |
| Memory Diff | 两版本对比（新增/合并/修正/降级） | `/diff` |
| Conflict Review | DISPUTED 双方证据并列，可标记采用 | `/conflicts` |

缺字段一律 `NOT_RECORDED`；**不允许前端从事件推导记忆状态**。

---

## 8. MemoryBench 评测方案

### 8.1 五组对照

| 组 | 配置 |
| --- | --- |
| A | 现有 Vector Memory |
| B | 现有 Hybrid Memory |
| C | Structured（当前 AgentBench 的 state_engine） |
| D | 四层记忆，**无 Dreaming**（只捕获，不整理） |
| E | 四层 + Dreaming |

固定任务集、模型、Prompt、预算；每组重复 3 次报区间。

### 8.2 指标

事实保留率、纠错准确率、冲突处理准确率、去重率、作用域区分准确率、跨会话检索 recall@k、
wiki 导航成功率、injected 精度/召回、injected token、记忆污染率、来源可追溯率、
错误晋升率、过期残留率、长期任务完成率。

### 8.3 五个验收实验（缺一不可）

1. 用户改事实 → Dreaming 纠正旧记忆并标记 superseded。
2. 多轮重复讨论同一项目 → 合并重复，Note 数下降而信息量不降。
3. 两个项目有相似信息 → 不跨项目污染。
4. 长期未用信息 → 从 Injected 降级，但下层仍可检索到。
5. 新版本发布失败 → 旧版本继续服务。

### 8.4 负面案例集（必须含）

错误事实、过期信息、同名不同项目、用户纠正、一次性任务、多用户相似内容、过期提醒、错误工具结果。
**禁止用 Dreaming 自己生成的数据当唯一评测集。**

---

## 9. 迁移风险

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| R1 无来源的历史记忆 | md/jsonl 里的事实没有 transcript 引用 | 标 `source_incomplete`，只做 CANDIDATE，不晋升 |
| R2 双写不一致 | 新旧两套同时写 | 影子模式：新系统只读生成，不接管；对比后再切 |
| R3 向量维度变化 | 换 embedder 会导致旧向量失效 | 迁移前探测维度，必要时重建索引，不覆盖旧库 |
| R4 删除传播 | 用户要求删除，但内容已进 Wiki | 删除按 `note_sources → representations` 级联标记，保留审计壳 |
| R5 成本失控 | Dreaming 每次全量读 | 增量游标 + token/时长上限 + 并发 1 |
| R6 Wiki 自证污染 | 页面互相引用形成假来源 | 每个陈述必须有 note_id；校验器拒绝无源陈述 |
| R7 多租户泄漏 | 查询忘记过滤 | 所有查询强制 `tenant_id+owner_id`；集成测试覆盖 |
| R8 回滚不彻底 | 切换指针后旧数据被覆盖 | 版本表只增不改；回滚只切指针 |
| R9 与 TaskState 混淆 | Dreaming 改到当前任务 | 代码层禁止 `state_store` 出现在 dreaming 包；架构测试断言 |

---

## 10. 分阶段实施计划

| 步 | 内容 | Go/No-Go |
| --- | --- | --- |
| S0（本文） | 审计 + 设计 | 你确认边界与预算 |
| S1 | Transcripts 统一事件表 + 回填（只读新表） | 能从旧 trace/会话回填且计数可核对 |
| S2 | Notes + 来源追踪 + 候选捕获（影子写） | 每条 note 都有 note_sources；无源标 incomplete |
| S3 | Dreaming 五阶段 + 版本发布/回滚 | 五个验收实验全过；失败不损坏现网 |
| S4 | Representations / Wiki | 无源陈述被拒；孤儿/失效链接可检测 |
| S5 | Injected Context + 预算 | token ≤ 配置上限；每行有来源 |
| S6 | 调度、暂停、手动触发 | 不阻塞主对话；幂等 |
| S7 | Memory Inspector | 只渲染后端状态 |
| S8 | MemoryBench + 真实模型 | A–E 对照，报告区间与失败案例 |

Feature flag：`QQ_MEMORY_DREAMING=0` 默认关；完成 S8 且真实运行验收后才考虑开。

---

## 11. 本轮明确不做

- 不改 `memory.py`、`knowledge/store.py`、任何现有表；
- 不迁移、不删除现有记忆数据；
- 不动 TaskState 与 Compaction；
- 不写 Dreaming 代码；
- 不在没有来源的情况下生成任何 Wiki 内容。
