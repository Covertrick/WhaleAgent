"""从技能清单生成运行时 ToolSpec。

风险与可逆性直接取 ``effect_class``（这是已有契约，不再另造一套）；
成本按工具名前缀估一个相对值；**领域前置条件默认空**——「写草稿前必须先读」
这类约束属于产品决策，不应由算法层凭空发明，留出 ``REQUIRES`` 表由业务填。
"""

from __future__ import annotations

from agent.harness.effect import EffectClass
from agent.harness.qq_skills import QQ_SKILL_MANIFESTS
from agent.harness.skill_contract import SkillManifest
from agent.tools.routing import ToolSpec

RISK_BY_EFFECT = {
    EffectClass.IDEMPOTENT: "low",
    EffectClass.RETRYABLE: "medium",
    EffectClass.REQUIRES_CONFIRM: "high",
    EffectClass.IRREVERSIBLE: "high",
}

COST_BY_PREFIX = (
    ("read", 1.0),
    ("get", 1.0),
    ("list", 1.0),
    ("search", 2.0),
    ("fetch", 2.0),
    ("download", 2.0),
    ("save", 3.0),
    ("write", 3.0),
    ("schedule", 3.0),
    ("send", 3.0),
    ("delete", 3.0),
    ("synthesize", 4.0),
)

# 业务前置：tool -> 需要先出现在世界里的标记（如 "did:search_vault"）
# 默认空。填进来之前，真实链路不会凭空拦截任何调用。
REQUIRES: dict[str, tuple[str, ...]] = {}


def cost_for(name: str) -> float:
    for prefix, value in COST_BY_PREFIX:
        if str(name).startswith(prefix):
            return value
    return 2.0


def spec_from_manifest(manifest: SkillManifest, *, requires: tuple[str, ...] = ()) -> ToolSpec:
    effect = manifest.effect_class
    irreversible = effect in (EffectClass.IRREVERSIBLE, EffectClass.REQUIRES_CONFIRM)
    return ToolSpec(
        name=manifest.name,
        effects=(f"did:{manifest.name}",),
        requires=requires,
        cost=cost_for(manifest.name),
        risk=RISK_BY_EFFECT.get(effect, "medium"),
        irreversible=irreversible,
    )


def build_specs(names: list[str] | None = None) -> dict[str, ToolSpec]:
    """默认覆盖 QQ 白名单；也可传工具名子集。"""
    selected = names if names is not None else list(QQ_SKILL_MANIFESTS)
    specs: dict[str, ToolSpec] = {}
    for name in selected:
        manifest = QQ_SKILL_MANIFESTS.get(name)
        if manifest is None:
            continue
        specs[name] = spec_from_manifest(
            manifest, requires=REQUIRES.get(name, ())
        )
    return specs
