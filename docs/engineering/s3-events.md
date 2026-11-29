# S3 验收报告：统一事件与完整性检查

> 不新建第四套事件存储。三套现有事件保持原样，新增**只读统一视图**与
> **完整性审计器**，并用真实历史数据跑了一遍。

---

## 1. 现有事件流审计

| 流 | 写入方 | 关键字段 | 序号语义 | 保留 |
| --- | --- | --- | --- | --- |
| Trace JSONL | `observability/trace_store.py` | `seq, type, ts, trace_id, run_id` + 任意 payload | 每条 trace 内单调；重启用 `start_seq` 续接 | 无轮转（P2-1） |
| State events JSONL | `state/store.py` | `run_id, seq, ts, type, task_id, state_version, payload` | 每条 run 单调；S2 已修重启归零 | 无轮转 |
| transcript_events | `memory/dreaming/transcripts.py` | `event_id(sha), tenant, owner, session, run, seq, type, ts, source_kind/ref` | 按 `source_ref` 幂等 | SQLite |

**没有合并存储**：三者的生命周期与所有者不同（Run 账本 / 任务状态 / 长期记忆），
强行合并会造出第二套租户与事务边界。统一发生在**读取侧**：

```
trace ─┐
state ─┼─► run_events()（已存在）─► /timeline、Replay
       │
       └─► audit_records()（新增）─► /integrity
```

## 2. 完整性检查项

| 代码 | 等级 | 含义 |
| --- | --- | --- |
| `trace.duplicate_seq` / `state.duplicate_seq` | error | 重复序号（写入交错） |
| `trace.seq_gap` | warn | 缺号，可能丢写 |
| `state.version_regression` | error | 状态版本回退 |
| `trace.dangling_intent` | warn | trace 引用的 intent 不在账本 |
| `trace.late_event` | warn | `run.finish` 后出现非白名单事件 |
| `trace.multi_segment` | warn | 同一 trace 多个 run 段（历史多轮复用 run_id） |
| `trace.missing_finish` | error | 终态但没有 `run.finish` |
| `trace.finished_but_run_open` | warn | 有 finish 但账本 Run 未结束 |
| `state.orphan` | warn | 有状态事件但没有 trace |
| `trace.ts_out_of_order` | warn | 时间戳非单调（时钟回拨） |

### 分类原则

- **允许的异步**：`evidence.*`、`compact` 可以在 `run.finish` 之后到达（白名单）。
- **语义而非损坏**：`UNKNOWN`、`residual_race` 不是完整性问题，审计器不把它们当错误。
- **error 只留给真正不可解释的**：重复序号、版本回退、终态缺收尾。

## 3. 真实数据审计结果

```
python -m agent.observability.integrity --limit 40
{"checked": 40, "codes": {"trace.multi_segment": 2}, "bad": []}
```

- **40 条 Run，0 个 error**。
- 2 条 warning：同一 trace 里有多个 `run.start`（早期演示脚本复用 run_id 产生的历史数据），
  已归类为 `trace.multi_segment`，不影响当前路径。
- 单条健康样例：`run_009c43c64f2d` → 31 条 trace、10 条 state 事件、0 问题。

## 4. SSE 补偿

- `iter_event_stream(store, task_id, run_id, after=N)`：先发合并快照，再按 `seq > N` 补增量；
  `Last-Event-ID` 与 `?after=` 等价。
- 客户端断开：preview 捕获 `BrokenPipeError/ConnectionResetError`，不杀进程；
  新增 `test_sse_disconnect_keeps_server_alive`（读一行快照后立即断开，再请求 `/health` 仍 200）。
- 序号空洞由审计器报 `seq_gap`，**不自动补齐**——缺的事件不能凭空造。

## 5. 接口

| 接口 | 说明 |
| --- | --- |
| `GET /api/runs/{id}/integrity` | 正式服务，operator 鉴权 |
| preview 同名路径 | 只读预览，无鉴权（回环限定） |
| `python -m agent.observability.integrity --limit N` | 批量审计，输出 JSON |

## 6. 测试

| 用例 | 覆盖 |
| --- | --- |
| `test_clean_run` | 正常 Run 无问题 |
| `test_duplicate_seq_is_error` | 重复序号 |
| `test_seq_gap_is_warning` | 缺号 |
| `test_version_regression_is_error` | 版本回退 |
| `test_dangling_intent_is_warning` | 悬空 intent |
| `test_evidence_after_finish_is_allowed` | 白名单异步事件 |
| `test_non_whitelisted_after_finish_warns` | 收尾后异常事件 |
| `test_missing_finish_for_terminal_run_is_error` | 终态缺收尾 |
| `test_aborted_run_with_finish_is_clean` | `aborted` 属终态（修正误报） |
| `test_second_segment_is_warning_not_error` | 多段 trace |
| `test_orphan_state_warns` | 有状态无轨迹 |
| `test_sse_disconnect_keeps_server_alive` | 断连不杀服务 |

## 7. 边界

1. **不做跨存储原子提交**：trace、state、账本各自落盘；审计器只报不一致，不假装能回滚。
2. **transcript_events 未纳入本审计**：它按 owner/长期记忆组织，与 Run 不是同一粒度，
   等 S6 Memory 版本化接口再补。
3. **seq_gap 无法自动修复**：只能报告；补偿需要业务侧重放，不在本轮。
4. **历史多段 trace** 仍然是 warning：新代码是「一条消息一个 Run」，不会再产生；
   旧数据保留不改。

## 8. Go / No-Go

- Go：完整性审计可用、可解释、有真实数据结果；SSE 断连有自动化断言；错误分级明确。
- 遗留：transcript 审计与 seq_gap 补偿，属 S6/S4 范围。

结论：**S3 通过**。
