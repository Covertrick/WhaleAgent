# 15 步端到端验收（代码级）

由 `python scripts/acceptance_15_steps.py` 生成。每步都通过真实 Orchestrator /
账本 / trace / 状态存储产生数据；需要浏览器或 FastAPI 的步骤标 `MANUAL`，
**未在本环境验证，也没有伪造通过**。

- 运行序列：run_13f8e502a2f3, run_1e863a36e61a, run_295bf6bf73e1, run_9ca230424a95, run_3299cb2c0167
- task_id：`task:demo:demo:private`
- 最终状态：v10，facts={'database@production': 'PostgreSQL', 'database@test': 'SQLite'}

| # | 步骤 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 1 用户要求 SQLite | `PASS` | run=run_13f8e502a2f3 |
| 2 | 2 生产改 PostgreSQL | `PASS` | run=run_1e863a36e61a |
| 3 | 3 测试继续 SQLite | `PASS` | run=run_295bf6bf73e1 |
| 4 | 11 创建提醒 Intent | `PASS` | run=run_3299cb2c0167 |
| 5 | 4 Task State 更新 | `PASS` | v10 facts={'database@production': 'PostgreSQL', 'database@test': 'SQLite'} |
| 6 | 5 State Diff | `PASS` | v2→v5 changes=2 superseded=1 |
| 7 | 6 读取两份资料 | `PASS` | reads=3 |
| 8 | 7 资料发生修订 | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 9 | 8 标记旧 Evidence Stale | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 10 | 9 重新读取来源 | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 11 | 10 Plan 失效并重生成 | `PASS` | run=run_1e863a36e61a invalidations=1 |
| 12 | 12 执行结果 UNKNOWN | `PASS` | unknown=1 |
| 13 | 13 重启后状态仍在 | `PASS` | disk_version=10 |
| 14 | 14 查看 Intent 恢复结果 | `PASS` | recovered=1 status=unknown |
| 15 | 15 不重复发送不可逆操作 | `PASS` | blocked_events=1 |
| 16 | 5b 在控制台打开 State Diff（需要真实 FastAPI + 浏览器） | `MANUAL` | 本环境无浏览器/FastAPI |
| 17 | 6b Evidence 页面渲染（需要真实服务） | `MANUAL` | 本环境无浏览器/FastAPI |
| 18 | 10b Plan 页面渲染 DAG 状态（节点状态未记录） | `MANUAL` | 本环境无浏览器/FastAPI |
| 19 | 15b SSE 断线续传（Last-Event-ID，需要真实服务） | `MANUAL` | 本环境无浏览器/FastAPI |

## State Diff（v2 → v5）

```json
{
  "from_version": 2,
  "to_version": 5,
  "changes": [
    {
      "field": "database@default",
      "operation": "REMOVE",
      "old_value": "SQLite",
      "new_value": null,
      "reason": "added:database@production; superseded:database@default:SQLite",
      "updated_by": "state_engine",
      "state_version": 5
    },
    {
      "field": "database@production",
      "operation": "ADD",
      "old_value": null,
      "new_value": "PostgreSQL",
      "reason": "added:database@production; superseded:database@default:SQLite",
      "updated_by": "state_engine",
      "state_version": 5
    }
  ],
  "superseded": [
    {
      "key": "database",
      "value": "SQLite",
      "scope": "default",
      "reason": "scope_refinement",
      "at_version": 2
    }
  ]
}
```

## Evidence 时间线

```json
[
  {
    "type": "evidence.read",
    "path": "Vault/项目/检查清单.md",
    "ts": "2026-11-28T10:30:42.400279+00:00"
  },
  {
    "type": "evidence.read",
    "path": "Vault/项目/上线窗口.md",
    "ts": "2026-11-28T10:30:42.401295+00:00"
  },
  {
    "type": "evidence.stale",
    "path": "Vault/项目/上线窗口.md",
    "old_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "new_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "ts": "2026-11-28T10:30:42.402293+00:00"
  },
  {
    "type": "evidence.refreshed",
    "path": "Vault/项目/上线窗口.md",
    "old_hash": null,
    "new_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "ts": "2026-11-28T10:30:42.402293+00:00"
  },
  {
    "type": "evidence.read",
    "path": "Vault/项目/上线窗口.md",
    "ts": "2026-11-28T10:30:42.403280+00:00"
  }
]
```

## 计划失效

- run：`run_1e863a36e61a`
- 事件见该 run 的 `/api/runs/{id}/plans`

## UNKNOWN 账本

```json
[
  {
    "intent_id": "int_0e1a4e92def4",
    "operation_id": "int_0e1a4e92def4",
    "skill": "schedule_reminder",
    "version": "1.0.0",
    "status": "unknown",
    "effect_class": "irreversible",
    "recovery": "ask_user",
    "args_hash": "3ac2643ed0481cc7",
    "idempotency_key": "schedule_reminder:3ac2643ed0481cc7",
    "started_at": "2026-11-28T10:30:42.284467+00:00",
    "finished_at": "2026-11-28T10:30:42.294700+00:00",
    "result_digest": "UNKNOWN: 超时",
    "error": "",
    "usage": {
      "sandbox": "none",
      "exit_code": 0,
      "postcondition": true
    },
    "receipt_recorded": false,
    "receipt": null,
    "residual_race_recorded": false
  }
]
```

## 需要人工完成的步骤

1. 启动控制台：`python -m agent.admin`，打开 `/dash`。
2. 在「状态」页选最终 Run，切 v2→v5 看 Diff，截图。
3. 在「证据」「计划」「账本」页各截一张，确认 `STALE` 与 `UNKNOWN` 的呈现。
4. 用浏览器断开网络 5 秒再恢复，确认 SSE 按 `Last-Event-ID` 补齐。

截图请放在 `docs/assets/control-center/`，README 的图片位由维护者补。
