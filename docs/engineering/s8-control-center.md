# S8 验收报告：Control Center + Playwright

> 面板与自动化用例已交付；**Playwright 未执行、截图未产出**——本环境浏览器渲染被沙箱拦截。
> 下面分开写「已验证」与「未验证」，不把静态检查当端到端。

---

## 1. 新增面板（真实接口）

| tab | 导航组 | 接口 | 展示 |
| --- | --- | --- | --- |
| `metrics` | 观察 | `/api/metrics/runtime?limit=50` | 5 个比率块 + 4 行延迟 P50/P95/P99 + 2 个未埋点项 + 窗口规模 |
| `policies` | 执行 | `/api/policies` | name / version / factory / description / config |
| `memver` | 记忆 | `/api/memory/versions` | current + freeze 四项 + 版本表（published 绿 / candidate 黄） |

数据层完全复用后端；缺数据一律 `.nr` 徽章：

- 比率 `recorded!==true` → `NOT_RECORDED`
- 延迟 `recorded=false` → 整行「无样本」
- `sqlite_lock_waits` / `sse_disconnects` → 显示后端给的 `reason`
- 记忆版本 `recorded=false`、`current` 为空、freeze 缺失 → `NOT_RECORDED`

### 真实 HTTP 校验（preview 进程）

| 接口 | 结果 |
| --- | --- |
| `/api/metrics/runtime?limit=5` | `window`、`metrics` 正常，`run_success_rate=0.8` |
| `/api/policies` | 2 条：`egaa@2`、`react@1` |
| `/api/memory/versions` | 默认取最近 owner；真实跑一次 Dreaming 后 `owner=demo, current=memory_v1, n=1` |

记忆版本面板原先硬编码 `owner=global`，而真实版本属于 `demo`，会永远显示空；
已改为不带 owner、由后端取最近一次 Dreaming 的 owner，并显示后端返回的 `owner_id`。

## 2. 静态检查（已执行）

| 检查 | 结果 |
| --- | --- |
| 内联 `<script>` `node --check` | exit 0 |
| `v-html` / `innerHTML` | 0 / 0 |
| `tab==='metrics' / 'policies' / 'memver'` | 各 1 次 |
| 重复 id | 无新增 |
| 标签配平 / Vue 模板编译 | 子代理用真实 vue@3 编译通过 |

## 3. Playwright 套件（已写，未执行）

| 文件 | 内容 |
| --- | --- |
| `e2e/package.json` | `@playwright/test` 依赖与脚本 |
| `e2e/playwright.config.ts` | 自动起 `python -m agent.admin.preview --port 8788`；支持 `CC_BASE_URL` |
| `e2e/control-center.spec.ts` | 7 条：加载无 pageerror、状态/证据/账本渲染、指标、策略、记忆版本、概览无 5xx |
| `e2e/screenshots.mjs` | 真浏览器截图到 `docs/assets/control-center/`（7 张） |

**为什么没跑（三次实测）**：

1. **Playwright 直接启动浏览器**：`npm install @playwright/test` 成功（registry PONG，58s 装完），
   但 `chromium.launch({ channel: "msedge" })` 报 `browserType.launch: spawn EPERM`——
   沙箱禁止 Node 以管道 stdio 派生 Edge 进程。
2. **独立启动 Edge + CDP（`Start-Process`，stdout/stderr 重定向到文件）**：
   `9222` 能返回 `/json/version`（`Edg/158`），但 Playwright `connectOverCDP` 先后报
   `ECONNRESET`；加 `--remote-allow-origins=*` 后 Edge 直接崩溃：
   `FATAL:mojo\public\cpp\platform\platform_channel.cc:187 Check failed: ... 拒绝访问 (0x5)`。
3. 更早的对照：`msedge --headless --dump-dom "data:text/html,<h1>hi</h1>"` 返回空。

结论：**沙箱禁止 Chromium 的跨进程 mojo 通道**，下载官方 Chromium 也一样。
因此 **Playwright 0 条执行、截图 0 张**，这是 S8 的未完成项，不是代码问题。

`e2e/probe.mjs`（Edge channel）与 `e2e/cdp_probe.mjs`（connectOverCDP）保留为诊断脚本。

## 4. 在你自己机器上复现（三条命令）

```bash
python scripts/seed_observability_demo.py          # 产生真实 Run
python -m agent.admin.preview --port 8788 &        # 或 python -m agent.admin
cd e2e && npx playwright install chromium && npx playwright test
node e2e/screenshots.mjs                            # 截图到 docs/assets/control-center/
```

预期：7 条用例全绿；截图 7 张（overview/state/evidence/ledger/metrics/policies/memory）。

## 5. 边界

1. **Playwright 未执行**、**截图未产出**（见上）。
2. 面板只做只读展示；不提供手动触发 Dreaming / 回滚按钮（S6 接口存在，但 UI 未接）。
3. 指标页展示的是「最近 N 条 trace」窗口，不是时间序列。
4. 浏览器端未验证响应式与窄屏。

## 6. Go / No-Go

- Go：三个面板接真实接口，缺数据不伪装；Playwright 与截图脚本可按三条命令复现。
- No-Go 项：Playwright 未执行、截图缺失。

结论：**S8 代码完成，验收未完成**。等有浏览器的环境跑完 7 条用例并生成截图后，才能把
S8 标为 PASS。
