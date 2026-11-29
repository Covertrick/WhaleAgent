# 阶段 Go/No-Go 记录

> 每个阶段一次明确决策。**BLOCKED 不写成 PASS**；Go 只对「已完成的范围内」有效。
> 证据见 [v1.0-status.md](v1.0-status.md) 与各阶段文档。

---

## Phase A — 工程收口

**决策：No-Go（RC Gate 未过）**

| 理由 | 证据 |
| --- | --- |
| 10 项 Gate：2 PASS / 1 PARTIAL / 7 BLOCKED | [v0.9.0-rc.1.md](v0.9.0-rc.1.md) |
| 阻塞均为环境级：FastAPI 不可安装、无浏览器、无 Docker daemon、无 workflow scope、无 QQ 通道 | 同上 §6 |
| 已 PASS 的两项可重放：pyright 0/0（新模块）、备份演练 135/135 | `python -m scripts.backup_drill` |

**重新评估条件**：7 个 BLOCKED 中至少 6 个转为 PASS，且 PARTIAL 补齐生产鉴权。

---

## Phase B — Dreaming Memory

**决策：Go（范围受限）**

| 已交付 | 证据 |
| --- | --- |
| L0–L3、Worker、调度、版本化、回滚、删除传播、多租户、Diff/冲突、PII 脱敏、分页、按需 hybrid | 553 测试；[phase-b-memory.md](phase-b-memory.md) |

**限制条件**：

1. 衰减参数（30 天 / 0.8）**未经真实数据校准**，Phase F 前不得宣称「自适应」；
2. 注入防护留出集仅 4/5，规则版**不是可靠防线**；
3. hybrid 默认关闭。

**No-Go 的部分**：把 Dreaming 说成「已完成自适应记忆系统」——它还不是。

---

## Phase C — EGAA v3 规划研究

**决策：研究 Go / 执行接入 No-Go（待 ADR 批准）**

| 范围 | 结论 |
| --- | --- |
| 12 任务离线对照（v3 12/12 vs v2 6/12） | Go（原型层结论，且样本小） |
| 有界 ReAct 回退接入运行时 | Go（3 条测试） |
| 只读 PlanNode | Go（`QQ_PLAN_NODES`，不影响执行） |
| 组合/证据图/动作校验影响执行 | **No-Go**：ADR 0001 未批准，且数据集饱和测不出差异 |

---

## Phase D — WhaleBench

**决策：工具 Go / 泛化结论 No-Go**

| 范围 | 结论 |
| --- | --- |
| 300 条三分冻结 + 独立判定器 | Go |
| 真实模型跑通（flash 180/180、chat 174/180） | Go |
| 配对统计工具 | Go（n=180：p=0.031，diff −3.33pp，CI [−6.11, −1.11]） |
| 「双模型泛化验证通过」 | **No-Go**：flash 在 test 上 180/180（天花板），差异仅 3.33pp 且 6 条失败全在 dynamic_state；统计显著不等于能力泛化 |
| Dreaming 端到端成本 | **No-Go**：只测了整理成本，未接入评测 |

---

## Phase E — Studio

**决策：Go（浏览器验收除外）**

| 范围 | 结论 |
| --- | --- |
| 6 组导航 + 3 新页 + Run 聚合 | Go |
| 15 个只读接口 HTTP smoke | Go（全 200、无 500） |
| 页面渲染 / 交互 / 截图 | **BLOCKED**：Playwright 与 Chromium 均 `spawn EPERM` |

---

## Phase F — 连续 7 天真实使用

**决策：No-Go（未执行）**

| 项 | 状态 |
| --- | --- |
| 协议 + 每日采集器 | Go（4 条测试 + 真实干跑） |
| 7 天执行 | **BLOCKED**：无 QQ 通道、无真实用户 |
| 2026-11-29 快照 | 仅 4 条 demo Run，**不能当验证** |

**重新评估条件**：连续 7 天有 production 数据，两个硬门禁为 0。

---

## 汇总

| 阶段 | 决策 |
| --- | --- |
| A | **No-Go** |
| B | Go（受限） |
| C | 研究 Go / 执行 No-Go |
| D | 工具 Go / 泛化 No-Go |
| E | Go（浏览器除外） |
| F | **No-Go** |

**整体**：v1.0 **未达成**；RC tag 不创建。
