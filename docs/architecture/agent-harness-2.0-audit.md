# Agent Harness 2.0 审计与集成设计

> 阶段：集成第一阶段（只审计与设计，不改运行时代码）
> 分支 `dev`，HEAD `550c6bd`，工作区 **16 个文件已修改 + 28 个未跟踪，全部未提交**
> 代码规模：`agent/` 约 19k 行；`tests/` 26 个文件、230 个用例；4 套评测入口

---

---

## 0. 实施进度

| 步 | 状态 | commit | 验收 |
| --- | --- | --- | --- |
| S0 提交基线 | ✅ | `73fd165` + tag `v0.5-modules` | 工作区干净 |
| S1 协议层 | ✅ | `aa4f1d4` | 18 个协议测试：版本/CAS/计划失效 |
| S2 Orchestrator（CLI） | ✅ | `08256a8` | 7 个测试：阶段事件、状态版本、与旧路径输出一致 |
| S3 Tool Selection/Recovery | ✅ | 本轮 | 8 个测试：前置拦截、失败分类、不可逆封禁、状态回写 |
| S4 计划版本与失效 | ✅ | 本轮 | 4 个测试：计划记录版本与依赖、事实变化触发 invalidated+replan、无关轮次不误伤 |
| S5 IntegrationBench 50 条 | ✅ | 本轮 | 50 条冻结（5 类×10）；判定器独立；full 100% vs 其余 60% |
| S6 QQ/Web 切换 | ✅ | 本轮 | 6 个测试：两条路径输出一致、默认 off、`project_sync` 仍走旧路径、状态跨轮存活 |

---

## 0.1 先决条件（阻断项）
**当前所有工作都在工作区里，没有提交。** 在进入集成前必须先提交一次基线，否则：

- 无法区分「集成引入的回归」与「本来就没提交的改动」；
- 冻结数据集与评测结果无法对应到具体 commit；
- 后续任何 bisect 都失效。

建议：`git add -A && git commit -m "feat: 五模块算法 + 四套冻结评测"`，再打 tag `v0.5-modules`。

---

## 1. 当前真实架构图

```text
                     ┌──────────────── 输入 ────────────────┐
                     │  QQ(OneBot)   Web(FastAPI)   CLI       │
                     └───────┬───────────┬──────────┬────────┘
                             │           │          │
                    channel/run.py  channel/web.py  main.py
                             │           │          │
                             └─────┬─────┴──────────┘
                                   ▼
                        channel/turn.py  (TurnSpec)
                     open_turn → execute_turn → finish
                                   │
                    ┌──────────────┼──────────────┐
                    │ harness/runtime            │
                    │  RunRecord + IntentRecord  │  ← 执行真相（账本）
                    └──────────────┬─────────────┘
                                   ▼
                     engine/runner.py  run_engine()
                     ┌─────────────┼─────────────┐
                     │             │             │
              policies/react   policies/egaa   application/run_driver
                     │             │             │
                     └─────────────┼─────────────┘
                                   ▼
                    core/execute.execute_tool()
                     PreToolUse → begin_intent(STARTED) → dispatch
                                   │
              ┌────────────────────┼────────────────────┐
              ▼                    ▼                    ▼
        tools/qq.py          harness/executor      sandbox/*
        (18 个领域工具)       (postcondition)      (ast/process)

  旁路（当前只在各自入口生效，未统一）：
    memory/session_state → TaskStateEngine   （QQ/Web 组装 system 时注入）
    knowledge/adaptive    → store.recall     （QQ_RETRIEVAL=adaptive 时）
    compaction/optimizer  → compactor        （QQ_COMPACT_MODE=optimizer 时）
    tools/routing         → 无              （**只在 evals/toolbench 里用**）
    observability/trace_store → engine/runner + compactor（写 JSONL）
```

**读法**：中间一条竖线是真实执行链，右下角的「旁路」是四个算法模块挂在链外——
它们各自被某个入口按环境变量调用，但彼此不知道对方存在，也不共享同一份任务状态。

---

## 2. 五个模块的调用关系（现状）

| 模块 | 入口文件 | 谁调用 | 是否在主链路 | 默认启用 | 备注 |
| --- | --- | --- | --- | --- | --- |
| Task State Memory | `memory/state_engine.py` | `memory/session_state.py:16` | 部分 | 是 | 只在组装 system 时喂 prompt，不回写账本，不参与决策 |
| Adaptive Retrieval | `knowledge/adaptive.py` | `knowledge/store.py:451` | 是（存储层内） | 否（默认 `hybrid`） | 只有 `QQ_RETRIEVAL=adaptive` 才走路由 |
| Context Optimizer | `compaction/optimizer.py` | `compaction/compactor.py:338` | 是（压缩层内） | 否（默认 `structured`） | 只有 `QQ_COMPACT_MODE=optimizer` 才走 |
| Tool Selection | `tools/routing.py` | **无** | **否** | 否 | 仅 `evals/toolbench` 引用，生产链路完全没用 |
| Failure Recovery | `tools/routing.py` + `harness/effect.py` | 账本走 `effect.py`；routing 的 `classify_failure` 无引用 | 部分 | 是（仅 effect 粗粒度） | 真实链路只有「不可逆不重试」这一条，无失败分类与降权 |

