# Phase B：Dreaming Memory 最小闭环

> 本轮把「只有版本管理」推进到「四层各有实现 + 异步 Worker + 安全护栏」。
> 仍不是完整 Dreaming：LLM Consolidate、动态晋升/降级、Memory Center 四层 UI 未完成。

---

## 1. 已完成

| 能力 | 实现 | 证据 |
| --- | --- | --- |
| L2 Representations | `representations.py`：按 type 聚合 VERIFIED notes，页面每行带 `[note_id]` | demo owner 真实生成 `projects/demo/project_fact.md`（3 条） |
| 页面健康检查 | `health()`：失效 `[[link]]`、孤儿页（无链接）、无来源页 | 真实结果：1 页，0 broken，1 orphan，0 unsourced |
| 删除传播 | `delete_propagation()`：受影响页置 `stale=1`，清来源后重建 | 10 条测试含删除后页面不再包含该 note |
| L3 每 Run 注入记录 | `injected_runs` 表 + `record_injection()`；`open_turn` 冻结时写入 | `/api/memory/runs/{run_id}` |
| L3 每行注入来源 | `injected_items(version_id,note_id,reason,score)`；`build_injected` 写入选入原因 | `/api/memory/injected` 返回 `items`；真实 demo 版本 3 条 / 28 token |
| 异步 Worker | `worker.py`：后台线程 + 队列 + 单次预算 + 失败隔离 | 测试：enqueue 后状态 `published`、version `memory_v1` |
| 调度触发 | `scheduler.py`：pending ≥ 阈值（默认 10）或 pending>0 且空闲 ≥60m；受 `QQ_MEMORY_DREAMING` 保护 | 测试：3 条不触发、12 条触发、空闲触发、开关关闭不触发 |
| Conflict Review | `GET /api/memory/conflicts`：DISPUTED + 双方来源 | 测试：标记 DISPUTED 后能列出 sources |
| 版本 Diff | `GET /api/memory/diff?from=&to=`：added/removed/changed | 测试：状态变化被识别；缺快照返回 `recorded=false` |
| Prompt Injection 防护 | `sanitize.py`：中英文「忽略以上指令 / system: / 你现在是」等模式，逐行剔除 | 测试：恶意行被移除、正常行保留 |
| 多租户 | `representations` 带 `tenant_id`，查询强制过滤 | 测试：tenant-a 建的页在 tenant-b 查不到 |
| 删除 API | `POST /api/memory/notes/{id}/delete`：归档 + 传播 | 服务端路由已加 |

## 2. 真实接口校验（preview 8791）

```
/api/memory/representations → recorded=True, owner=demo, pages=1
/api/memory/versions        → recorded=True, owner=demo
/api/memory/overview        → recorded=True
health                      → {'pages': 1, 'broken_links': [], 'orphans': [...], 'unsourced': []}
```

## 3. 测试

`tests/memory/test_phase_b.py` 10 条：页面构建、来源、健康检查（失效链接 / 无来源）、
删除传播、租户隔离、注入清洗（移除 + 保留）、Worker 队列、注入记录读写。

全仓回归见提交时结果（本轮 429 通过）。

## 4. 明确未完成（Phase B 剩余）

| 项 | 现状 | 影响 |
| --- | --- | --- |
| LLM Consolidate | 规则版（`extract_claims` + 偏好行） | 真实对话里的改写/合并/纠错覆盖不足 |
| L3 动态晋升/降级 | 只有固定预算裁剪 | 长期不用记忆不会自动降级，重要记忆不会自动晋升 |
| 每行注入来源 | ~~只记录版本与 token 总数~~ 已补 `injected_items`；UI 显示 reason/score/content | — |
| Memory Center 四层 UI | 只有 Notes/Dreams/Injected/Versions | 看不到 Wiki 页、Diff、Conflict |
| 调度触发 | Worker 需手动 enqueue | 没有「新增 10 会话触发」「每日空闲」 |
| 删除传播到 L0 | 只归档 note + 重建页 | 原始 transcript 不删除（合规要求需单独实现） |
| 注入防护评估 | 仅模式匹配 + 单测 | 没有红队语料与误杀率 |
| LLM Consolidate | **已接 hybrid**：规则创建 + LLM 合并/纠正，QQ_MEMORY_CONSOLIDATE=llm 开启 | 默认 rules，避免成本与不确定性 |
| 动态晋升/降级 | ccess.touch 记访问、ccess.decay 降权，Injected 按 score 排序 | 参数（30 天/0.8）未经真实数据校准 |

## 5. Go / No-Go

- Go：L2/L3/Worker/删除传播/租户隔离/注入清洗均有实现与测试，接口可查真实数据。
- No-Go 项：LLM Consolidate 与 Memory Center 四层 UI 未完成，Phase B 不能整体标 PASS。

结论：**Phase B 部分完成（B1）**；下一轮先做 Memory Center 四层 UI + 每行注入来源，
再评估是否值得引入 LLM Consolidate（需先用 C/D 的评测证明收益）。
