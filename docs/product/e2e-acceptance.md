# 15 步端到端验收（代码级）

由 `python scripts/acceptance_15_steps.py` 生成。每步都通过真实 Orchestrator /
账本 / trace / 状态存储产生数据；需要浏览器或 FastAPI 的步骤标 `MANUAL`，
**未在本环境验证，也没有伪造通过**。

- 运行序列：run_536a8c0397ee, run_630acde7fd98, run_a5920f515866, run_b61fcf0f84cf, run_06172f4ccc2c
- task_id：`task:demo:demo:private`
- 最终状态：v10，facts={'database@production': 'PostgreSQL', 'database@test': 'SQLite'}

| # | 步骤 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 1 用户要求 SQLite | `PASS` | run=run_536a8c0397ee |
| 2 | 2 生产改 PostgreSQL | `PASS` | run=run_630acde7fd98 |
| 3 | 3 测试继续 SQLite | `PASS` | run=run_a5920f515866 |
| 4 | 11 创建提醒 Intent | `PASS` | run=run_06172f4ccc2c |
| 5 | 4 Task State 更新 | `PASS` | v10 facts={'database@production': 'PostgreSQL', 'database@test': 'SQLite'} |
| 6 | 5 State Diff | `PASS` | v2→v5 changes=2 superseded=1 |
| 7 | 6 读取两份资料 | `PASS` | reads=3 |
| 8 | 7 资料发生修订 | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 9 | 8 标记旧 Evidence Stale | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 10 | 9 重新读取来源 | `PASS` | timeline=['evidence.read', 'evidence.read', 'evidence.stale', 'evidence.refreshed', 'evidence.read'] |
| 11 | 10 Plan 失效并重生成 | `PASS` | run=run_630acde7fd98 invalidations=1 |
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
    "ts": "2026-11-28T11:03:59.245227+00:00"
  },
  {
    "type": "evidence.read",
    "path": "Vault/项目/上线窗口.md",
    "ts": "2026-11-28T11:03:59.245227+00:00"
  },
  {
    "type": "evidence.stale",
    "path": "Vault/项目/上线窗口.md",
    "old_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "new_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "ts": "2026-11-28T11:03:59.246163+00:00"
  },
  {
    "type": "evidence.refreshed",
    "path": "Vault/项目/上线窗口.md",
    "old_hash": null,
    "new_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "ts": "2026-11-28T11:03:59.246163+00:00"
  },
  {
    "type": "evidence.read",
    "path": "Vault/项目/上线窗口.md",
    "ts": "2026-11-28T11:03:59.247228+00:00"
  }
]
```

## 计划失效

- run：`run_630acde7fd98`
- 事件见该 run 的 `/api/runs/{id}/plans`

## UNKNOWN 账本

```json
[
  {
    "intent_id": "int_f88a0d00268b",
    "operation_id": "int_f88a0d00268b",
    "skill": "schedule_reminder",
    "version": "1.0.0",
    "status": "unknown",
    "effect_class": "irreversible",
    "recovery": "ask_user",
    "args_hash": "3ac2643ed0481cc7",
    "idempotency_key": "schedule_reminder:3ac2643ed0481cc7",
    "started_at": "2026-11-28T11:03:59.117130+00:00",
    "finished_at": "2026-11-28T11:03:59.129991+00:00",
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
4. 跑真实服务自检（会自动验证全部只读 API 与 SSE 续传）：

```bash
python -m agent.admin
python scripts/verify_live_control_center.py --base-url http://127.0.0.1:8787
```

结果写入 `docs/product/e2e-live.md`；截图放 `docs/assets/control-center/`。
