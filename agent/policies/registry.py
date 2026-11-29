"""策略注册表：按 name@version 冻结，运行期不允许无名策略。

策略类只做决策，不持有执行器；真正的执行、账本、CAS 都在 runtime 层。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


class PolicyRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class PolicySpec:
    name: str
    version: str
    factory: Callable[..., Any]
    config: dict[str, Any] = field(default_factory=dict)
    description: str = ""


_REGISTRY: dict[tuple[str, str], PolicySpec] = {}


def register(spec: PolicySpec) -> PolicySpec:
    key = (spec.name.strip(), spec.version.strip())
    if not key[0] or not key[1]:
        raise PolicyRegistryError("策略 name/version 不能为空")
    existing = _REGISTRY.get(key)
    if existing is not None and existing.factory is not spec.factory:
        raise PolicyRegistryError(f"策略已注册且实现不同: {key[0]}@{key[1]}")
    _REGISTRY[key] = spec
    return spec


def resolve(name: str, version: str = "") -> PolicySpec:
    key_name = str(name or "").strip()
    key_version = str(version or "").strip()
    if not key_name:
        raise PolicyRegistryError("缺少策略名")
    if key_version:
        spec = _REGISTRY.get((key_name, key_version))
        if spec is None:
            raise PolicyRegistryError(f"未知策略: {key_name}@{key_version}")
        return spec
    candidates = [s for (n, _v), s in _REGISTRY.items() if n == key_name]
    if not candidates:
        raise PolicyRegistryError(f"未知策略: {key_name}")
    return sorted(candidates, key=lambda s: s.version)[-1]


def for_class(cls: type) -> list[PolicySpec]:
    """按实现类反查注册项（策略常把 name/version 放在实例上）。"""
    return [spec for spec in _REGISTRY.values() if spec.factory is cls]


def known() -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "version": spec.version,
            "config": dict(spec.config),
            "description": spec.description,
            "factory": f"{spec.factory.__module__}.{spec.factory.__qualname__}",
        }
        for spec in sorted(_REGISTRY.values(), key=lambda s: (s.name, s.version))
    ]


def register_builtin() -> None:
    from agent.policies.egaa import EGAAPolicy
    from agent.policies.react import ReActPolicy

    register(PolicySpec("react", "1", ReActPolicy, {}, "单步 ReAct：模型决定下一步"))
    register(PolicySpec("egaa", "2", EGAAPolicy, {}, "证据感知的计划执行"))


register_builtin()
