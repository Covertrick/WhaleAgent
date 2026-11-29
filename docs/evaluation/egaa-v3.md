# EGAA v3 离线对照（12 条独立任务）

> 离线确定性模拟：**不是真实模型结果**，n=12，只能看方向，不能与 StateBench v3 并列。
> 目标槽位判定为精确状态比对；`stale` 表示写入过被替换的旧值。

| 策略 | 成功率 | single | multi | post_write_change | irrelevant | stale 写入 | 修复次数 | 步骤 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `react` | 6/12 | 4/4 | 0/4 | 0/2 | 2/2 | 2 | 0 | 28 |
| `egaa_v2` | 6/12 | 4/4 | 0/4 | 0/2 | 2/2 | 2 | 0 | 24 |
| `v3_no_repair` | 10/12 | 4/4 | 4/4 | 0/2 | 2/2 | 2 | 0 | 24 |
| `v3_full` | 12/12 | 4/4 | 4/4 | 2/2 | 2/2 | 0 | 2 | 26 |

## 逐任务结果

| 策略 | 任务 | kind | 通过 | stale | 修复 |
| --- | --- | --- | --- | --- | --- |
| `react` | s1 | single | Y | [] | 0 |
| `react` | s2 | single | Y | [] | 0 |
| `react` | s3 | single | Y | [] | 0 |
| `react` | s4 | single | Y | [] | 0 |
| `react` | m1 | multi | N | [] | 0 |
| `react` | m2 | multi | N | [] | 0 |
| `react` | m3 | multi | N | [] | 0 |
| `react` | m4 | multi | N | [] | 0 |
| `react` | c1 | post_write_change | N | ['12-03'] | 0 |
| `react` | c2 | post_write_change | N | ['alice'] | 0 |
| `react` | i1 | irrelevant_change | Y | [] | 0 |
| `react` | i2 | irrelevant_change | Y | [] | 0 |
| `egaa_v2` | s1 | single | Y | [] | 0 |
| `egaa_v2` | s2 | single | Y | [] | 0 |
| `egaa_v2` | s3 | single | Y | [] | 0 |
| `egaa_v2` | s4 | single | Y | [] | 0 |
| `egaa_v2` | m1 | multi | N | [] | 0 |
| `egaa_v2` | m2 | multi | N | [] | 0 |
| `egaa_v2` | m3 | multi | N | [] | 0 |
| `egaa_v2` | m4 | multi | N | [] | 0 |
| `egaa_v2` | c1 | post_write_change | N | ['12-03'] | 0 |
| `egaa_v2` | c2 | post_write_change | N | ['alice'] | 0 |
| `egaa_v2` | i1 | irrelevant_change | Y | [] | 0 |
| `egaa_v2` | i2 | irrelevant_change | Y | [] | 0 |
| `v3_no_repair` | s1 | single | Y | [] | 0 |
| `v3_no_repair` | s2 | single | Y | [] | 0 |
| `v3_no_repair` | s3 | single | Y | [] | 0 |
| `v3_no_repair` | s4 | single | Y | [] | 0 |
| `v3_no_repair` | m1 | multi | Y | [] | 0 |
| `v3_no_repair` | m2 | multi | Y | [] | 0 |
| `v3_no_repair` | m3 | multi | Y | [] | 0 |
| `v3_no_repair` | m4 | multi | Y | [] | 0 |
| `v3_no_repair` | c1 | post_write_change | N | ['12-03'] | 0 |
| `v3_no_repair` | c2 | post_write_change | N | ['alice'] | 0 |
| `v3_no_repair` | i1 | irrelevant_change | Y | [] | 0 |
| `v3_no_repair` | i2 | irrelevant_change | Y | [] | 0 |
| `v3_full` | s1 | single | Y | [] | 0 |
| `v3_full` | s2 | single | Y | [] | 0 |
| `v3_full` | s3 | single | Y | [] | 0 |
| `v3_full` | s4 | single | Y | [] | 0 |
| `v3_full` | m1 | multi | Y | [] | 0 |
| `v3_full` | m2 | multi | Y | [] | 0 |
| `v3_full` | m3 | multi | Y | [] | 0 |
| `v3_full` | m4 | multi | Y | [] | 0 |
| `v3_full` | c1 | post_write_change | Y | [] | 1 |
| `v3_full` | c2 | post_write_change | Y | [] | 1 |
| `v3_full` | i1 | irrelevant_change | Y | [] | 0 |
| `v3_full` | i2 | irrelevant_change | Y | [] | 0 |

## 结论（受 n=12 限制）

1. **多证据组合**：v2 的 `value_from` 只能绑单事实，multi 全失败；v3 组合在 4 条 multi 上全通过。
2. **写入后变化**：不修复的两组都会留下 stale；v3_full 通过 2 次局部修复清零。
3. **无关变化**：所有策略的重规划次数都是 0 —— 说明「依赖变化才失效」没有被无关状态误触发。
4. **成本**：v3_full 多 2 步（每条变化重写一次），不是免费。
5. **未证明**：是否值得上线，需要真实模型 + 更大样本（Phase D）。
