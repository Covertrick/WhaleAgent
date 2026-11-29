# EGAA v3 运行时接入（Phase C 收口）

> 结论先写：**只接入了「有界 ReAct 回退」**。多证据组合 / 证据图 / 动作校验仍停留在原型，
> 因为当前运行时的计划是「依赖事实集合 + 步骤名」，没有 PlanNode 图，没有可挂载点。

---

## 1. 已接入：有界 ReAct 回退

| 项 | 实现 |
| --- | --- |
| 触发 | 同一 task 计划**连续失效 2 次**（`plan_fallback_after=2`） |
| 行为 | 置 `_plan_disabled[task_id]`，后续轮次跳过 `plan` 阶段，不再重规划 |
| 事件 | `plan.fallback`（reason / failures / from_plan / mode=react） |
| 恢复 | 仅进程内；重启后重新从计划开始（未持久化） |

测试（`tests/state/test_plan_fallback.py`）：

1. 连续改事实两次 → 第三次出现 `plan.fallback`，且 `_plan_disabled=True`；
2. 回退后的下一轮**不再**产生 `plan.created` / `plan.invalidated`，`stage.end[plan]` 带 `plan_fallback=True`；
3. 无关变化不触发失效，也不触发回退。

## 2. 未接入：为什么

当前 `_make_plan` 产出：

```python
ExecutionPlan(
  dependencies=("database@default", ...),   # 事实集合
  steps=("respond",),                        # 步骤名
)
```

没有 `PlanNode`、没有节点间依赖、没有 `value_from`。所以：

| 原型能力 | 能否接入 | 原因 |
| --- | --- | --- |
| `compose_value`（多证据） | ❌ | 运行时没有「节点参数」这个对象 |
| `evidence_graph` | ❌ | 没有节点，只有事实集合 |
| `verify_action` | ❌ | 没有执行前的参数绑定 |
| `should_fallback` | ✅ | 只依赖「失败次数」 |

要接前三项，必须先有真正的 Planner（把自然语言任务编译成带 `value_from` 的 PlanNode 图），
那是 Phase C 的下一阶段工作，不是本轮的接线问题。

## 3. 对研究结论的影响

- 之前 12 条离线实验证明「组合能解决 multi 证据任务」——那是**原型层**结论。
- 本轮证明「回退可以在运行时安全触发」——这是**系统层**结论。
- 两者都**不能**推出「v3 在真实任务上更好」；那需要 Planner 落地 + Phase D/F 的真实数据。

## 4. 测试与回归

- 3 条回退用例全过；
- 全仓 506 个测试通过（本轮新增 3）。

## 5. 下一步建议

1. 先实现最小 Planner：把 `steps` 换成 `PlanNode` 列表（`action` + `value_from` + `depends_on`）。
2. 再把 `compose_value` / `verify_action` 挂到节点执行前。
3. 最后用 Phase D 冻结任务对比「有 Planner vs 无 Planner」，不预设结论。