**结论**：五个模块里，**只有两个**（State、Retrieval）真的在用户路径上；Optimizer 默认关闭；
Tool Selection / Recovery 是**评测里的算法，不是系统里的能力**。这是 L4 不成立的最直接证据。

---

## 3. 重复状态与重复职责清单

当前有 **8 个状态载体**，其中至少 4 组语义重叠：

| 载体 | 定义位置 | 写入者 | 读取者 | 与谁重复 | 风险 |
| --- | --- | --- | --- | --- | --- |
| `RunRecord` / `IntentRecord` | `harness/store.py:72,98` | runtime | trace、admin | 与 `ExecutionResult`（规划中） | 执行真相与算法状态分离，算法看不到账本 |
| `TaskState` | `memory/state_engine.py:44` | session_state | 组装 system | 与 `SessionStore` 历史、`MemoryRecord` | 同一事实三份：结构化槽位 / 原始消息 / 长期记忆 |
| `CompressionState` | `compaction/state.py:49` | compactor | 仅 compactor | 与 `TaskState` | 约束被**二次抽取**：TaskState 的约束不进压缩器，压缩器自己再抽一遍 |
| `BeliefState` | `algorithms/types.py:43` | EGAA policy | EGAA | 与 `TaskState` | 两套「当前相信什么」，EGAA 与记忆互不同步 |
| `MemoryRecord` | `knowledge/store.py:41` | knowledge store | retrieval、admin | 与 `TaskState.facts` | 长期事实与工作事实无同步机制 |
| `SessionStore` | `channel/session.py:18` | run/web | 组装 history | 与 `TaskState` | 原始消息里的事实变化不会反映到 TaskState，反之亦然 |
| `ToolRouter._failures` | `tools/routing.py:66` | 仅 bench | 仅 bench | 无对应运行时状态 | 真实链路没有失败降权 |
| `BACKGROUND` 任务表 | `background/manager.py` | execute_tool | 注入结果 | 与 Intent 账本 | 后台任务生命周期独立于 Run |

**四条最危险的重复**：

1. **约束有两条来源**：`TaskState.constraints`（进 system）与 `CompressionState.constraints`（进压缩块）。
   两边抽取规则不同，压缩时可能保留 A 丢掉 B。
2. **计划没有版本**：`EGAAPolicy` 的 `PlanNode` 不记录它依赖的状态版本，
   状态变了只能靠 `REPLAN` 规则，不能判断「这个计划已经失效」。
3. **失败降权不存在于运行时**：bench 里 `note_failure` 生效，真实链路里没有任何等价物。
4. **算法看不到账本**：`TaskState` 不知道哪些工具已经成功执行过，只能看到聊天文本。

---

## 4. 数据协议设计

目标：**一个 Run 只有一个 TaskState，所有模块读同一份快照，写必须走带版本的提交。**

```
TaskState(v12) ──只读──► DecisionContext ──► Retrieval / Compaction / Planning
      ▲                                              │
      │                                              ▼
      └──────── StateCommit(CAS, expect=v12) ◄── ExecutionResult / Outcome
```

六个对象、版本规则和迁移方案见 **[data-protocol.md](./data-protocol.md)**。核心约束：

1. `TaskState` 不可变快照 + 单调 `version` + `updated_by` + `reason`；
2. 提交用 CAS（`expected_version` 不匹配就拒绝，调用方重读）；
3. `ExecutionPlan` 记录 `task_state_version` 与 `dependencies`，
   状态提交后统一做**计划失效检查**；
4. `ExecutionResult` 区分 `verified / unknown / failed`，**unknown 不得当成成功**；
5. `Retrieval` 与 `Compaction` 只读快照，不允许改写任务状态；
6. `Compaction` 的强制约束必须来自 `TaskState.constraints`，不得自行抽取后覆盖。

---

## 5. 最小改动实施计划

原则：**不推倒现有实现**，用「新增协议层 + 适配器 + 开关」逐步替换，
每一步都能独立回滚，且四套冻结评测在整个过程中保持可跑。

