# S6 验收报告：Memory 版本化接口

> 不重写 Memory 库。复用 `memory_versions / memory_pointers / note_snapshots / injected_versions`，
> 只给 `memory_versions` 加一列 `status`（`candidate` / `published`）。

---

## 1. 接口

| 函数 | 作用 | 副作用 |
| --- | --- | --- |
| `freeze(db, owner, transcript_cursor)` | 读当前 cursor / memory 版本 / 注入版本 | 只读 |
| `stage(db, owner, dream_id)` | 写候选版本 + 快照 | **不动指针** |
| `publish(db, owner, version)` | 校验候选存在 → 置 published → 移指针（单事务） | 原子切换 |
| `rollback(db, owner, version)` | 按快照恢复 note 状态 + 指针 | 不删任何版本 |
| `describe(db, owner)` | 最近 20 个版本及状态 | 只读 |

Dreaming 管线的 `_publish` 现在走 `stage → publish`，行为与之前一致，但中间态可观测。

## 2. Run 启动冻结

`channel/turn.py::_freeze_memory` 在 `open_turn` 建完 Run 后：

1. 若 `MEMORY_DIR/dreaming.db` 存在，读 `cursor:{owner}`；
2. `versions.freeze(...)` 得到 `{owner_id, transcript_cursor, memory_version, injected_context_version, notes}`；
3. 写入 `RunRecord.memory_snapshot` 并持久化。

`GET /api/runs/{id}` 现在返回 `memory_snapshot`。没有 Dreaming 库时字段为空 dict，不影响旧 Run。

## 3. Schema 变更

```sql
ALTER TABLE memory_versions ADD COLUMN status TEXT NOT NULL DEFAULT 'published';
```

- 只加列，不改表、不迁移数据；旧行默认 `published`，与既有指针一致。
- `CREATE TABLE` 同步加上该列，新库直接一致。
- 没有备份就迁移的禁令：本变更不删除、不重写任何行，回滚只需忽略该列。

## 4. TaskState 隔离（硬约束）

测试 `test_rollback_does_not_touch_task_state`：

1. 建 TaskState 并提交到 v2；
2. 执行 Memory 回滚；
3. 断言 TaskState 仍是 v2。

Dreaming/版本化代码里不出现 `agent.state` 的写路径（只有测试引用）。

## 5. 测试

| 用例 | 断言 |
| --- | --- |
| `test_freeze_reads_current_versions` | cursor / memory / injected 三项齐全 |
| `test_stage_does_not_move_pointer` | 候选存在、指针不动 |
| `test_publish_moves_pointer` | 发布后指针指向候选 |
| `test_rollback_restores_notes_and_pointer` | note 状态与指针都回到 v1 |
| `test_rollback_does_not_touch_task_state` | TaskState 版本不变 |
| `test_memory_snapshot_roundtrip` | RunRecord 新字段可持久化/读回 |

6 个用例全过；全仓 **402 个测试通过**。

## 6. 边界与未完成

1. **注入上下文没有版本指针**：`injected_versions` 只有「最新」，`rollback` 不回滚注入内容；
   控制台会显示“版本已回滚但 injected 仍是旧的”这一不一致，属已知缺口。
2. **没有并发 Dreaming 锁**：两个进程同时 stage 会拿到不同的 `memory_vN`，但只有最后 publish 的生效；
   候选版本会残留（无 GC）。
3. **候选没有 TTL/清理**：`stage` 后不 publish 会留下孤儿版本。
4. **`memory_snapshot` 只在 open_turn 冻结**：直接调用 `runtime.start_run` 的入口（评测/脚本）不会冻结。

## 7. Go / No-Go

- Go：冻结 / 候选 / 原子发布 / 回滚四条路径都有测试；TaskState 隔离有断言；schema 只加列。
- 遗留：注入版本指针、候选清理、并发锁，属 S7/S8 运维范围。

结论：**S6 通过（有条件）**，条件 = S7 的运维工具需能列出并清理孤儿候选。
