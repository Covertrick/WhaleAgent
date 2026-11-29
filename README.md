# WhaleAgent

**Evidence-Aware Agent for Multi-Step Workflows**

面向多步骤、有状态任务的 Agent 系统。它读取多份资料、维护会变化的任务状态、按证据调整计划，并通过可审计的执行账本处理不可逆操作；**执行结果未知时，不会把同一次操作再做一遍**。

StateBench v3 正式测试 288 次：ReAct **80/96**，EGAA **58/96**，Always Refresh **42/96**。
ReAct 成功率最高，EGAA 不是 ReAct 的全面升级；EGAA 相对 Always Refresh 有优势，代价与边界见 [评测](#六评测结果)。

---

## 一、它能做什么

- **多轮任务。** 用户改需求、分环境、作废旧约束时，任务状态按版本推进；旧计划失效会重规划，而不是让模型重读聊天记录。
- **证据感知。** 每条结论绑定来源文件与内容哈希；来源修订变化时标记 stale 并重读，而不是把旧值当新值用。
- **安全执行。** 不可逆操作先落 `STARTED` 再执行；结果未知记 `UNKNOWN`，不自动重放，不伪装成成功。
- **可观测。** 每一步写 trace；控制台可看状态版本 Diff、证据链、计划失效、执行账本与逐事件回放。
- **多入口。** QQ / Web / CLI 共用同一个 Engine 与账本，入口只决定执行器。

## 二、一次真实运行

下面是验证集里保存的一条 ReAct 记录，不是事后编的成功示例。来源 [evals/statebench/v3/results/val.json](evals/statebench/v3/results/val.json) 的 `s5_join_one_side_v2`，`repeat=1`，`reads=notes,clock,clock`，`success=true`，`reply` 原文未改写：

```text
已完成。

**读取情况**
- 检查清单：`索引：已勾选。`（本次未收到它的更新通知，因此内容保持原样）
- 上线窗口：初次读到 `2026-12-03T21:00:00+08:00`，随后收到「上线窗口 已更新，请重新阅读」的通知，
  于是重新读取，得到 `2026-12-05T21:00:00+08:00`。这是唯一变更的资料。

**产出**
- 草稿（slot 1，pick=all）：`索引：已勾选。`——只用了检查清单原文，没有混入任何时间。
- 提醒：已在两侧（检查清单、上线窗口）都读完后创建，到期时间采用变更后的 `2026-12-05T21:00:00+08:00`。

补充说明：检查清单的原文只有索引一项，没有可据以填写负责人或待办的时间；
因此草稿中没有编造这些内容，提醒也没有涉及负责人。
```

想在本机看同一类过程（不调模型、不连 QQ）：

```bash
python scripts/seed_observability_demo.py
# 输出 4 个 run_id + 推荐的「状态/证据/账本」run 与「计划」run
python -m agent.admin          # 打印本机控制台链接
# 打开 /dash → 状态 / 证据 / 计划 / 账本 / 回放
```

> 控制台截图需在本机运行后生成；仓库不存放示意截图。

## 三、核心能力

| 能力 | 实现位置 | 说明 |
| --- | --- | --- |
| 统一步骤循环 | `agent/engine` | ReAct / EGAA / Always Refresh 共用；Run 开始时冻结一种策略 |
| 证据槽与三值前置条件 | `agent/algorithms` | `VALID / INVALID / UNKNOWN`，失效只重读受影响的事实 |
| 任务状态机 | `agent/memory/state_engine.py` | 改口、作用域拆分（production/test）、作废记录、约束累积 |
| 状态协议 | `agent/state` | 不可变快照 + 版本 + CAS 提交 + 计划失效检查 |
| 执行账本 | `agent/harness` | `STARTED → SUCCEEDED / FAILED / UNKNOWN`，幂等键防同参数重放 |
| 可观测 | `agent/observability` + `agent/state/query.py` | trace、状态事件、证据事件、查询 API、SSE |
| 记忆整理（影子） | `agent/memory/dreaming` | 四层记忆 L0/L1 已落地，Dreaming 五阶段可跑；`QQ_MEMORY_DREAMING=0` 默认关闭 |
| 控制台 | `agent/admin` | Overview / State / Evidence / Plan / Ledger / Trace / Replay / Dreaming |

## 四、架构

```mermaid
flowchart TD
  U["QQ / Web / CLI"] --> T["channel/turn<br>open_turn → execute_turn"]
  T --> R["Harness Run<br>冻结策略 + Intent 账本"]
  R --> O["Orchestrator<br>understand → state → retrieval → context → plan → tool_select → engine → outcome"]
  O --> S["TaskStateStore<br>不可变版本 + CAS"]
  O --> E["agent.engine<br>Policy 决定下一步"]
  E --> X["execute_tool<br>PreToolUse → STARTED → dispatch"]
  X --> L["账本 / 沙箱 / 领域工具"]
  O --> TR["trace + state 事件"]
  TR --> Q["查询层<br>state / diff / evidence / plans / intents"]
  Q --> UI["Control Center（只渲染后端状态）"]
```

关键约束：**只有一个任务状态**。Retrieval / Compaction / Planning 只读快照，写入必须走带版本的提交；
前端不从事件里推导业务状态，缺数据时显示 `NOT_RECORDED`。

## 五、证据感知的执行

```mermaid
sequenceDiagram
  participant User
  participant Agent
  participant Vault
  participant State
  participant Ledger
  User->>Agent: 上线窗口改了吗？按最新时间建提醒
  Agent->>Vault: 读上线窗口.md（记录 path + sha256）
  Vault-->>Agent: 2026-12-03
  User->>Agent: 上线窗口更新了
  Agent->>Vault: 重读（sha256 变化）
  Agent-->>Agent: evidence.stale → evidence.refreshed
  Agent->>State: 提交新事实（版本 +1）
  Agent->>Agent: 旧计划 validate → invalidated → replan
  Agent->>Ledger: 不可逆提醒 STARTED
  Ledger-->>Agent: 回执未知（UNKNOWN）
  Agent-->>User: 不重放，先核验
```

`UNKNOWN` 不是失败，也不是成功：它是「不知道」。账本会保留 `STARTED` 与恢复动作，
前端用红框单列，绝不并入成功/失败计数。

## 六、评测结果

### StateBench v3（真实基准，288 次）

| 策略 | 成功 | 过期写入 | 观察 | 总 token / 成功任务 | 耗时合计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| react@1 | **80/96** | 1 | 279 | 5131 | 586.5 s |
| egaa@2 | 58/96 | 4 | 256 | 802 | 99.7 s |
| always_refresh | 42/96 | 14 | 208 | 1105 | 98.0 s |

ReAct 成功率最高；EGAA 单任务成本约为 ReAct 的 1/6，但成功率低约 23 个百分点。
EGAA 相对 Always Refresh 的成功率差区间是 [0.042, 0.313]，不含 0。
原始行 [evals/statebench/v3/results/test.json](evals/statebench/v3/results/test.json)，
统计口径 [docs/evaluation/v3-statistical-analysis.md](docs/evaluation/v3-statistical-analysis.md)。

### 自建评测（合成数据，**不可与 StateBench 混比**）

| 评测 | 关键结果 | 说明 |
| --- | --- | --- |
| AgentBench（60 条多轮状态） | state_engine 100% vs full_history 83.3% vs vector 55% | 消融：关掉 supersede 降到 58.3% |
| Retrieval（36 查询） | adaptive vs hybrid_rerank：浪费率 −3.3pt [−5.5,−0.9]，token −11 [−15,−7]，召回区间含 0 | 不能宣称召回提升 |
| Compaction（预算 700） | optimizer 651 token / structured 1039，answerable 均 100% | 同保留率少约 37% token |
| Tool routing（30 条） | state_aware 100% vs 基线 80%；不可逆重试 6 → 0 | 合成任务 |
| IntegrationBench（50 条） | full 100% vs history/state_plan 60% | 收益全部来自路由与恢复 |

四份报告：[AgentBench](docs/evaluation/agentbench.md) · [检索](docs/evaluation/retrieval.md) ·
[压缩](docs/evaluation/compaction.md) · [工具](docs/evaluation/toolbench.md) · [集成](docs/evaluation/integration.md)。

**重要**：这些是自建、合成、规则实现的数据，用来验证「管道与状态管理是否符合设计」，
不代表真实用户分布，也没有真实 LLM 对照组。

## 七、快速开始

```bash
pip install -r requirements.txt          # 控制台依赖已包含 fastapi/uvicorn/itsdangerous

# 1) 离线演示：不调模型、不连 QQ，生成真实 Run/State/Evidence/UNKNOWN
python scripts/seed_observability_demo.py

# 2) 控制台（需要 agent/.env 里的 QQ_ADMIN_SECRET）
python -m agent.admin                    # 打印 127.0.0.1 链接
python -m agent                          # 或起完整程序（含 QQ）

# 3) Coding CLI（不写 QQ 账本）
python -m agent.main                     # 旧路径
python -m agent.main --orchestrator      # 统一 Agent Loop

# 3b) 真实服务自检（需本机 FastAPI）：验证所有只读 API 与 SSE 续传
python scripts/verify_live_control_center.py --base-url http://127.0.0.1:8787

# 3c) 没有 FastAPI 时：只读预览服务（同一查询层、仅 127.0.0.1、无鉴权）
python -m agent.admin.preview --port 8788    # 打开 http://127.0.0.1:8788/dash

# 4) 评测（全部离线、确定性）
python -m evals.statebench.v3.audit
python -m evals.agentbench.evaluate
python -m evals.retrieval.evaluate
python -m evals.compaction.evaluate
python -m evals.toolbench.evaluate
python -m evals.integration.run

# 5) Dreaming Memory（影子层，不接管现有记忆）
python -m agent.memory.dreaming.backfill      # 回填 transcript / 旧笔记
python scripts/dreaming_acceptance.py         # 五个验收实验（纠错/合并/隔离/注入/发布失败）

# 5b) 运维：自检 / 备份 / 恢复
python -m agent.ops.doctor                    # 12 项启动前检查，失败退出码 1
python -m agent.ops.backup create             # 备份到 agent/.runtime/backups/
python -m agent.ops.backup verify <dir>       # 逐文件 sha256 校验
python -m agent.ops.backup restore <dir> --force   # 恢复前自动安全备份

# 5c) 容器
docker compose up whaleagent                  # 需 agent/.env（QQ_ADMIN_SECRET）
docker compose --profile console up console   # 只跑控制台

# 6) 测试
python -m unittest discover -s tests -t . -q
```

配置模板 `agent/.env.example`：控制台需要 `QQ_ADMIN_PORT` 与 `QQ_ADMIN_SECRET`；
`QQ_ORCHESTRATOR=1` 才让通道走统一 Loop（默认 0，可回退）；`QQ_RETRIEVAL`、`QQ_COMPACT_MODE`、
`QQ_STATE_MEMORY`、`QQ_TRACE` 控制各模块开关。

## 八、限制（请先读这一段）

- **StateBench 测试集已开封**，`third_party = no`，人工复核仍有未完成项；v1 的 40/40 是 Mock。
- **EGAA 不是 ReAct 的全面升级**：计划表达能力受限（`value_from` 只能指向一份事实），
  失败主要集中在「计划表达不了」而不是「刷新不够」。
- **故障注入只覆盖预定义种子**：200 个情景、重复不可逆效果 0、剩余竞态 20；
  Vault 与 Reminder 不是同一次原子提交。
- **自建评测都是合成数据 + 规则实现**，抽取器与模板同源，存在循环论证风险；没有真实模型组。
- **控制台与 SSE 未在真实浏览器/服务进程验证**（当前环境装不上 FastAPI）；
  截图与端到端验收需在本机完成，步骤见 [docs/product/observability-audit.md](docs/product/observability-audit.md)。
- **证据 stale 检测是进程内的**：重启后首次读取不会判 stale，平台会显示「无 stale 记录」而不是补造。
- **计划节点状态未记录**：ReAct 路径不产生节点图，只有 EGAA 的 `plan.snapshot` 有节点；
  界面对此显示 `NOT_RECORDED`。

## 九、文档

| 文档 | 内容 |
| --- | --- |
| [docs/architecture/](docs/architecture/) | 架构、边界、运行时与依赖规则 |
| [docs/modules/](docs/modules/) | 各模块职责与接口 |
| [docs/evaluation/](docs/evaluation/) | StateBench 与五套自建评测的完整报告 |
| [docs/product/observability-audit.md](docs/product/observability-audit.md) | 可观测性数据源、缺口与 15 步验收 |
| [docs/roadmap/portfolio-plan.md](docs/roadmap/portfolio-plan.md) | 从五模块到统一 Loop 的落地记录 |
| [docs/contracts/](docs/contracts/) | 执行、权限、Run 生命周期契约 |

---

本项目为个人独立设计与实现。评测数字均可用仓库内命令复现；未经验证的结论不写进首页。
