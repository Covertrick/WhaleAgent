"""Magic Link：按用户 QQ 签发；优先公网隧道 URL，其次局域网。"""

from __future__ import annotations

import hashlib
import socket
from typing import Any
from urllib.parse import urlparse

from agent.config import (
    ADMIN_MAGIC_TTL,
    ADMIN_PORT,
    ADMIN_PUBLIC_HOST,
    ADMIN_PUBLIC_URL,
    ADMIN_SECRET,
)


def _secret() -> str:
    """签名密钥必须显式配置。

    不再回退 API_KEY，也不再回退硬编码串：前者会把模型密钥变成会话密钥，
    后者在仓库里公开，等于任何人都能伪造 Dashboard 会话。
    """
    raw = (ADMIN_SECRET or "").strip()
    if not raw:
        raise RuntimeError(
            "未配置 QQ_ADMIN_SECRET。控制台拒绝签发/校验会话。"
            "请在 agent/.env 里设置一个随机串，例如 "
            "python -c \"import secrets;print(secrets.token_urlsafe(32))\""
        )
    return hashlib.sha256(f"admin-magic:{raw}".encode()).hexdigest()


def _serializer():
    try:
        from itsdangerous import URLSafeTimedSerializer
    except ImportError as e:
        raise RuntimeError("需要 itsdangerous（通常随 starlette/fastapi 安装）") from e
    return URLSafeTimedSerializer(_secret(), salt="qq-admin-magic")


def validate_secret() -> None:
    """启动时调用：缺 QQ_ADMIN_SECRET 直接拒绝启动，不静默降级。"""
    _secret()


def detect_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


def public_host() -> str:
    raw = (ADMIN_PUBLIC_HOST or "auto").strip()
    if not raw or raw.lower() in ("auto", "lan", "0.0.0.0"):
        return detect_lan_ip()
    return raw


def public_base_url(*, port: int | None = None) -> str:
    """Magic Link 基址：预设 URL > 隧道运行时 URL > http://局域网:port。"""
    port = ADMIN_PORT if port is None else port
    if ADMIN_PUBLIC_URL:
        return ADMIN_PUBLIC_URL.rstrip("/")
    try:
        from agent.admin.tunnel import get_public_base_url

        tun = get_public_base_url()
        if tun:
            return tun.rstrip("/")
    except Exception:
        pass
    return f"http://{public_host()}:{port}"


def issue_magic_token(*, user_qq: str, role: str = "user") -> str:
    qq = str(user_qq or "").strip()
    if not qq:
        raise ValueError("缺少用户 QQ")
    return _serializer().dumps({"qq": qq, "role": str(role or "user")})


def verify_magic_token(token: str, *, max_age: int | None = None) -> dict[str, Any]:
    max_age = ADMIN_MAGIC_TTL if max_age is None else max_age
    data = _serializer().loads(token, max_age=max_age)
    if not isinstance(data, dict):
        raise ValueError("token 无效")
    qq = str(data.get("qq") or "").strip()
    if not qq:
        raise ValueError("token 无用户身份")
    return {"qq": qq, "role": str(data.get("role") or "user")}


def magic_link_url(token: str, *, port: int, host: str | None = None) -> str:
    if host:
        return f"http://{host}:{port}/dash?token={token}"
    base = public_base_url(port=port)
    return f"{base}/dash?token={token}"


class AuthError(Exception):
    """鉴权失败：只暴露稳定文案，不把底层异常（签名/过期细节）带出去。"""

    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.status = status


def resolve_user(raw: str | None) -> dict[str, Any]:
    """把 cookie 或 query token 解析成身份；失败只给固定文案。"""
    if not raw:
        raise AuthError("需要 Magic Link 登录", 401)
    try:
        return verify_magic_token(raw)
    except AuthError:
        raise
    except Exception as exc:  # 签名错误 / 过期 / 格式错误
        raise AuthError("登录失效，请重新打开控制台", 401) from exc


def build_magic_link(*, user_qq: str, port: int, role: str = "user") -> str:
    token = issue_magic_token(user_qq=user_qq, role=role)
    return magic_link_url(token, port=port)


def cookie_secure_for_base() -> bool:
    base = public_base_url()
    return urlparse(base).scheme == "https"


def is_operator(user: dict) -> bool:
    """运维面（trace / metrics / plugins）的权限判断。

    两种人：显式 role=admin 的令牌，或配置里的主人 QQ。
    普通用户仍然可以看自己的记忆/待办/Vault，但看不到别人的运行轨迹。
    """
    from agent.config import OWNER_QQ

    if str((user or {}).get("role") or "") == "admin":
        return True
    owner = str(OWNER_QQ or "").strip()
    qq = str((user or {}).get("qq") or "").strip()
    return bool(owner) and bool(qq) and qq == owner


def operator_hint() -> str:
    return (
        "需要运维权限：把 QQ_OWNER_QQ 设成你的 QQ，"
        "或在本机执行 `python -m agent.admin` 生成 admin 链接。"
    )


def build_owner_magic_link(*, port: int, user_qq: str = "") -> str:
    from agent.config import OWNER_QQ

    return build_magic_link(user_qq=user_qq or OWNER_QQ, port=port)
