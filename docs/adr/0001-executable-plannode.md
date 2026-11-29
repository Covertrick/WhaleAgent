# ADR 0001：可执行 PlanNode 的协议变更

- 状态：**提议（未批准）**
- 日期：2026-11-30
- 相关：`agent/state/protocol.py`、`agent/orchestrator.py`、`agent/algorithms/planner_v3.py`

---

## 背景

当前 `ExecutionPlan` 只有：

```python
dependencies: tuple[str, ...]   # 有效事实 key
steps: tuple[str, ...]          # 步骤名，实际是 ("respond",)
nodes: tuple[dict, ...] = ()    # 只读节点图（Phase C 原型，不参与执行）
```

Phase C 的组合（`compose_value`）、依赖图、动作校验已能挂在 PlanNode 上，
但运行时**不消费**节点，所以这些能力对真实任务没有影响。

## 选项

| 方案 | 内容 | 风险 |
| --- | --- | --- |
| A. 只读节点（现状） | 节点只进 trace/UI | 零风险，但 C 永远停在原型 |
| B. 可选执行（推荐） | 保留 `steps`，新增 `plan_kind`；`QQ_PLAN_EXEC=1` 时执行器优先按节点执行，任何异常回退到 `steps` | 中：执行路径分叉 |
| C. 全面替换 | 删除 `steps`，全部按节点 | 高：5 套评测 + 回放 + 状态快照全要改 |

## 决定（提议 B，分三步）

### 第 1 步：协议兼容层（不改行为）

```python
class ExecutionPlan:
    plan_kind: str = "legacy"   # legacy | nodes
    nodes: tuple[dict, ...] = ()
```

- `plan_kind` 默认 `legacy`，序列化/反序列化必须保留；
- 老快照没有这两个字段时按默认值读，**不能报错**；
- 全量回归必须与改动前一致。

### 第 2 步：执行器适配器（feature flag）

- 新增 `agent/planning/node_executor.py`：
  - 输入：`nodes` + `BeliefState`；
  - 输出：有序 `(action, args)` 列表；
  - 只做参数绑定，不直接调用工具。
- `QQ_PLAN_EXEC=1` 时，engine 在构建动作前先向适配器要参数；
- 适配器抛异常 / 返回空 → 记录 `plan.exec_fallback`，走原 `steps` 路径。

### 第 3 步：真实对比

- 用 Phase D 冻结任务（不改 test_v1）跑「legacy vs nodes」两组；
- 报告成功率、stale、轮数、token；
- 不预设 nodes 更优；若更差，保留 flag 默认关，并记录原因。

## 回滚路径

1. `QQ_PLAN_EXEC=0`（默认）→ 执行路径与现在完全一致；
2. 删除适配器调用点即可回到第 1 步；
3. `plan_kind` 与 `nodes` 有默认值，旧快照/旧评测不受影响。

## 必须补的测试

1. **反序列化**：缺 `plan_kind`/`nodes` 的旧 JSON → `ExecutionPlan` 正常构造；
2. **序列化**：`asdict` 后再构造，字段一致（含 nodes）；
3. **回退**：适配器抛异常时产生 `plan.exec_fallback` 且最终回复成功；
4. **一致性**：flag 关闭时，所有现有测试逐字通过；
5. **对比**：第 3 步的离线实验脚本可重复运行。

## 不做什么

- 不改 `steps` 的默认值（始终填 `("respond",)` 兜底）；
- 不在本轮改 `pending_actions` 语义；
- 不删除任何现有字段；
- 不在没有用户确认的情况下合并第 2 步。

## 待决问题

1. `nodes` 用 dict 还是强类型 `PlanNode`？（dict 兼容快照，强类型更好校验）
2. 适配器出错时是静默回退还是显式失败？（提议：回退 + trace 可见）
3. 是否需要 `plan_kind` 之外再存 `planner_version`？

## 批准方式

用户确认「接受第 1+2 步」后，按顺序实现并每步独立 commit；第 3 步需要额外一轮评测预算。