| 步 | 内容 | 文件级改动 | 验收 | 工时 |
| --- | --- | --- | --- | --- |
| **S0** | 提交基线、打 tag | 无代码 | `git tag v0.5-modules` | 0.1d |
| **S1** | 协议层落地（纯新增，不接线） | 新增 `agent/state/protocol.py`（6 个 dataclass + CAS 存储）、`agent/state/store.py`；`tests/state/` | 协议单测；230 个旧测试不变 | 0.5d |
| **S2** | Orchestrator 骨架（只跑 CLI） | 新增 `agent/orchestrator.py`，显式阶段函数 + 事件发射；`main.py` 加 `--orchestrator`；旧路径保留 | 同一条 CLI 任务，新旧路径输出一致；trace 出现 `stage.*` 事件 | 1d |
| **S3** | 接 Tool Selection + Recovery | `orchestrator` 用 `ToolRouter.select` 产出候选，`execute_tool` 前做前置检查；失败走 `recovery_plan` | 真实链路出现 `tool.selected` / `recovery.selected` 事件；不可逆超时不重放 | 1.5d |
| **S4** | 计划版本化与失效 | `ExecutionPlan` 记录依赖；状态提交后检查失效并重规划 | 集成任务里「改数据库 → 旧计划标记 invalid」可观测 | 1d |
| **S5** | IntegrationBench v1（50 条） | 新增 `evals/agentbench/datasets/integration/` + 独立判定器 | 50 条端到端可跑，判定器不依赖被测模板 | 2d |
| **S6** | QQ/Web 切到 Orchestrator | `channel/turn.py` 内部替换；保留 `QQ_ORCHESTRATOR=0` 回退 | 双通道冒烟 + 既有 230 测试 | 1d |

**S5 之前的 Go/No-Go**：S1–S4 完成后，若真实链路仍看不到 `tool.selected` 与
`plan.invalidated` 事件，说明编排没有真正接入，不允许进入 S5。

---

## 6. 风险与验收 Gate

### 6.1 当前 Gate 状态（诚实评估）

| Gate | 要求 | 现状 | 判定 |
| --- | --- | --- | --- |
| G1 模块集成 | 五模块统一进入 Agent Loop | 5/5 在 Orchestrator 路径上；`QQ_ORCHESTRATOR` 默认 off | ✅（可切换） |
| G2 状态一致性 | 计划与状态版本一致，过期计划不能执行 | 版本 + CAS + 计划失效已在主循环生效 | ✅ |
| G3 算法有效性 | 独立测试集上优于基线 | 各模块有，但仍是合成数据 | ⚠️ 部分 |
| G4 预算有效性 | 同预算下完成率/约束满足有竞争力 | 压缩模块内成立（651 vs 1039） | ✅ 模块级 |
| G5 安全恢复 | 未知结果不盲目重试 | 账本层 + 执行口封禁 + 分类事件 | ✅ |
| G6 真实泛化 | 真实模型 + 自然语言 | 完全未验证 | ❌ |
| G7 可复现性 | 数据/配置/轨迹可追溯 | 五套数据集冻结 + 全部提交 | ⚠️ 延迟字段有抖动 |
| G8 可运维性 | 真实服务运行 | FastAPI 未在真实进程验证 | ❌ |

### 6.2 主要风险

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| R1 双状态漂移 | Orchestrator 与现有 session_state 各存一份 TaskState | 只允许一份，session_state 退化为 Orchestrator 的 view |
| R2 冻结数据被误改 | 集成时改 bench 让数字好看 | 先提交 + tag；评测读 frozen 文件并校验 sha |
| R3 回归不可见 | 230 个测试覆盖模块，不覆盖集成 | 每步都跑全量；S6 保留 `QQ_ORCHESTRATOR=0` 回退 |
| R4 合成数据自证 | 判定器与生成器同源 | S5 判定器独立实现，禁止 import 被测模块 |
| R5 真实模型不可用 | 沙箱装不了依赖/无稳定网络 | 真实模型组放 S5 之后，先保证离线可复现 |

### 6.3 进入实现阶段的准入条件（本次审查点）

请确认以下四点后我再动手：

1. 允许先提交当前工作区（S0）；
2. 同意「协议层纯新增、旧路径保留」的渐进策略；
3. 同意 Orchestrator 先在 CLI 上跑通，再切 QQ/Web；
4. 同意 IntegrationBench 的判定器独立实现（不复用 `state_engine` 的抽取规则）。

---

## 7. 本次审计不做什么

- 不改任何 `agent/` 下运行时代码；
- 不新增评测数据；
- 不调整任何默认开关（`QQ_RETRIEVAL` 仍默认 hybrid、`QQ_COMPACT_MODE` 仍默认 structured）；
- 不动四套已冻结数据集及其 sha256。
