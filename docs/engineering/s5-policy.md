# S5 验收报告：Policy Sandbox

> 目标不是改策略算法，而是证明**换策略不会把安全层换掉**。

---

## 1. Runtime Contract

| 约束 | 实现 | 位置 |
| --- | --- | --- |
| 策略必须继承 `StepPolicy` 且实现 `next_step` | `contract_for_class()` 校验 | `agent/policies/contract.py` |
| 必须有 name + version | 缺失即 `PolicyContractError` | 同上 |
| 配置必须可序列化 | 严格 `json.dumps`（不吞对象） | 同上 |
| 配置冻结指纹 | `sha256(name@version+config)[:16]` | 同上 |
| 运行期注册表 | `react@1`、`egaa@2`；未知/冲突即拒绝 | `agent/policies/registry.py` |
| 引擎开机记录 | 每次 `run_engine` 发 `policy.frozen`（name/version/config/fingerprint） | `agent/engine/runner.py` |
| 非法策略 | 发 `policy.invalid` + error，不静默通过 | 同上 |
| 同 Run 换策略 | `bind_policy` 已禁止（既有） | `agent/harness/runtime.py` |

## 2. 沙箱边界（本轮修掉的真实耦合）

架构测试 `test_policies_do_not_touch_execution_layers`：

- 策略目录**禁止** import：`agent.harness`、`agent.state`、`agent.vault`、`agent.channel`、`agent.admin`
- `agent.tools` 只允许**声明式常量**；禁止 `runtime_specs / routing_executor / registry / blocked`

### 发现并修复

| 位置 | 问题 | 修复 |
| --- | --- | --- |
| `agent/policies/egaa.py:434` | `_observed_status` 直接 `from agent.harness.runtime import current_run` 读账本 | 改为引擎注入的 `ledger_status(tool)` 回调 |
| `agent/policies/egaa.py:384` | `_reconcile_reminder` 直接读 `run.intents` 匹配 operation id | 改为引擎注入的 `ledger_intents()` 回调 |
| `agent/policies/react.py:51` | `from agent.tools import TASK_TOOLS, TOOL_HANDLERS` | **保留**：这是工具 schema/处理器常量，不是执行机构；边界测试显式放行并注明 |

引擎在 `run_engine` 入口注入两个只读回调（`_inject_ledger_status`），没有 Run 时返回空列表，
因此 StateBench 等无账本入口行为不变（35 个 StateBench 测试仍全过）。

## 3. 为什么这算「沙箱」

- 策略手里没有 executor、没有 store、没有 ledger 对象；只有引擎给的两个只读函数。
- 策略返回的 `StepDecision` 必须由引擎执行；引擎的执行口是 `RoutingExecutor`（precondition + 失败分类 + 不可逆封禁），
  与策略名无关。
- 策略配置在 Run 开始时冻结成指纹，写进 trace；换配置必须换 Run。

## 4. 测试

| 用例 | 断言 |
| --- | --- |
| `test_builtin_policies_registered` | react@1 / egaa@2 在注册表 |
| `test_resolve_exact_and_latest` | 精确与最新解析 |
| `test_unknown_policy_raises` | 未知策略拒绝 |
| `test_empty_name_rejected` | 空名拒绝 |
| `test_valid_policy` | 契约字段齐全、sandboxed=true |
| `test_fingerprint_is_stable_and_config_sensitive` | 指纹稳定且随配置变 |
| `test_missing_name_rejected` / `test_non_policy_rejected` | 非法实现拒绝 |
| `test_unserializable_config_rejected` | 配置严格序列化 |
| `test_builtin_classes_satisfy_contract` | 内置策略通过契约 |
| `test_run_engine_emits_policy_frozen` | trace 有 `policy.frozen` 且带 config |
| `test_engine_injects_ledger_callbacks` | 注入 `ledger_status`/`ledger_intents` |
| 架构测试 | 策略不得 import 执行层 |

12 个策略用例 + 架构边界用例全过。

## 5. 边界与未完成

1. **Always Refresh 未注册为运行期策略**：它只存在于 `evals/agentbench/policies.py`，
   是评测基线，不是 QQ/Web 可选策略。强行注册会让评测依赖进入生产路径，故不做。
2. **配置指纹只在 trace 里**：`RunRecord` 还没有 `policy_config` 字段，`/api/runs` 看不到配置；
   需要改账本 schema，留到 S6（Memory 版本化会一起动 schema）。
3. **策略仍可读 `agent.application.*`**（catalog/effects）：这些是领域语义，不是执行机构；
   边界测试按「执行层」而非「一切依赖」划线。

## 6. Go / No-Go

- Go：契约可校验、配置可冻结、策略无法直接触达账本与执行器；真实耦合已拆除且 StateBench 行为不变。
- 遗留：配置进账本（S6）。

结论：**S5 通过**。
