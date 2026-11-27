# Agent Harness 2.0 数据协议（评审稿）

> 状态：设计稿，未实现。所有类名为建议命名，字段以实现时评审为准。
> 目标：**一个 Run 只有一份 TaskState；只读快照 + 带版本的提交；计划可失效。**

---

## 1. 六个核心对象

### 1.1 TaskState（唯一状态源，不可变快照）

```python
@dataclass(frozen=True)
class TaskState:
    task_id: str
    version: int                 # 单调递增，从 1 开始
    parent_version: int          # 0 表示初始状态
    goal: str
    status: str                  # active | paused | blocked | done | aborted
    facts: tuple[FactSlot, ...]
    constraints: tuple[ConstraintSlot, ...]
    superseded: tuple[SupersededRecord, ...]
    pending_actions: tuple[str, ...]
    completed_actions: tuple[str, ...]
    confidence: float            # 0–1，来自规则/校准，不采信模型自报
    updated_at: str              # ISO-8601 UTC
    updated_by: str              # 产生该版本的模块：state_engine | planner | runtime | user
    reason: str                  # 人类可读的变更原因，进 trace
```

规则：
1. **不可变**：任何修改都产生新对象 + `version + 1`，旧版本保留；
2. `updated_by` 与 `reason` 必填——这是「谁把状态改了」的唯一凭据；
3. `confidence` 由校准后的统计给出，不由 LLM 直接写。

### 1.2 FactSlot / ConstraintSlot

```python
@dataclass(frozen=True)
class FactSlot:
    key: str
    value: str
    scope: str                   # default | production | test | staging
    status: str                  # active | superseded | stale
    confidence: float
    provenance: str              # turn:3 / tool:create_reminder / user:explicit
    valid_from: str
    valid_to: str | None         # None = 仍有效
    revision: int                # 同 key@scope 的第几次修改

@dataclass(frozen=True)
class ConstraintSlot:
    key: str
    value: str
    polarity: int                # +1 必须，-1 禁止
    scope: str
    provenance: str
    status: str                  # active | withdrawn
```

`provenance` 是新增的硬要求：现在 `state_engine` 只记录 `turn`，无法回答
「这条事实是用户说的，还是模型从工具结果里推的」。

### 1.3 MemoryRecord（长期记忆，和 TaskState 分开）

```python
@dataclass(frozen=True)
class MemoryRecord:
    id: str
    kind: str                    # episodic | semantic
    text: str
    scope: str                   # private:{uid} | group:{gid}
    provenance: str
    confidence: float
    valid_from: str
    valid_to: str | None
    superseded_by: str | None
    access_count: int
    last_accessed: str
```

与 TaskState 的关系：**TaskState 是当前任务的视图，MemoryRecord 是跨任务的仓库**。
TaskState 可以在结束时「沉淀」若干 FactSlot 为 MemoryRecord，但反向不自动回填。

### 1.4 DecisionContext（只读快照，给各模块消费）

```python
@dataclass(frozen=True)
class DecisionContext:
    task_id: str
    task_state_version: int      # 必须标明读的是哪一版
    question: str
    retrieval: tuple[RetrievedChunk, ...]
    retrieval_confidence: float
    budget_tokens: int
    candidates: tuple[ToolCandidate, ...]
    open_items: tuple[str, ...]
```

规则：Retrieval / Compaction / Planner **只接受 DecisionContext**，不接受可变的 `TaskState`，
从类型上禁止它们修改状态。

### 1.5 ExecutionPlan（带版本依赖）

```python
@dataclass(frozen=True)
class ExecutionPlan:
    plan_id: str
    task_state_version: int          # 生成时所依据的状态版本
    dependencies: tuple[str, ...]    # 依赖的 fact key，如 ("database@production","migration_status")
    steps: tuple[PlanStep, ...]
    status: str                      # active | invalidated | completed | superseded
    invalidated_by: str              # 失效原因：fact_changed:database@production
```

**失效判定**（确定性，不靠模型重读聊天记录）：

```text
for key in plan.dependencies:
    if current.active_value(key) != value_at(plan.task_state_version, key):
        invalidate(plan, reason=f"fact_changed:{key}")
if any constraint touching plan.dependencies changed:
    invalidate(plan, reason="constraint_changed")
```

### 1.6 ExecutionResult（执行与核验）

```python
@dataclass(frozen=True)
class ExecutionResult:
    intent_id: str
    tool: str
    status: str                  # succeeded | failed | unknown
    verified: bool               # 是否被 postcondition / 回执核验过
    evidence: tuple[str, ...]    # evidence id 或 result digest
    error_kind: str              # timeout | precondition | error | empty | ""
    recovery_action: str         # retry | alternative | prerequisite | stop | ""
```

