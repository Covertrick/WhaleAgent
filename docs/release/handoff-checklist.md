# 交接清单：从当前状态到 v1.0

> 每条都有**验收命令**与**通过标准**；没通过的不要勾。
> 环境阻塞的解除方式在 [v1.0-status.md](v1.0-status.md) §6。

---

## 0. 先确认基线

```bash
python -m unittest discover -s tests -t . -q
```

期望：`Ran 551 tests ... OK`（数字以最新提交为准）。

```bash
python -m scripts.backup_drill
```

期望：`ok: true`，`files == restored_files`。

---

## 1. FastAPI 启动（Gate 1/2）

```bash
python -m pip install -r requirements.txt
python -m unittest tests.admin.test_routes_optional -v
```

通过标准：6 条测试 **run 且 pass**，不是 `skipped`。

---

## 2. Playwright 7 条 + 真实截图（Gate 3/4）

```bash
cd e2e
npm install
npx playwright install chromium
npx playwright test
node screenshots.mjs
```

通过标准：`7 passed`；`e2e/screenshots/` 下 7 张 PNG 非空。
注意：本环境失败于 `spawn EPERM`，必须换有浏览器的机器。

---

## 3. Docker / Compose / 健康检查（Gate 5）

```bash
docker compose build
docker compose up -d
curl -s http://127.0.0.1:8787/health
docker compose down
```

通过标准：`/health` 返回 200；`docker compose ps` 显示 healthy。

---

## 4. GitHub Actions 实际执行（Gate 6）

```bash
gh auth refresh -s workflow
cp docs/engineering/ci.yml.example .github/workflows/ci.yml
git add .github/workflows/ci.yml
git commit -m "ci: enable workflow"
git push
gh run list --limit 1
```

通过标准：最近一次 run 为 `success`；失败时贴 `gh run view --log`。

---

## 5. QQ 真实消息（Gate 9）

```bash
# NapCat 已启动、agent/.env 配好 ONEBOT_WS / ONEBOT_TOKEN 后
python -m agent
```

通过标准：在 QQ 里发一条「你好」，收到真实回复；`harness/runs/*.json` 新增一条 `channel=qq` 的 Run。

---

## 6. Preview / Production 鉴权（Gate 10）

```bash
python -m unittest tests.admin.test_auth tests.admin.test_preview_security -v
```

通过标准：`test_auth` 6 条不再 skip 且全过；preview 非回环 bind 拒绝仍为 PASS。

---

## 7. Phase F 真实使用（连续 7 天）

```bash
python -m agent.observability.daily_report --date 2026-12-01 > day1.json
python -m agent.ops.doctor
python -m agent.ops.backup create
```

通过标准（7 天后）：
- 7 个 `day*.json` 无缺日；
- 重复不可逆 = 0、UNKNOWN 误报 = 0；
- production 成功率单独给出分母；
- 至少 20 条记忆纠正、10 条多工具任务有 trace。

---

## 8. Phase C 可执行 PlanNode（需批准）

1. 阅读并批准 [ADR 0001](../adr/0001-executable-plannode.md) 第 1+2 步；
2. 实现协议兼容层 → 全量回归（必须 544+ 全绿）；
3. 实现适配器 + `QQ_PLAN_EXEC` → 补回退测试；
4. 第 3 步对比实验需要额外评测预算，**不预设 nodes 更优**。

---

## 9. 不要做的事

- 不要在没有 7 个 Gate 全过时打 `v0.9.0-rc.1` 或 `v1.0` tag；
- 不要把 BLOCKED 改成 PASS 来「收尾」；
- 不要覆盖 `evals/whalebench/frozen/test_v1.json`；
- 不要把 demo/fault_injection 的 Run 混进 production 成功率。

---

## 9.5 阶段决策

每个阶段的 Go/No-Go 记录在 [go-no-go.md](go-no-go.md)。当前 A/F 为 No-Go，B/E 受限 Go，C/D 仅研究/工具 Go。

## 10. 完成定义（DoD）

- [x] A–F 代码与可本地验证部分完成
- [ ] Gate 1–10 全 PASS（当前 2 PASS / 1 PARTIAL / 7 BLOCKED）
- [ ] Phase F 7 天数据齐全
- [ ] RC tag 由 CI 全绿后创建
