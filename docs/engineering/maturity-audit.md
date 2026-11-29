# Engineering Maturity v1.0 — S0 只读审计

> 基线：`origin/dev` @ `4fcdba5`，337 个测试通过。
> 本轮未修改任何生产代码；下面每条都标了证据来源。凡「未复现」的推断单独标注，不当作已确认缺陷。
>
> **阶段进度**：S1 已完成（见 [s1-security.md](s1-security.md)）——P0-3 已封堵，
> `/dash` 与 preview 安全头、固定错误文案、鉴权矩阵测试、`build_app()` 工厂均已落地。
> S2 已完成（见 [s2-reliability.md](s2-reliability.md)）——P0-1/P0-2/P1-1/P1-2 修复，
> 故障注入 9 条用例通过；SSE 断连与网络超时留 S3。
> S3 已完成（见 [s3-events.md](s3-events.md)）——统一只读视图 + 完整性审计 +
> SSE 断连断言；40 条历史 Run 审计 0 error。
> S4 已完成（见 [s4-metrics.md](s4-metrics.md)）——运行时指标全部标注来源，
> 未埋点项如实标 `recorded=false`；窗口内 90/90 为脚本化步，模型延迟不代表真实 LLM。
> S5 已完成（见 [s5-policy.md](s5-policy.md)）——策略注册表 + Runtime Contract +
> S6 已完成（见 [s6-memory.md](s6-memory.md)）——冻结/候选/原子发布/回滚；只加一列 status，TaskState 隔离有断言。
> S7 已完成（见 [s7-release.md](s7-release.md)）——doctor 12 项、备份/恢复含哈希校验与安全备份；镜像与 CI 文件就位但未在本环境执行。
> S8 代码完成（见 [s8-control-center.md](s8-control-center.md)）——Metrics/Policy/Memory 版本面板 + Playwright 套件 + 截图脚本；**Playwright 未执行、截图未产出**（无浏览器）。
> `policy.frozen`；拆掉 egaa 对 harness 的两处直接依赖，改为引擎注入回调。

---

## 0. 审计范围与方法

| # | 对象 | 方法 |
| --- | --- | --- |
| 1 | Agent Engine | 读 `agent/engine/*`、`agent/policies/*` |
| 2 | TaskState Store | 读代码 + 运行时复现脚本 |
| 3 | Event / Trace Store | 读 `agent/observability/trace_store.py` + 事件样例 |
| 4 | Harness Ledger | 读 `agent/harness/*`，确认落盘原子性 |
| 5 | Evidence / Plan | 读 `agent/state/query.py`、`agent/tools/routing*` |
| 6 | FastAPI Server | 读路由与鉴权依赖（无法启动，缺 fastapi） |
| 7 | Preview Server | 起真实进程 + HTTP 调用（17 项自检） |
| 8 | SSE | 单测 `tests/state/test_stream.py` + 真实连接 |
| 9 | Memory | 读 `agent/memory/**`、`knowledge/**`、`dreaming/**` |
| 10 | SQLite Schema | 枚举运行时 `.db` 与建表语句 |
| 11 | 全部测试 | `unittest discover` 337 通过 |
| 12 | README / 部署 | 读 README、`.env.example`、脚本 |

复现环境：Windows，Conda Python 3.12，无 fastapi/uvicorn，使用 `agent/admin/preview.py` 起真实 HTTP。

---

## 1. P0（状态损坏 / 数据泄露 / 重复不可逆）

### P0-1 跨进程 / 跨实例 CAS 失效，同一版本可被写两次

- **位置**：`agent/state/store.py:82`（`threading.RLock`）、`:236`（`commit` 比较 `current.version`）
- **当前实现**：CAS 只比较**进程内** `_states[task_id].version`；锁是 `threading.RLock`，不跨进程。
- **潜在故障**：admin 与 QQ agent 各持一个 `TaskStateStore`，都读到 v3，各自提交 v4；后写覆盖前写，历史出现两个 v4，无法判定哪条是真。
- **风险**：**P0（状态损坏）**
- **复现**（已执行，输出见下）：

```python
s3 = TaskStateStore(persist_dir=d); s4 = TaskStateStore(persist_dir=d)
a = s3.load("t1"); b = s4.load("t1")      # 都是 v3
s3.commit(a.derive(...), expected_version=3)
s4.commit(b.derive(...), expected_version=3)   # 不报错
# disk versions: [1, 2, 3, 4, 4]
```

