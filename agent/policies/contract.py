"""Runtime Contract：任何策略都必须满足同一组约束，且配置可冻结、可追溯。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from agent.engine.runner import StepPolicy


class PolicyContractError(ValueError):
    pass


def _config_of(policy: Any) -> dict[str, Any]:
    raw = getattr(policy, "policy_config", None)
    if raw is None:
        raw = getattr(policy, "config", None)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise PolicyContractError("policy_config 必须是 dict")
    return dict(raw)


def fingerprint(name: str, version: str, config: dict[str, Any]) -> str:
    blob = json.dumps(
        {"name": name, "version": version, "config": config},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def contract_for_class(cls: type) -> dict[str, Any]:
    if not isinstance(cls, type) or not issubclass(cls, StepPolicy):
        raise PolicyContractError("策略必须继承 StepPolicy")
    if not callable(getattr(cls, "next_step", None)):
        raise PolicyContractError("策略必须实现 next_step")
    name = str(getattr(cls, "policy_name", "") or "").strip()
    version = str(getattr(cls, "policy_version", "") or "").strip()
    if not name or not version:
        from agent.policies import registry

        specs = registry.for_class(cls)
        if specs:
            name = name or specs[0].name
            version = version or specs[0].version
    if not name or not version:
        raise PolicyContractError("策略必须声明 policy_name 与 policy_version")
    return {
        "name": name,
        "version": version,
        "class": f"{cls.__module__}.{cls.__qualname__}",
        "sandboxed": True,
    }


def contract_for(policy: Any) -> dict[str, Any]:
    """冻结当前实例：名字、版本、配置指纹。引擎把它写进 trace。"""
    cls_info = contract_for_class(type(policy))
    config = _config_of(policy)
    try:
        json.dumps(config, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise PolicyContractError(f"policy_config 不可序列化: {exc}") from exc
    return {
        "name": cls_info["name"],
        "version": cls_info["version"],
        "class": cls_info["class"],
        "config": config,
        "fingerprint": fingerprint(cls_info["name"], cls_info["version"], config),
        "sandboxed": True,
    }
