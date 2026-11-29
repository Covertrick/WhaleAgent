# EGAA v3 审计与原型设计（Phase C 起步）

> 基线 `ebf1624`。本轮只做审计 + 原型 + 单测；**实验数据下一轮才跑**，不预设 v3 更优。

---

## 1. EGAA v2 能力盘点（有代码为证）

| 能力 | 现状 | 位置 |
| --- | --- | --- |
| 计划编译 | `compile_plan(task)` 生成节点、依赖、`requires_evidence` | `algorithms/planner.py:90` |
| 计划校验 | `plan_errors` / `has_cycle` / `next_executable` | `planner.py:130-217` |
| 证据取值 | `resolve_args` 只支持**单个** `value_from.fact_key` | `planner.py:220-233` |
| 局部修复 | `repair_plan` 支持参数重绑、结构替换，未确认副作用直接停 | `repair.py:71-116` |
| 计划失效 | `invalidation` 从 `value_from` 提取 fact_key | `invalidation.py:17` |
| 状态感知 | Orchestrator `validate_plan` 在依赖事实变化时**整计划失效** | `state/store.py`（`_validate`） |
| 回退 | 只有「降级重编译」，没有 ReAct 回退 | `repair.py:_recompile` |
| 动作校验 | 有回执/证据状态，但执行前不校验「参数是否仍等于当前证据」 | `controller.py` |

## 2. 六个研究方向的真实缺口

| # | 方向 | v2 现状 | 缺口 | 原型处理 |
| --- | --- | --- | --- | --- |
| 1 | Multi-evidence Composition | 单 fact_key → `value` | 无法把两份事实合成一个参数 | `compose_value` 支持 `facts` 列表 + `template` / `joiner` |
| 2 | Evidence Dependency Graph | 只有隐式 fact_key 提取 | 无双向索引、无孤儿节点 | `evidence_graph` 返回 by_fact / by_node / orphans |
| 3 | Incremental Plan Repair | **已有**局部修复 | 缺少「修复次数/影响节点」的可测指标 | 实验里统计 repair 次数与重编译次数 |
| 4 | State-aware Replanning | 依赖变化 → 整计划失效 | 是否过度失效未验证 | 下一轮用「无关事实变化」任务对照 |
| 5 | Bounded ReAct Fallback | 无 | 计划表达不了时死磕重编译 | `should_fallback(attempts, last_error)` |
| 6 | Action Verification | 无执行前值校验 | 可能把旧值写进动作 | `verify_action` 比对合成值与参数 |

## 3. 原型范围（本轮已实现）

`agent/algorithms/v3.py`：

- `compose_value(node, belief)`：单事实 / 多事实 / 模板，缺证据抛 `ResolveError`。
- `evidence_graph(nodes)`：`by_fact`、`by_node`、`orphans`。
- `verify_action(node, args, belief)`：无绑定放行；有绑定则要求证据齐全且 `value` 与合成值一致。
- `should_fallback(attempts, max_attempts, last_error)`：有界回退建议，不自己执行工具。

**没有做的事**：不改 `planner` / `repair` / `egaa.py`，不碰冻结评测；v3 尚未接入运行时。

10 条单测覆盖：单/多/模板组合、缺事实、图双向索引与孤儿、校验通过/值不匹配/缺证据/无绑定、回退阈值。

## 4. 下一轮实验设计（未跑）

- **独立任务集**：12 条合成任务，与 StateBench 无重叠；每条有明确期望状态（judge = 精确状态比对，不用策略规则）。
- **四组**：`react` / `egaa_v2` / `v3_no_repair`（只开组合+校验）/ `v3_full`（再加局部修复+回退）。
- **指标**：成功率、过期写入数、修复次数、重编译次数、步骤数、token（脚本化模型下 token 记 0 并标注）。
- **统计**：配对比较 + 小样本区间；n=12 不足以下强结论，只报方向与失败样本。
- **诚实边界**：离线确定性策略，不是真实模型；不能与 StateBench v3 结果并列。

## 5. Go / No-Go

- Go：缺口有代码位置、原型可测、实验方案可复核。
- No-Go：实验未跑，v3 是否更优**未知**；本轮不声称任何性能提升。

---

## 6. 离线实验结果（12 条独立任务，已跑）

> 产物：[docs/evaluation/egaa-v3.md](../evaluation/egaa-v3.md)。离线确定性模拟，**不是真实模型**。

| 策略 | 成功率 | single | multi | post_write_change | irrelevant | stale 写入 | 修复 | 步骤 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| react | 6/12 | 4/4 | 0/4 | 0/2 | 2/2 | 2 | 0 | 28 |
| egaa_v2 | 6/12 | 4/4 | 0/4 | 0/2 | 2/2 | 2 | 0 | 24 |
| v3_no_repair | 10/12 | 4/4 | 4/4 | 0/2 | 2/2 | 2 | 0 | 24 |
| v3_full | **12/12** | 4/4 | 4/4 | 2/2 | 2/2 | **0** | 2 | 26 |

### 对六个研究问题的回答（受 n=12 限制）

| 问题 | 回答 | 依据 |
| --- | --- | --- |
| 多证据组合是否解决 `value_from` 限制？ | **是**（离线） | multi 4/4 vs v2 的 0/4 |
| 局部修复是否减少重复计划生成？ | **未测** | 只统计了修复次数（2）与重规划（0）；没有统计「计划生成次数」 |
| 无关状态变化是否误触发重规划？ | **否** | 4 组策略在 irrelevant 任务上 replans 全为 0 |
| Fallback 是否提高成功率？ | **未测** | 本实验没有触发计划不可表达的场景；`should_fallback` 只有单测 |
| 成本增加是否值得？ | **无法判断** | v3_full 多 2 步（+8% 步骤）换 2 条 stale 清零，n=12 太小 |
| 是否引入新的过期写入风险？ | **未发现**（本集） | v3_full stale=0；但模板组合可能放大错误，未测 |

**结论**：组合能力的方向性收益明确；修复/回退的收益需要真实模型与更大样本（Phase D）才能判断。不宣称 v3 优于 ReAct。