- **修复方案**：落盘前用文件锁（`msvcrt.locking` / `fcntl.flock` 或 `.lock` 文件）包住
  「重读磁盘最新版本 → 比较 → 追加」；或改为 SQLite 单表 + `UPDATE ... WHERE version=?`，
  受影响行数为 0 即冲突。跨进程 CAS 必须由存储层保证。
- **验收测试**：两进程（或两实例）并发提交同一父版本，断言恰好一个成功、磁盘版本序列无重复。

### P0-2 不可逆工具的封禁集合只在内存，重启后可能重放

- **位置**：`agent/orchestrator.py`（`self._blocked: dict[str, set[str]]`，实例属性）
- **当前实现**：`RoutingExecutor` 在 `UNKNOWN + irreversible` 时把工具加入共享 set；该 set 随进程消失。
- **潜在故障**：提醒发出但回执未知 → 进程重启 → 新一轮模型再调用 `schedule_reminder` → 第二次真实发送。
- **风险**：**P0（重复不可逆操作）**
- **复现**：`tests` 已覆盖「同一 Orchestrator 两轮拦截」；重启路径无测试。代码路径可证，**未做端到端复现**（需真实提醒通道）。
- **修复方案**：把封禁集合落盘（`harness/obs/blocked.json` 或 SQLite），启动时加载；同时把「该会话存在
  irreversible UNKNOWN」作为执行前检查，而不是只依赖内存 set。
- **验收测试**：构造 UNKNOWN → 重建 Orchestrator → 再调用同工具 → 必须被拦并返回拒绝说明。

### P0-3 Preview 无鉴权且允许绑定非回环地址

- **位置**：`agent/admin/preview.py:6`（文档写明不做鉴权）、`:74`（`_api` 无依赖）、`:215/224`（`bind` 可传任意值）
- **当前实现**：默认 `127.0.0.1`，但 `--bind 0.0.0.0` 无任何警告或拒绝。
- **潜在故障**：在服务器上按 README 起 preview 并 bind 0.0.0.0，等于把全部 Run、State、Evidence、
  Memory（含用户对话原文）公开到网络。
- **风险**：**P0（数据泄露）**
- **复现**：`python -m agent.admin.preview --bind 0.0.0.0`，另一台机器访问 `/api/runs` 即可返回全部运行。
- **修复方案**：`serve()` 内强制校验 `bind in {"127.0.0.1","::1","localhost"}`，否则拒绝启动并提示改用
  `agent.admin`；或对非回环绑定强制要求 token。
- **验收测试**：`serve(bind="0.0.0.0")` 抛 `ValueError`；回环绑定正常。

---

## 2. P1（不可用 / 不一致 / 恢复失败）

### P1-1 事件序号在重启后归零

- **位置**：`agent/state/store.py:86`（`self._seq = 0`）、`:154`（`self._seq = max(self._seq, 0)`，等于没恢复）、`:328`（`self._seq += 1`）
- **当前实现**：seq 是进程内计数器；从磁盘加载历史时没有把 seq 恢复成磁盘最大值。
- **潜在故障**：重启后新事件从 1 开始，与已落盘的 1..N 重复；`Last-Event-ID` 续传会跳过新事件或重复推送；
  `/timeline` 排序错乱。
- **风险**：**P1（数据不一致 / 恢复失败）**
- **复现**（已执行）：

```
seq after first store: [1, 2]
seq after restart:     [1]
```

- **修复方案**：`_ensure_loaded` 时读 `events/{run_id}.jsonl` 最大 seq 写入 `_seq`；或改用全局单调
  `event_id`（时间戳+uuid）并保留 seq 仅作展示。
- **验收测试**：重启后追加事件，断言 `seq` 严格大于历史最大值。

### P1-2 SQLite 连接无 busy timeout / WAL

- **位置**：`agent/vault/index.py:47`、`agent/memory/dreaming/schema.py:130`、`agent/knowledge/store.py`（连接处）、
  `agent/usage.py:26`、`agent/harness/store.py:42,68`
- **当前实现**：`sqlite3.connect(path, check_same_thread=False)`，未设 `timeout`、未开 WAL。
- **潜在故障**：SSE 长连接轮询 + 控制台并发查询 + 后台写入时出现 `database is locked`；
  Windows 上默认 5s 超时，超时即 500。
