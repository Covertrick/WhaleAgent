# S4 验收报告：Runtime Metrics

> 所有指标来自真实事件，`source` 字段写死到具体字段；未埋点的返回
> `recorded=false` + `value=null`，不把「没测」显示成 0。

---

## 1. 指标与来源

窗口：最近 40 条 Run，14 条 intent（`collect(limit=40)` 实际输出）。

| 指标 | 值 | 单位 | 来源 |
| --- | ---: | --- | --- |
| runs_total | 40 | runs | `harness/traces` |
| run_success_rate | 0.775 (31/40) | ratio | `run.finish.status == succeeded` |
| tool_success_rate | 0.500 (19/38) | ratio | `tool.end.outcome == succeeded` |
| unknown_intent_rate | 0.500 (7/14) | ratio | `ledger.intents[].status == unknown` |
| recovery_coverage | 1.000 (7/7) | ratio | `ledger.intents[].recovery`（仅 unknown） |
| stale_plan_rate | 0.206 (7/34) | ratio | `plan.invalidated / 有 plan 阶段的 Run` |
| model_latency_ms p50/p95/p99 | 0 / 156 / 172 | ms | `model.step.latency_ms`（90 样本） |
| tool_latency_ms p50/p95/p99 | 0 / 31 / 46 | ms | `tool.end.latency_ms`（38 样本） |
| stage_state_ms p95 | 14 | ms | `stage.end[state].duration_ms` |
| stage_plan_ms p95 | 0 | ms | `stage.end[plan].duration_ms` |
| scripted_model_steps | 90 / 90 | steps | `model.step.llm_calls == 0` |
| total_tokens | recorded=false | tokens | `run.finish.total_usage`（窗口内全 0） |

### 必须说明的窗口性质

**90 条 model.step 全部是脚本化模型（`llm_calls=0`）**，所以：

- `model_latency_ms` 是进程内开销（p95 156ms），**不能当作真实 LLM 延迟**；
- `total_tokens` 全为 0，指标如实标 `recorded=false`，没有用 0 冒充；
- 想看真实模型指标，必须跑真实模型窗口（本环境没有 API Key）。

## 2. 未埋点指标（不伪装）

| 指标 | 状态 | 原因 |
| --- | --- | --- |
| `sqlite_lock_waits` | `recorded=false` | S2 只设了 `busy_timeout`，没有计数器 |
| `sse_disconnects` | `recorded=false` | preview 只捕获异常，没有计数 |

这两项在 API 里保留 key 和 `reason`，前端可以直接显示「未采集」。

## 3. 接口与实现

| 位置 | 内容 |
| --- | --- |
| `agent/observability/runtime_metrics.py` | `compute_metrics()`（纯函数，可单测）+ `collect()`（读真实存储） |
| `GET /api/metrics/runtime?limit=N` | 正式服务，operator 鉴权 |
| preview 同名路径 | 只读预览 |

分位数用 nearest-rank：P50 对 2 个样本取较低值，P99 取最大值；测试里固定了这个口径。

## 4. 测试

| 用例 | 断言 |
| --- | --- |
| `test_nearest_rank` | P50/P99 与空集 |
| `test_rates_and_latencies` | 成功率、工具率、UNKNOWN 率、恢复覆盖、stale plan、P50/P99 |
| `test_empty_window_marks_unrecorded` | 空窗口 `recorded=false` |
| `test_uninstrumented_metrics_are_null_not_zero` | 锁等待/SSE 断连为 null + reason |
| `test_sources_are_labelled` | 每个指标带 source |
| `test_zero_denominator_is_null` | 分母 0 时 value=null |
| `test_scripted_model_steps_are_counted` | 脚本化步数可识别 |

7 个用例全过。

## 5. 边界

1. **没有持续采集器**：`collect()` 是按需扫描最近 N 条 trace，不是常驻聚合；窗口变了数字就变。
2. **没有历史留存**：指标不入库，无法画时间序列。
3. **模型延迟不代表真实 LLM**（见上）。
4. **P99 在 90 样本下意义有限**，报告里同时给了样本数。

## 6. Go / No-Go

- Go：指标可追溯到具体事件字段，未埋点项诚实标记，纯函数可单测。
- 遗留：常驻采集与时间序列属 S7（运维）范围；真实模型窗口需真实 API Key。

结论：**S4 通过（窗口受限）**。
