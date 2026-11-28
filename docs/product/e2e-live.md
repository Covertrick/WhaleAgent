# Control Center 真实服务自检

由 `python scripts/verify_live_control_center.py` 生成。
记录的是对真实 FastAPI 进程的 HTTP 调用结果，不是静态检查。

| 检查 | 结果 | 详情 |
| --- | --- | --- |
| GET /health | `PASS` | status=200 |
| GET /api/runs | `PASS` | status=200 runs=20 |
| selected run | `PASS` | run_009c43c64f2d |
| GET /api/runs/{id} | `PASS` | status=200 keys=['channel', 'created_at', 'decisions', 'error', 'intents', 'policy'] |
| GET /state | `PASS` | status=200 recorded=True version=10 |
| GET /state/history | `PASS` | status=200 versions=[1, 2, 3, 4, 5, 6] |
| GET /state/diff | `PASS` | status=200 changes=2 |
| GET /evidence | `PASS` | status=200 items=2 |
| GET /plans | `PASS` | status=200 timeline=0 |
| GET /intents | `PASS` | status=200 intents=1 unknown=1 |
| GET /timeline | `PASS` | status=200 events=41 |
| GET /api/memory/overview | `PASS` | status=200 keys=['db_path', 'dreams', 'injected', 'last_dream', 'notes'] |
| GET /api/memory/notes | `PASS` | status=200 keys=['items', 'recorded'] |
| GET /api/memory/dreams | `PASS` | status=200 keys=['items', 'recorded'] |
| GET /api/memory/injected | `PASS` | status=200 keys=['content', 'note_ids', 'recorded', 'token_count'] |
| SSE 首次连接 | `PASS` | snapshot=True ids=['1', '2', '3', '4', '5'] |
| SSE Last-Event-ID 续传 | `PASS` | resume_from=10 new_ids=[] duplicates=[] |