- **风险**：**P1（服务不可用）**
- **复现**：**未压测**。代码可证（无 timeout/WAL 设置），需 S2 用并发写脚本确认。
- **修复方案**：统一 `_connect()` 工厂：`timeout=5.0`、`PRAGMA journal_mode=WAL`、
  `PRAGMA busy_timeout=5000`；写路径加重试。
- **验收测试**：并发 20 写 + 20 读 30 秒，零 `database is locked`。

### P1-3 FastAPI 路由零自动化测试

- **位置**：`agent/admin/server.py`（`build_app` 内 `from fastapi import ...`）；`tests/` 下无 admin 路由测试
- **当前实现**：337 个测试覆盖引擎/状态/评测/预览，但正式服务的路由与鉴权没有测试。
- **潜在故障**：改一个依赖注入或路径参数就能让 `/api/runs` 401/500，而 CI 全绿。
- **风险**：**P1（回归不可见）**
- **复现**：`python -m unittest discover -s tests -t .` 不导入 `agent.admin.server`（目录里没有对应测试）。
- **修复方案**：CI 安装 fastapi 后用 `TestClient` 覆盖全部路由；无依赖环境保留 preview 测试作为
  查询层回归（已有 6 个）。
- **验收测试**：每个路由至少 1 条 200 + 1 条 401/403 断言。

### P1-4 缺少鉴权、越权与路径安全测试

- **位置**：`tests/`（无 `test_auth*` / `test_security*`）
- **当前实现**：`require_owner` / `require_operator` 逻辑集中在 `agent/admin/server.py:58-78`，无测试。
- **潜在故障**：token 过期、role 提升、非 operator 读 `/api/runs` 等回归无法发现。
- **风险**：**P1（越权）**
- **复现**：搜索测试目录无 auth 用例（代码可证）。
- **修复方案**：S1 增加安全测试矩阵：无 token、错 token、user 角色访问 operator 路由、过期 token、
  跨 session 读他人 Run。
- **验收测试**：上述 5 类全部 401/403，且不泄露存在性。

### P1-5 `/dash` 无鉴权，错误页直接拼接异常文本

- **位置**：`agent/admin/server.py:421-440`
- **当前实现**：`/dash` 任何人可取 HTML；无效 magic token 时返回 `HTMLResponse(f"...<p>{e}</p>")`。
- **潜在故障**：UI 结构公开（低危）；若异常消息未来包含用户输入，则形成反射型 XSS。
- **风险**：**P2（当前）/ 潜在 P1（若消息含输入）**
- **复现**：`curl /dash` 返回 200；`curl "/dash?token=bad"` 返回 401 且页面含异常文本。
- **修复方案**：错误页固定文案，不拼接异常；`/dash` 可保留公开（无数据），但加 `X-Content-Type-Options`、
  CSP 头。
- **验收测试**：错误页不含 `{e}`；响应头含 CSP 与 nosniff。

---

## 3. P2（性能 / 运维 / 可维护性）

| ID | 位置 | 问题 | 证据 | 修复 | 验收 |
| --- | --- | --- | --- | --- | --- |
| P2-1 | `observability/trace_store.py`、`state/store.py` | jsonl 无轮转、无单文件上限 | 代码无 size 检查 | 按大小/天轮转 + 保留策略 | 写满阈值后生成新文件 |
| P2-2 | `state/stream.py` | SSE 只有 data，无心跳注释；60s 空闲即关 | `idle_limit` 默认 60 | 每 15s 发 `: ping`；空闲可配 | 代理 60s 不断连 |
| P2-3 | 全仓 | 日志用 `print`，无 JSON 结构化 | `vault/index.py` 等 | `logging` + JSON formatter + run_id | 日志可被 jq 解析 |
| P2-4 | 各 `.db` | 无 `PRAGMA user_version`，迁移靠 `ALTER` 探测 | `vault/index.py:55` | 引入 schema_version 表 | 升级幂等 |
| P2-5 | `dreaming/pipeline.py` | Memory 版本与主状态跨库，非原子 | 设计如此 | 文档明确分类 + 补偿任务 | 崩溃后一致性检查通过 |
| P2-6 | `preview.py:60` | 500 返回异常类名与消息 | 代码可证 | 只回 `internal error` + 请求 id | 响应不含路径 |

---

## 4. P3（体验 / 文档）

