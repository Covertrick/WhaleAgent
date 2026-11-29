# S7 验收报告：Release Engineering

> 本阶段交付可本地验证的运维工具（doctor / backup / restore / JSON 日志）与
> 部署资产（Dockerfile / compose / CI / pyright 配置）。**未构建镜像、未跑过 CI**，
> 下面逐项标注「已验证 / 未验证」。

---

## 1. `python -m agent.ops.doctor`

真实运行（本机 runtime）：

```
12 项检查，0 个错误
[OK] runtime 可写
[OK] dreaming schema: status 列存在
[OK] 端口 8787: 可绑定
[OK] 磁盘余量: free=82032MB
[OK] sqlite:qq/files.db (2 tables)
[OK] sqlite:qq/memory/dreaming.db (10 tables)
[OK] sqlite:qq/schedules.db
[OK] sqlite:qq/vector/knowledge.vec.db
[OK] sqlite:qq/vector/vault.vec.db
```

检查项：Python 版本、`QQ_ADMIN_SECRET`、运行时目录可写、state 快照可解析、
Dreaming schema（`status` 列）、端口占用、磁盘余量、所有 SQLite `PRAGMA quick_check`。

- 缺少 secret 或 DB 损坏 → 退出码 1。
- 端口被占 / 没有快照 → 只 WARN，不阻塞启动。
- 递归时跳过 `backups/`，避免把备份当生产库检查。

## 2. 备份 / 恢复

| 命令 | 行为 |
| --- | --- |
| `python -m agent.ops.backup create [--out DIR]` | 备份到 `backups/whaleagent-backup-<ts>/` |
| `python -m agent.ops.backup verify DIR` | 逐文件 sha256 校验，输出 missing/mismatched |
| `python -m agent.ops.backup restore DIR [--force]` | 先 verify，再安全备份，最后覆盖 |

- SQLite 用 `Connection.backup()`（一致性快照），JSON/JSONL/MD 用 `copy2`。
- 覆盖前如果目标已有同名文件：**拒绝**；加 `--force` 才继续，且自动在
  `backups/` 下先做一次安全备份（`test_restore_creates_safety_backup`）。
- 备份清单 `manifest.json` 记录每个文件的相对路径、sha256、size。

真实结果：

```
备份完成: .../backups/whaleagent-backup-20261129-111604
verify → {"ok": true, "count": 135, "missing": [], "mismatched": []}
```

## 3. 结构化日志

`agent/ops/logging.py`：`configure(json_logs=True)` + `JsonFormatter`，输出
`{ts, level, logger, msg, run_id}`，`run_id` 来自 contextvar（`bind_run`）。

**未完成**：仓库里仍有大量 `print`，本轮只提供设施与测试，未逐处替换。
这点不粉饰：JSON 日志现在可用，但还不是全量。

## 4. 部署资产（静态交付，未运行）

| 文件 | 内容 | 状态 |
| --- | --- | --- |
| `Dockerfile` | python:3.12-slim、非 root `whale`、HEALTHCHECK、CMD `python -m agent` | ⚠️ 未构建（本环境无 Docker） |
| `docker-compose.yml` | `whaleagent` 服务 + `console` profile（只跑控制台） | ⚠️ 未 `docker compose config` |
| `.dockerignore` | 排除 `.runtime`、`.git`、`__pycache__`、`docs/assets` | 静态检查 |
| `.github/workflows/ci.yml` | ubuntu/windows × py3.12：安装依赖 → doctor → unittest → pyright（非阻塞） | ⚠️ 未在 GitHub 跑过；**以 `docs/engineering/ci.yml.example` 提供**：当前 token 无 `workflow` scope，无法直接推送 `.github/workflows/` |
| `pyrightconfig.json` | `agent` 目录、basic 模式 | ⚠️ pyright 未安装 |

静态测试 `tests/release/test_release_files.py` 断言：文件存在、Dockerfile 有非 root 与
HEALTHCHECK、CI 有双平台矩阵与 unittest/doctor、compose 有 healthcheck 与卷（PyYAML 可用时解析）。

## 5. 测试

| 用例 | 断言 |
| --- | --- |
| doctor 正常 runtime | 关键检查 OK |
| 缺 secret | error |
| 破坏的 db | error |
| backup create/verify | 计数与 manifest 一致 |
| 篡改检测 | verify 失败 |
| restore 往返 | 内容恢复 |
| restore 无 force | 拒绝 |
| restore 有 force | 生成安全备份 |
| 坏备份 | 拒绝恢复 |
| JSON 日志 | 字段齐全、run_id 正确 |
| release 资产 | 文件与关键约束 |

10 个 ops 用例 + 4 个 release 用例全过。

## 6. 边界

1. **镜像与 CI 未真实执行**：本环境没有 Docker daemon，也没有 GitHub Actions。
2. **CI 文件以示例提供**：当前 GitHub token 缺 `workflow` scope，推送 `.github/workflows/ci.yml`
   被拒；文件放在 `docs/engineering/ci.yml.example`。启用方式：
   `gh auth refresh -s workflow`，然后
   `mkdir -p .github/workflows && cp docs/engineering/ci.yml.example .github/workflows/ci.yml` 再推送。
3. **类型检查未跑**：pyright 未安装；配置就位，等 CI。
4. **安全扫描未做**：`pip-audit` / `bandit` 需要联网安装，未安装。
5. **doctor 不校验依赖版本**：只检查 Python 与可写性。
6. **备份不含 `vault` 源文件**：只备份运行时 SQLite/JSON/MD；Vault 原始笔记在用户目录，需单独备份。

## 7. Go / No-Go

- Go：doctor 与备份/恢复可本地验证且有真实输出；资产文件有静态断言。
- 未验证项已在表中逐条标注，不当作已完成。

结论：**S7 通过（本地部分）**；镜像/CI/类型检查需在有 Docker 与 CI 的环境复验。