规则：`status == "unknown"` 时 `verified` 必须为 `False`，**不得被上层当成成功**；
这与现有 `harness/effect.py` 的 `IntentStatus.UNKNOWN` 语义一致，这里是把它透传给算法层。

---

## 2. 事件协议（AgentEvent）

统一事件，替代现在散落的 10 种 trace 记录：

```python
@dataclass(frozen=True)
class AgentEvent:
    run_id: str
    seq: int
    ts: str
    type: str                    # 见下表
    task_id: str
    state_version: int
    payload: dict
```

| 类型 | 触发点 | 现在是否已有 |
| --- | --- | --- |
| `stage.start` / `stage.end` | Orchestrator 每个阶段 | ❌ 新增 |
| `state.updated` | TaskState 提交成功 | ❌ 新增 |
| `state.conflict` | CAS 失败 | ❌ 新增 |
| `memory.superseded` | 事实被覆盖 | ⚠️ 只在 superseded 列表里 |
| `retrieval.started` / `retrieval.completed` | Adaptive Retrieval | ❌ 新增 |
| `context.optimized` | Optimizer 压缩 | ⚠️ 现有 `compact` |
| `plan.created` / `plan.invalidated` | Planner | ⚠️ 现有 `plan.snapshot` |
| `tool.selected` | ToolRouter | ❌ 新增 |
| `tool.started` / `tool.ended` | execute_tool | ✅ 已有 |
| `recovery.selected` | failure 分类 | ❌ 新增 |
| `outcome.evaluated` | 收口判定 | ❌ 新增 |
| `run.start` / `run.finish` / `run.error` | 引擎 | ✅ 已有 |

兼容：现有 `trace_store` 的 10 种记录保留，新增类型继续写同一个 JSONL，
读取端按 `type` 分派；前端只需为新增类型补渲染分支。

---

## 3. 并发与提交

```python
class TaskStateStore:
    def load(self, task_id: str) -> TaskState: ...
    def commit(self, new_state: TaskState, *, expected_version: int) -> TaskState:
        with self._lock():
            current = self._states[task_id]
            if current.version != expected_version:
                raise StateConflict(current_version=current.version)
            self._states[task_id] = new_state
            self._append_event(...)
            return new_state
```

- 单进程内 `RLock`；当前部署形态（单机 + 后台线程）够用；
- 跨线程（Web 后台轮次）靠 `runtime.activate` 已有的 contextvar 传递 task_id；
- 分布式不做，明确写进限制。

---

## 4. 迁移方案（不推倒现有实现）

| 现有结构 | 迁移方式 | 阶段 |
| --- | --- | --- |
| `memory/state_engine.TaskState` | 保留为**内部数据**，通过 `protocol.from_engine()` 适配成协议 `TaskState` | S1 |
| `channel/session.SessionStore` | 保留（原始消息历史），不再承担「当前状态」职责 | S1 |
| `compaction/state.CompressionState` | 退化为**只读视图**：约束来自协议 `TaskState.constraints`，不再自行抽取 | S2 |
| `algorithms.BeliefState`（EGAA） | 保留；证据槽从 `DecisionContext` 注入，不再独立维护「当前相信什么」 | S4 |
| `harness/store.RunRecord` | 不动；`ExecutionResult` 由 intent **读取时派生**，不重复落盘 | S3 |
| `channel/turn.TurnSpec` | 增加 `orchestrator` 开关，默认走旧路径 | S6 |

开关一览（全部默认关闭，保证可回滚）：

| 环境变量 | 默认 | 作用 |
| --- | --- | --- |
| `QQ_STATE_PROTOCOL` | `v1` | `v2` 时启用协议层 |
| `QQ_ORCHESTRATOR` | `0` | `1` 时 QQ/Web 走 Orchestrator |

---

## 5. 验收（协议层）

1. 同一 task 连续两次提交必须产生 `version+1`，旧版本对象不变；
2. CAS 冲突时抛 `StateConflict`，且不写入任何部分状态；
3. 计划在某依赖 fact 变化后被标记 `invalidated`，且原因可读；
4. `ExecutionResult.status == "unknown"` 时上层拿到的 `success` 恒为 `False`；
5. Compaction 在协议模式下只读 `TaskState.constraints`，单测断言「压缩前后约束集合相同」；
6. 以上 5 条各有单测，且现有 230 个用例不回归。
