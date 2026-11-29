# Dreaming Consolidate：规则版 vs LLM 版（12 条人工样本）

> 真实模型（`deepseek-flash`），判定只看最终活跃记忆的「包含/排除/重复数」。
> 这是 Phase B 里唯一能证明「LLM Consolidate 值不值得引入」的实验。

---

## 1. 设计

- 12 条样本，覆盖：纠正、作用域拆分、重复合并、无关变化、否定、时间/负责人/房间更新、
  重复记忆、二次改口、纯约束、多事实。
- 每条的初始记忆用**句子**写入并通过 `extract_claims` 归一化（与规则版同一提取器），
  cursor 设置在种子之后，两边都只处理新语句。
- 判定器（`cases.judge_case`）只检查：
  - `must_contain`：最终活跃内容必须包含；
  - `must_not_contain`：旧值不得残留；
  - `max_active_with`：同一内容最多几条（重复合并）。

## 2. 结果

| 版本 | 通过 | 说明 |
| --- | ---: | --- |
| 规则版（`DreamingPipeline`） | **5/12** | 能处理单句纠正，但无法合并重复、无跨句上下文 |
| LLM 版（`consolidate_llm`） | **10/12** | 合并/纠正/否定都正确 |

成本：12 条共 **5,607 tokens**（平均 467/条；`constraint_add` 没有既有 note，直接 noop、0 token）。

### 失败对照

| 样本 | 规则 | LLM | 原因 |
| --- | --- | --- | --- |
| scope_split | ✗ | ✗ | 规则：新句「还是用 SQLite」没有 key 上下文；LLM：只能改写已有 note，不会**新建**作用域事实 |
| duplicate | ✗ | ✓ | 规则不做重复合并 |
| merge_dupes | ✗ | ✓ | 同上 |
| repeat_conflict | ✗ | ✓ | 规则只看单条新句，二次改口覆盖不了 |
| multi_fact | ✗ | ✓ | 规则只处理单条新句，另一条事实未被保留/校验 |
| constraint_add | ✓ | ✗ | LLM 在「没有既有 note」时直接 noop |

## 3. 实验过程中发现并修复的真实缺陷

规则版 `pipeline` 原先在纠正一个 key 时，会把**同类型的所有 VERIFIED 记忆**都 supersede。
`multi_fact` 样本里改 `database` 连带把 `cache=Redis` 也淘汰了。

已修为「只淘汰同 key」，并加回归测试 `tests/memory/test_supersede_scope.py`。
修复后规则版从 4/12 回到 5/12（`multi_fact` 的 Redis 不再被误伤，但它仍未通过——因为规则没处理第二条新句）。

## 4. 结论与建议

- **不要把规则版直接换成 LLM 版**：
  - LLM 擅长「在既有记忆里合并/纠正/否决」；
  - 规则擅长「从新语句创建新事实/约束」。
- 建议 **hybrid**：LLM 只处理 `merge/supersede`，创建仍走规则提取；两者都写候选、都过来源校验。
- 本次 LLM 版的 2 条失败正好都落在「创建」上，与建议一致。

## 5. 局限

1. n=12，单模型，无配对统计。
2. 判定是子串级（`must_contain`），不比语义等价。
3. 样本是人工构造，不是真实用户日志。
4. LLM 调用未接 Dreaming 预算/重试（单次调用）。

## 6. 下一步

1. 把 hybrid 接进 `pipeline`（feature flag），保持候选/验证/发布路径不变。
2. 用 Phase F 的真实纠正样本替换人工样本，再重跑一次。
