"""本机签发 Dashboard 链接。

    python -m agent.admin            # 给 QQ_OWNER_QQ 签 admin 链接
    python -m agent.admin 123456     # 指定 QQ
    python -m agent.admin --role user 123456

需要 ``QQ_ADMIN_SECRET``；控制台没在跑时也能先生成，启动后同一个 secret 有效。
"""

from __future__ import annotations

import sys

from agent.admin.auth import issue_magic_token, magic_link_url
from agent.config import ADMIN_BIND, ADMIN_PORT, ADMIN_PUBLIC_URL, OWNER_QQ


def _link_host_hint() -> str | None:
    """只听本机、又没隧道/固定域名时，链接必须用 127.0.0.1，否则打不开。"""
    loopback = (ADMIN_BIND or "").strip() in {"127.0.0.1", "localhost", "::1"}
    if not loopback or ADMIN_PUBLIC_URL:
        return None
    try:
        from agent.admin.tunnel import get_public_base_url

        if get_public_base_url():
            return None
    except Exception:
        pass
    return "127.0.0.1"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    role = "admin"
    if "--role" in args:
        index = args.index("--role")
        try:
            role = args[index + 1]
        except IndexError:
            print("--role 后需要值（admin / user）")
            return 2
        del args[index : index + 2]
    qq = (args[0] if args else OWNER_QQ or "").strip()
    if not qq:
        # 本机演示默认身份；只影响面板里显示的名字，权限来自 role=admin
        qq = "local"
    port = ADMIN_PORT or 8787
    try:
        token = issue_magic_token(user_qq=qq, role=role)
    except (RuntimeError, ValueError) as e:
        print(f"[admin] {e}")
        return 1
    print(magic_link_url(token, port=port, host=_link_host_hint()))
    if not ADMIN_PORT:
        print("（QQ_ADMIN_PORT 为 0：控制台未启动，先把它设为 8787 再运行 python -m agent）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
