# 最小 Planner（Phase C 缺失的计划对象）

> 上一轮结论：组合/证据图/动作校验无法接入运行时，因为运行时只有「事实集合 + 步骤名」。
> 本轮把这个缺失对象补上：`TaskSpec → PlanNode 图`，并复用 v3 原型做执行前校验。

---

## 1. 实现

`agent/algorithms/planner_v3.py`：

| 函数 | 作用 |
| --- | --- |
| `compile_task(TaskSpec)` | 生成 `read_fact` 节点 + 一个 `write_fact` 节点；写入节点带 `value_from.facts`（可加 template/joiner）；用官方 `plan_errors` 校验 |
| `prepare(nodes, belief)` | 用 `compose_value` 合成参数，再用 `verify_action` 校验；输出 `graph`（`by_fact/by_node/orphans`） |
| `evidence_graph` | 来自 v3 原型，展示事实↔节点双向关系 |

节点动作使用官方 `SUPPORTED_ACTIONS` 里的 `read_fact` / `write_fact`，不是自造动作名。

## 2. 证据

6 条测试：

1. 单事实计划：节点序列 `read_0 → write`，依赖正确；
2. 多事实写入：`value_from.facts = [start, end]`；
3. 非法依赖计划被 `plan_errors` 拒绝；
4. 组合结果 `09..17`，来源 `(start, end)`；
5. 缺证据时 `ok=False`；
6. 证据图：`by_node["write"] == ["start","end"]`，`by_fact["start"] == ["read_0","write"]`。

## 3. 运行时接入（本轮新增，只读）

`QQ_PLAN_NODES=1` 时，Orchestrator 的 plan 阶段会把 `spec_from_task(text, facts)` 的结果编译成 PlanNode 图，
附加到 `ExecutionPlan.nodes` 并写 `plan.snapshot`。**执行路径完全不变**：节点只用于观测/后续实验。

- 事实 key 会去掉 `@scope` 后缀再匹配文本；至少两个事实才生成；
- 默认关闭，关闭时 `plan.snapshot` 不产生；
- 3 条测试：flag on 有快照且 3 个节点、flag off 无快照、执行结果不受影响。

## 4. 与运行时的距离

**仍未接入 Orchestrator。** 原因：

- 运行时没有「从自然语言到 TaskSpec」的编译器；
- `ExecutionPlan` 仍是事实集合 + 步骤名，替换成节点图要改协议与所有依赖方（含 5 套评测）。

所以本模块是**计划对象原型**，不是运行链路。接入需要单独一轮重构 + 回归，不能顺手改。

## 4. 下一步（顺序不变）

1. 写 `spec_from_task(text, state)`（可先用规则/模板，之后换模型）；
2. 让 Orchestrator 的 plan 阶段可选产出 `PlanNode`（feature flag，协议向后兼容）；
3. 用 Phase D 冻结任务对比「有节点图 vs 无节点图」，不预设结论。