| ID | 位置 | 问题 | 修复 |
| --- | --- | --- | --- |
| P3-1 | `README.md` | 无部署、备份、回滚、故障排查章节 | S7 补 `docs/ops/` |
| P3-2 | 仓库根 | 无 Dockerfile / compose / CI | S7 补齐 |
| P3-3 | `agent/admin/preview.py` | 与正式服务边界只写在 docstring | S1 在 README 与启动横幅加「非生产」提示 |
| P3-4 | 测试 | 无覆盖率统计 | S7 加 `coverage` 报告 |

---

## 5. 资产清单（审计事实）

### 5.1 存储

| 存储 | 类型 | 位置 | 是否原子 |
| --- | --- | --- | --- |
| Harness Run + Intent | JSON 文件 | `harness/runs/{run_id}.json` | ✅ `tmp + os.replace`（`store.py:40-46`） |
| Trace | JSONL 追加 | `harness/traces/{id}.jsonl` | ⚠️ 追加，无 fsync |
| TaskState 快照 | JSONL 追加 | `harness/obs/state/{task}.jsonl` | ⚠️ 追加，无锁 |
| 状态事件 | JSONL 追加 | `harness/obs/events/{run}.jsonl` | ⚠️ 同上 |
| Dreaming | SQLite | `memory/dreaming.db` | ✅ 事务（`session()`） |
| Vault | SQLite | `vault.db` | ✅ 事务 |
| 会话 | JSON | `harness/sessions/*.json` | ✅ 原子 |

### 5.2 运行时 SQLite 表（实测）

- `files.db`：`file_index`, `blob_refs`
- `schedules.db`：`schedules`
- `vector/knowledge.vec.db`：`meta`, `items`(8)
- `vector/vault.vec.db`：`meta`, `items`(0)
- `memory/dreaming.db`：`transcript_events`(1362), `notes`(4), `note_sources`, `note_snapshots`,
  `memory_versions`, `memory_pointers`, `injected_versions`, `dreams`, `dream_changes`, `dreaming_meta`

### 5.3 测试分布

| 目录 | 数量（本轮实测） |
| --- | --- |
| 全仓 `discover` | 337 |
| 其中 `tests/state` | 57 |
| `tests/harness` | — |
| `tests/admin`（新增 preview） | 6 |

> 未统计各目录明细的行数，仅确认全仓 337 通过。

### 5.4 服务面

| 服务 | 启动 | 鉴权 | 可测性 |
| --- | --- | --- | --- |
| FastAPI `agent.admin` | 需 fastapi/uvicorn | cookie + magic token，operator 分层 | ❌ 本环境无依赖 |
| Preview `agent.admin.preview` | 标准库 | ❌ 无（仅回环默认） | ✅ 6 个测试 + 17 项 HTTP 自检 |

---

## 6. 未验证项（不得当作缺陷）

1. SQLite `database is locked` 未压测复现（P1-2 仅代码可证）。
2. 跨进程 CAS 的「真实双进程」未跑（用两个实例模拟，效果等价）。
3. XSS 未用浏览器验证（本环境 Edge headless 无法渲染）。
4. 性能指标（P50/P95/P99）尚无采集，S4 再做。
5. QQ 真实通道未接入本轮。

---

## 7. 阶段计划与 Go/No-Go

| 阶段 | 范围 | Go 条件 |
| --- | --- | --- |
| S1 | 修复 P0-3 / P1-5；auth 与安全测试矩阵；preview 硬隔离 | 安全测试全绿；preview 拒绝非回环 |
| S2 | 修复 P0-1 / P0-2 / P1-1 / P1-2；故障注入 11 场景 | 可靠性矩阵全过；重启不重放 |
| S3 | 统一事件结构 + 完整性审计（seq 单调、引用完整、补偿） | 审计器能在损坏样本上报错 |
| S4 | Metrics Collector（真实事件，标单位与来源） | 指标可追溯到事件 |
| S5 | Policy Sandbox：统一 Runtime Contract | 策略无法绕过 ledger/precondition |
| S6 | Memory 版本化接口（冻结/候选/原子发布/回滚） | 不改 TaskState；版本可回滚 |
| S7 | Docker/doctor/backup/restore/CI/类型检查 | 空环境一键起服务 |
| S8 | Control Center 完整验收 + Playwright | 截图 + 自动化测试双交付 |

**本轮只做 S0，不改代码。** 等待确认后按 S1 开始。
