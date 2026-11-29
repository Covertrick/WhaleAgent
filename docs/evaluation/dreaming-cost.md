# Dreaming 成本：按需触发前后

> 真实模型 `deepseek-flash`；`QQ_MEMORY_CONSOLIDATE=llm`。
> 规则版（默认）在任何场景都是 0 token。

| 场景 | tokens | 耗时 | LLM 状态 | LLM ops |
| --- | ---: | ---: | --- | ---: |
| no_conflict | 0 | 149 ms | skipped | 0 |
| correction_rules_handled | 0 | 139 ms | skipped | 0 |
| duplicate | 462 | 2013 ms | applied | 1 |

## 结论

- 无冲突/重复候选时，hybrid **跳过模型调用**（tokens=0）；
- 简单纠正被规则版处理完，LLM 同样跳过（0 token）——钱只花在规则做不了的合并/冲突上；
- 只有「同内容重复」或「规则未处理的同 key 冲突」时才付费；
- 之前一次无冲突批次仍花 1,217 tokens 的浪费已消除。

## 边界

1. 候选检测是规则式的：只识别同内容重复、同 key 不同值；
2. 语义等价（如 `DB` 与 `database`）检测不到，会漏触发；
3. 三个场景只有 duplicate 触发调用，样本小；未计重试；
4. 评测（WhaleBench）本身仍未开 Dreaming。
