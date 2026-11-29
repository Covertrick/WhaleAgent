# Phase F：连续 7 天真实使用验证协议

> 本轮交付**协议 + 采集器**，并做了一次真实数据干跑。
> **真实 7 天执行 = BLOCKED**（本环境没有 QQ/NapCat 通道，也没有真实用户）。

---

## 1. 目标与样本量

| 项 | 目标 |
| --- | ---: |
| 连续天数 | 7 |
| 交互轮次 | ≥ 200 |
| 跨会话任务 | ≥ 30 |
| 记忆纠正（用户改口/纠正） | ≥ 20 |
| 多工具任务 | ≥ 10 |
| 重复不可逆操作 | **0（硬门禁）** |
| UNKNOWN 被误报为成功 | **0（硬门禁）** |

## 2. 每日流程（10 分钟）

```bash
# 1) 采集当日指标（按本地时区切日）
python -m agent.observability.daily_report --date 2026-11-29 > day.json

# 2) 人工补两项采集器无法判断的（见 §4）
# 3) 记录失败样本：任务、预期、实际、trace 路径
# 4) 当日结束前确认：重复不可逆 = 0
```

## 3. 指标定义（全部标来源与分母）

| 指标 | 定义 | 来源 |
| --- | --- | --- |
| 交互轮次 | 当日 `runs.total`（按 kind 拆分） | `harness/runs/*.json created_at` |
| 任务成功率 | `succeeded / total`，分母写进 JSON | 同上 `status` |
| 记忆错误 | 当日 `SUPERSEDED + DISPUTED` note 数 | `dreaming.db notes.updated_at` |
| 计划失效 | 当日 `plan.invalidated` 事件数 | trace |
| UNKNOWN 回执 | 当日账本 `status=unknown` intent 数 / 总数 | ledger |
| 服务异常 | `failed/aborted` Run 数 | ledger |
| 后台 Dreaming 成本 | 当日 `dreams.manifest.token_cost` 之和 | `dreaming.db dreams` |
| 检索错误 | **未采集**（null + reason） | — |
| 不必要的模型调用 | **未采集**（无法自动判定） | — |

## 4. 必须人工标注的两项

1. **检索错误**：RAG 返回了不相关/过期资料，但 Agent 仍完成了任务时，采集器看不出来。
   记录格式：`run_id, query, 返回内容摘要, 期望内容`。
2. **不必要的模型调用**：本可一次工具调用完成、却多轮询问。记录 `run_id + 轮数 + 原因`。

## 5. 失败分类（每天归档）

| 类别 | 判定 |
| --- | --- |
| 记忆错误 | 采用旧值/错误作用域，且 trace 里能定位到来源 |
| 检索错误 | 资料存在但没被召回，或召回了过期版本 |
| 计划失效 | 无关状态变化导致重规划（应记录为缺陷） |
| 回执未知 | `status=unknown` 且没有正确告知用户 |
| 重复不可逆 | 同一提醒/写入执行两次（**硬门禁**） |
| 服务异常 | 进程崩溃、SQLite 锁、连接失败 |

## 6. 干跑证据（2026-11-29，真实数据）

```
runs.total = 4, succeeded = 3, success_rate = 0.75
by_kind = { demo: 4 }
intents.total = 1, unknown = 1
```

说明：

- 采集器能正确按**本地时区**切日（第一版用 UTC，导致当天 0 条，已修）；
- demo Run 被归到 `demo`，**没有**混进 production；
- production 当日为 0 —— 这正是「没有真实用户」的证据，不是坏数据。

## 7. 验收标准（7 天后）

1. 7 天都有 `day.json`，无缺日；
2. 重复不可逆 = 0、UNKNOWN 误报 = 0；
3. 成功率按 kind 报告，production 单独给出分母；
4. 至少 20 条记忆纠正与 10 条多工具任务有原始 trace；
5. 失败样本全部归类，且能回溯到 run_id。

## 8. 当前状态

| 项 | 状态 |
| --- | --- |
| 协议 | ✅ 本文 |
| 采集器 `daily_report.py` | ✅ 4 条测试 + 真实干跑 |
| 真实 7 天执行 | **BLOCKED**：无 QQ/NapCat 通道、无真实用户 |
| 生产指标 | 当日 production = 0，不能对外宣称成功率 |
