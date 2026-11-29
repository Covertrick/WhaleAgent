# S2 验收报告：Reliability Engineering

> 本阶段修复审计中的 P0-1（跨进程 CAS）、P0-2（封禁集合）、P1-1（seq 归零）、
> P1-2（SQLite 并发），并建立故障注入测试。所有数字来自 `tests/reliability` 的实际运行。

---

## 1. 修复

| 审计项 | 修复 | 位置 |
| --- | --- | --- |
| P0-1 跨实例 CAS 失效 | `commit()` 先取**跨进程文件锁**，再重读磁盘最新快照比较版本；不一致即 `StateConflict`，不写任何东西 | `agent/state/store.py`（`_file_lock`、`_commit_locked`） |
| P0-1 附带 | `create()` 也走文件锁 + 磁盘判重，避免两个进程同时建同一 task | 同上 |
| P1-1 seq 重启归零 | `_ensure_loaded` 读取 `events/*.jsonl` 最大 seq 写回 `_seq` | 同上（`_read_max_seq`） |
| P0-2 封禁集合只在内存 | 新增 `PersistentBlockedSet`，`add` 即落盘（tmp+fsync+replace）；Orchestrator 按 task 懒加载 | `agent/tools/blocked.py`、`agent/orchestrator.py` |
| P1-2 SQLite 无超时/WAL | 新增 `agent/db.py`：`busy_timeout=5000` + `journal_mode=WAL` + `synchronous=NORMAL`；7 处文件型连接全部改道 | `agent/db.py` 等 7 个文件 |
| 写盘失败被吞 | `_append_snapshot` 改为失败抛错，且**先落盘后更新内存**，避免「报成功但没写」 | `agent/state/store.py` |
| 源码卫生 | 清掉 9 个文件里的 UTF-8 BOM（`ast.parse` 会因此失败） | 见 commit |
| 防回归 | 新增 `test_source_hygiene.py`：agent/tests/scripts 全量无 BOM 且可 parse | `tests/architecture/` |

## 2. 可靠性矩阵（11 场景）

| # | 场景 | 覆盖 | 测试 |
| --- | --- | --- | --- |
| 1 | Process Crash（STARTED 后崩溃） | ✅ | `test_started_intent_becomes_unknown_and_not_replayed` |
| 2 | Thread Crash | ⚠️ 不适用：状态提交与账本写入都是同步路径，没有独立线程工作单元；失败即异常上抛 | — |
| 3 | SQLite Busy | ✅ | `test_second_writer_waits_instead_of_failing`（0.4s 持锁，第二个写等待后成功） |
| 4 | Disk Write Failure | ✅ | `test_disk_failure_does_not_advance_memory`（抛 OSError，内存版本仍是 v1） |
| 5 | Concurrent CAS | ✅ | `test_cross_instance_cas_blocks_second_writer`（磁盘版本恰为 [1,2]） |
| 6 | Duplicate Event | ✅ | `test_seq_continues_after_restart`（seq 严格递增且不重复） |
| 7 | Network Timeout | ❌ 未覆盖：属模型客户端，本阶段未引入网络调用 | — |
| 8 | Tool Timeout | ✅ | 既有 `tests/state/test_routing_executor.py`：UNKNOWN + irreversible → stop + 封禁 |
| 9 | Receipt Persistence Failure | ✅ | `test_receipt_persistence_failure_keeps_started`（save 抛错 → 重载仍 STARTED → 恢复成 UNKNOWN） |
| 10 | SSE Disconnect | ⚠️ 代码已捕获 `BrokenPipeError/ConnectionResetError`，但没有自动化断言 | 待补 |
| 11 | Restart Recovery | ✅ | 场景 1/9 均经 `recover_open_runs()` 验证 |

## 3. 关键验证（对应任务要求）

| 要求 | 结果 |
| --- | --- |
| STARTED 后崩溃 | 恢复为 UNKNOWN，intent 数仍为 1（不新增、不重放） |
| 外部成功但回执未落盘 | 保存失败不伪造成功；重载仍是 STARTED，随后恢复 UNKNOWN |
| UNKNOWN 不自动重放 | 既有一轮内拦截 + 新增跨重启封禁集合 |
| 旧 State Version 不能覆盖新版本 | 跨实例 CAS 抛 `StateConflict`，磁盘无重复版本 |
| 重复 Event 不产生重复效果 | seq 唯一；transcript 以 `source_ref` 幂等 |
| 重启后正确恢复 | seq 续接、状态从快照重建、封禁集合从磁盘加载 |
| 无法确认的结果保持 UNKNOWN | 未把 UNKNOWN 映射为成功/失败 |

## 4. 剩余风险

1. **文件锁在 NFS/网络盘上不可靠**：`msvcrt.flock` 语义只在本地文件系统成立；跨机器部署需换
   SQLite 单写或外部锁。已在代码注释标注。
2. **事件写入失败只记日志**：快照是提交点，事件失败会导致「状态有、轨迹缺」；S3 的完整性
   审计器会把这类空洞标出来。
3. **SSE Disconnect 无自动化断言**：留给 S3（SSE 补偿）一起做。
4. **Network Timeout** 未覆盖：模型请求超时不在本阶段范围。

## 5. Go / No-Go

- Go：两个 P0 已修并有可复现测试；SQLite 并发等待生效；重启恢复三条路径均覆盖。
- 遗留：SSE 断连与网络超时为已知缺口，不阻塞 S3（事件协议与完整性检查正是补这两块的地方）。

结论：**S2 通过（有条件）**，条件 = S3 补齐 SSE 断连断言与事件空洞审计。
