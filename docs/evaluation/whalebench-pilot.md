# WhaleBench Pilot（20 条，真实模型）

> 这是 **Pilot**，不是冻结测试集。任务措辞在 flash 模型上迭代了 3 轮（见 §3），
> 因此 flash 的 20/20 **不能**当作泛化结果；`deepseek-chat` 只跑了一次，19/20。

---

## 1. 设计

- 20 条任务，7 类：memory / multi_step / dynamic_state / tool_selection / compaction / recovery / composite。
- 工具：`read_note` / `write_note` / `schedule_reminder` / `search`，模拟环境，无真实外部副作用。
- 判定：`judge.py` 只比对最终环境状态（文件内容、提醒列表、重复不可逆），不看模型说了什么。
- 模型：真实 API（`deepseek-flash`、`deepseek-chat`），`temperature=0`，`max_rounds` 6–8。
- token：通过 `llm.set_usage_hook` 采集真实 usage，不是估算。

## 2. 结果

| 模型 | 通过 | token 合计 | 平均 token/任务 |
| --- | ---: | ---: | ---: |
| `deepseek-flash`（v3 措辞） | **20/20** | 66,398 | 3,320 |
| `deepseek-chat`（同样措辞，只跑一次） | **19/20** | 50,212 | 2,511 |

失败样本（chat）：

```
cmp_3  reminders expected=[('alice', '2026-12-06 09:00')]
       actual=[('提醒 alice', '2026-12-06 09:00')]
```

—— 目标写的是「用 owner 名字创建提醒」，模型加了「提醒」前缀。这是**任务措辞歧义**，
不是模型没做对；冻结测试集必须写成「标题严格等于该值」。

## 3. flash 的三轮迭代（必须披露）

| 轮 | 通过 | 修的歧义 |
| --- | ---: | --- |
| v1 | 15/20 | 4 条「写整行 vs 只写值」、1 条提醒未创建 |
| v2 | 18/20 | 修前缀与提醒标题措辞后，剩 2 条同因 |
| v3 | 20/20 | 最后 2 条措辞明确后全过 |

这 3 轮是在同一批 20 条上做的，属于 **dev 集调参**。因此：

- 20/20 **不能**声称模型在 WhaleBench 上 100%；
- 下一阶段必须另建冻结测试集（Phase D 要求：300 条，pilot → dev → frozen）。

## 4. 成本与延迟（实测）

| 模型 | token | 平均轮数 | 平均耗时 |
| --- | ---: | ---: | ---: |
| flash | 66,398 | 4.0 | 约 4.5s/任务 |
| chat | 50,212 | 3.6 | 约 4.2s/任务 |

未计入 Dreaming 后台 token（本轮 Dreaming 未在评测中启用，`QQ_MEMORY_DREAMING=0`）。

## 5. 局限性

1. **同 provider 两个配置**（flash/chat），不是两个独立厂商。
2. 20 条 pilot 被迭代过，chat 未迭代；两者不可直接比「模型优劣」。
3. 工具是模拟环境，不代表真实 QQ/Vault 延迟与失败率。
4. 无配对统计（n=20，且 flash 经过调参），不报置信区间。

## 6. 下一轮（Phase D 继续）

1. 冻结 20 条 pilot（保留当前 manifest 与结果 JSON）。
2. 新建 300 条：开发集 100 + 冻结测试集 200；测试集一次性开封。
3. 双模型各跑一次，配对 bootstrap 报区间；失败样本单独归档。
4. 计入 Dreaming 后台成本（开启 `QQ_MEMORY_DREAMING=1` 的对照）。
