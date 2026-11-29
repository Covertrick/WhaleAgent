# Dreaming 成本实测

> 同一批 20 条事件，规则版 vs hybrid（LLM 合并/纠正）。真实模型 `deepseek-flash`。

| 模式 | tokens | 耗时 | 状态 | LLM ops |
| --- | ---: | ---: | --- | ---: |
| rules | 0 | 702 ms | published | None |
| llm | 1217 | 4337 ms | published | 0 |

折算：约 **61 tokens / 条新事件**（20 条样本，一次批量调用，未含重试）。

## 边界

1. 这是 Dreaming 整理成本，不是 WhaleBench 端到端成本；评测本身未开 Dreaming。
2. 20 条事件样本小，且全部是同类事实（database），真实分布可能更贵。
3. 未计失败重试；hybrid 默认关闭（`QQ_MEMORY_CONSOLIDATE=rules`）。
4. 本样本同一 key（database），LLM 未产生合并/纠正（ops=0），成本仍照付。
