# Phase E：WhaleAgent Studio（导航重组 + 三个新页）

> 目标：把「一堆并列页签」整理成 6 个一级入口；Run 相关的 State/Evidence/Plan/Ledger/Trace/Replay
> 归到 Runs 之下；新增 Playground / Evaluations / System。**不删任何现有页面。**

---

## 1. 信息架构

| 一级 | 二级页签 | 数据来源 |
| --- | --- | --- |
| Chat | chat | `/api/chat/*` |
| Runs | runs（列表）、state、evidence、plan、ledger、replay | `/api/runs/*` |
| Memory | memory、memver、memwiki、memconf | `/api/memory/*` |
| Playground | playground（新） | `/api/playground/compare` |
| Evaluations | evaluations（新） | `/api/evaluations` |
| System | system（新）、metrics、policies、sched、knowledge、mem、vault | `/api/system/doctor`、`/api/metrics/runtime`、`/api/policies` 等 |

- `tab` 仍是唯一路由键，`v-show` 不变；一级只是分组与二级导航。
- 深链 `?tab=state` 会自动落到 Runs 组（tab→section 映射）。
- 现有 18 个 section 全部保留；只加不改。

## 2. 新增后端（只读）

| 接口 | 返回 | 说明 |
| --- | --- | --- |
| `GET /api/evaluations` | `{recorded, items:[{name,kind,path,model,tasks,passed,success_rate,generated_at,mtime}], by_kind}` | 扫描 `evals/**/results*.json`，真实结果；kind 按目录归类（whalebench/statebench/planning/memory/security） |
| `GET /api/system/doctor` | `{recorded, checks:[{name,ok,detail,severity}], errors, warnings}` | 复用 `agent.ops.doctor.run_checks()` |
| `GET /api/playground/compare?tasks=a,b` | `{recorded, kind:"offline_simulation", note, tasks, rows}` | 跑 EGAA v3 离线对照（4 策略），**纯计算、无外部副作用** |

实测（进程内）：

```
evals:    recorded=True, 19 个结果文件
doctor:   12 项检查, 0 error / 0 warn
playground(s1,m1): react 1/2, egaa_v2 1/2, v3_no_repair 2/2, v3_full 2/2
```

## 3. Playground 的边界（必须显式标注）

- `kind=offline_simulation`：确定性模拟，**不是真实模型**，UI 用黄色提示条常驻显示后端 `note`。
- 不调用工具、不写文件、不发提醒，默认零外部副作用。
- 与 Phase D 的真实模型结果（`/api/evaluations`）分开呈现，不混合。

## 4. 测试

`tests/observability/test_studio.py` 5 条：评测索引非空且路径真实、doctor 结构与计数一致、
playground 四策略齐全、子集筛选、未知任务返回空行。

## 4.1 本轮补充

- Memory Notes 支持「加载更多」：50 条/页，`?cursor=最后一条 updated_at`，切换状态自动重置；
- Plan 节点卡展示 `value_from.facts` 与 template，配合 `depends_on` 别名可直接看到组合来源；
- 静态检查：`v-html` 0、`node --check` 0、21 个 section 配平。

## 5. 未完成 / 下一轮

1. **Playground 目前只跑离线 EGAA v3 对照**：尚未接「策略/模型/预算/Memory 开关/故障注入」的完整表单；
   真实模型运行成本高，需要单独预算与确认。
2. **Run Detail 是导航级聚合**，不是独立路由页；URL 仍用 `?tab=`。
3. **Evaluations 页只列结果 JSON**，没有配对统计图（Phase D 数据已够，但图表未做）。
4. 浏览器端未验证（本环境渲染被沙箱拦截）。
