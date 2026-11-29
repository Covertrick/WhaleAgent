# S1 验收报告：正式服务与安全

> 基线 `2d1ddfb`；本阶段 commit 见仓库历史。环境无 fastapi，因此正式路由测试以
> `skipUnless` 形式提供，CI 安装依赖后会执行；本地以 preview + 真实 HTTP 覆盖。

---

## 1. 本阶段修复

| 审计项 | 修复 | 位置 |
| --- | --- | --- |
| P0-3 Preview 可绑定非回环 | `serve()` 只接受 `127.0.0.1 / ::1 / localhost`，否则 `ValueError` 拒绝启动；启动横幅标注「只读、无鉴权、非生产」 | `agent/admin/preview.py` |
| P2-6 Preview 500 泄露异常 | 错误细节只进本地日志，HTTP 只回 `{"error":"internal error"}` | `agent/admin/preview.py` |
| P1-5 `/dash` 错误页拼接异常 | 固定文案，不再回显 `{e}`；`/dash` 与错误页统一加安全头 | `agent/admin/server.py` |
| P1-4 鉴权逻辑不可测 | 抽出 `AuthError` + `resolve_user()`，失败只给固定文案 | `agent/admin/auth.py` |
| P1-3 路由无法测试 | 拆出 `build_app(port)` 工厂；`start_admin_thread` 只负责起线程 | `agent/admin/server.py` |
| — | 去掉 `require_owner` 中 `登录失效：{e}` 的底层异常拼接 | `agent/admin/server.py` |

安全响应头（`/dash`、preview 全部响应、SSE）：

```
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
X-Frame-Options: DENY
Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'
  https://unpkg.com https://cdn.tailwindcss.com https://cdn.jsdelivr.net;
  style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net;
  connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'
```

> CSP 里的三个 CDN 是 Dashboard 现有的 Vue/Tailwind/ECharts 来源，不是新引入的依赖。

## 2. 测试矩阵

| 场景 | 断言 | 位置 | 本地结果 |
| --- | --- | --- | --- |
| 正常签发/校验 | qq + role 往返 | `tests/admin/test_auth.py` | ✅ |
| 篡改 token | 401，且消息不含 `Signature`/`itsdangerous` | 同上 | ✅ |
| 过期 token | 拒绝 | 同上 | ✅ |
| 缺失 token | `AuthError(401)` | 同上 | ✅ |
| 空身份 | `ValueError` | 同上 | ✅ |
| 未配置 secret | 拒绝签发（fail closed） | 同上 | ✅ |
| 非回环 bind | `ValueError` | `tests/admin/test_preview_security.py` | ✅ |
| 安全响应头 | nosniff / CSP / DENY / no-referrer | 同上 | ✅ |
| 500 不回显 | body 只有 `internal error` | 同上 | ✅ |
| 只读 | POST → 501 | 同上 | ✅ |
| 路径穿越 | `/etc/passwd` → 404 JSON | 同上 | ✅ |
| 正式路由鉴权 | 无 token 401 / 坏 token 401 / operator 200 | `tests/admin/test_routes_optional.py` | ⏭ skip（无 fastapi） |

本地执行：`24 tests OK (skipped=6)`。

## 3. 未完成 / 明确边界

1. **正式 FastAPI 路由未在本环境执行**：`fastapi` 装不上（`files.pythonhosted.org` 不可达）。
   已提供 `build_app()` 工厂与 6 条路由测试，CI 安装依赖后会执行；本地只能验证 preview。
2. **Session Isolation / Run Ownership**：当前模型是「operator 可看全部 Run」；多租户隔离不在本阶段实现，
   需 S3 事件模型带上 `tenant_id` 后统一处理。**未声称已完成。**
3. **XSS 未用浏览器验证**：Dashboard 无 `v-html`（已核查 0 处），错误页不再拼接异常；
   浏览器级验证留给 S8 Playwright。

## 4. Go / No-Go

- Go：P0-3 已封堵；鉴权失败不再泄露底层异常；安全头生效；preview 与生产边界有代码强制。
- 遗留：正式路由需 CI 覆盖，属已知缺口，不阻塞 S2（S2 改的是状态与存储层，不动路由）。

结论：**S1 通过（有条件）**，条件 = CI 安装 fastapi 后 `test_routes_optional` 必须全绿。
