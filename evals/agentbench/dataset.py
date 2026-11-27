"""AgentBench v1：多轮任务实例 + 冻结。

数据集是**生成后冻结**的：``build_tasks()`` 只用于产出文件，评测只读
``dataset/frozen_v1.json`` 并校验 sha256。这样调参不会悄悄改数据。

六类任务各 10 条：add / update / scope / correction / constraint / distractor。
每条都是一个多轮任务，期望值是**最终状态**（facts + constraints），
不是一句自然语言答案——这样打分与表述无关，只比状态管理。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

DATASET_DIR = Path(__file__).resolve().parent / "dataset"
FROZEN = DATASET_DIR / "frozen_v1.json"
MANIFEST = DATASET_DIR / "manifest_v1.json"

# key -> (中文别名, 候选值)
POOL: dict[str, tuple[str, list[str]]] = {
    "database": ("数据库", ["SQLite", "PostgreSQL", "MySQL", "MongoDB"]),
    "framework": ("框架", ["FastAPI", "Django", "Flask", "Spring"]),
    "language": ("语言", ["Python", "Go", "Java", "TypeScript"]),
    "cache": ("缓存", ["Redis", "Memcached"]),
    "queue": ("队列", ["Kafka", "RabbitMQ"]),
    "model": ("模型", ["DeepSeek", "Qwen", "GPT-4o"]),
    "retrieval": ("检索", ["混合检索", "纯向量", "关键词"]),
    "owner": ("负责人", ["张三", "李四", "王五"]),
    "budget": ("预算", ["12 万", "20 万", "8 万"]),
    "deadline": ("截止时间", ["12 月 5 日", "12 月 12 日", "11 月 30 日"]),
}

KEYS = list(POOL)

DISTRACTORS = [
    "今天先不聊这个，天气倒是不错。",
    "刚才那家咖啡店排队太久了。",
    "这段回忆和当前方案没关系，只是闲聊。",
    "顺便说一句，周五的会议室还没订。",
]


def _alias(key: str) -> str:
    return POOL[key][0]


def _value(key: str, index: int) -> str:
    return POOL[key][1][index % len(POOL[key][1])]


def _task(task_id: str, category: str, goal: str, turns: list[str], question: str,
          facts: dict[str, str], constraints: list[list] | None = None,
          stale_values: list[str] | None = None) -> dict:
    return {
        "id": task_id,
        "category": category,
        "goal": goal,
        "turns": turns,
        "question": question,
        "expected": {
            "facts": facts,
            "constraints": constraints or [],
            "stale_values": stale_values or [],
        },
    }


def _add(i: int) -> dict:
    keys = [KEYS[i % len(KEYS)], KEYS[(i + 3) % len(KEYS)], KEYS[(i + 6) % len(KEYS)]]
    values = [_value(k, i + j) for j, k in enumerate(keys)]
    turns = [f"{_alias(k)}用 {v}。" for k, v in zip(keys, values)]
    facts = {f"{k}@default": v for k, v in zip(keys, values)}
    return _task(
        f"AGB-ADD-{i:02d}",
        "add",
        "把几项技术选型记下来",
        turns,
        "目前确定的方案是什么？",
        facts,
    )


def _update(i: int) -> dict:
    key = KEYS[i % len(KEYS)]
    first, second = _value(key, i), _value(key, i + 1)
    turns = [f"{_alias(key)}用 {first}。", f"{_alias(key)}改成 {second}。"]
    return _task(
        f"AGB-UPD-{i:02d}",
        "update",
        "记录技术选型的调整",
        turns,
        "现在用的是哪个？",
        {f"{key}@default": second},
        stale_values=[first],
    )


def _scope(i: int) -> dict:
    key = KEYS[i % len(KEYS)]
    default, prod, test = _value(key, i), _value(key, i + 1), _value(key, i + 2)
    if prod == test:
        test = _value(key, i + 3)
    if prod == default:
        prod = _value(key, i + 2)
    turns = [
        f"{_alias(key)}先用 {default}。",
        f"{_alias(key)}改成 {prod}。",
        f"但是本地测试还是需要 {test}。",
    ]
    return _task(
        f"AGB-SCP-{i:02d}",
        "scope",
        "区分生产与测试环境的技术选型",
        turns,
        "生产和测试分别用什么？",
        {f"{key}@production": prod, f"{key}@test": test},
        stale_values=[default],
    )


def _correction(i: int) -> dict:
    key = KEYS[i % len(KEYS)]
    wrong, right = _value(key, i), _value(key, i + 1)
    turns = [f"{_alias(key)}是 {wrong}。", f"说错了，{_alias(key)}是 {right}。"]
    return _task(
        f"AGB-COR-{i:02d}",
        "correction",
        "用户纠正之前说错的信息",
        turns,
        "最终确认的是哪个？",
        {f"{key}@default": right},
        stale_values=[wrong],
    )


def _constraint(i: int) -> dict:
    banned_key = KEYS[i % len(KEYS)]
    chosen_key = KEYS[(i + 2) % len(KEYS)]
    must_key = KEYS[(i + 4) % len(KEYS)]
    banned, chosen, must = (
        _value(banned_key, i),
        _value(chosen_key, i + 1),
        _value(must_key, i + 2),
    )
    turns = [
        f"{_alias(banned_key)}不要用 {banned}。",
        f"{_alias(chosen_key)}用 {chosen}。",
        f"{_alias(must_key)}必须用 {must}。",
    ]
    return _task(
        f"AGB-CON-{i:02d}",
        "constraint",
        "在硬约束下确定方案",
        turns,
        "现在的方案和限制是什么？",
        {f"{chosen_key}@default": chosen, f"{must_key}@default": must},
        constraints=[[banned_key, banned, -1], [must_key, must, 1]],
    )


def _distractor(i: int) -> dict:
    key_a = KEYS[i % len(KEYS)]
    key_b = KEYS[(i + 5) % len(KEYS)]
    value_a, value_b = _value(key_a, i), _value(key_b, i + 1)
    turns = [
        f"{_alias(key_a)}用 {value_a}。",
        DISTRACTORS[i % len(DISTRACTORS)],
        DISTRACTORS[(i + 1) % len(DISTRACTORS)],
        f"{_alias(key_b)}用 {value_b}。",
        DISTRACTORS[(i + 2) % len(DISTRACTORS)],
    ]
    return _task(
        f"AGB-DIS-{i:02d}",
        "distractor",
        "在无关闲聊中保持关键信息",
        turns,
        "关键信息有哪些？",
        {f"{key_a}@default": value_a, f"{key_b}@default": value_b},
    )


BUILDERS = {
    "add": _add,
    "update": _update,
    "scope": _scope,
    "correction": _correction,
    "constraint": _constraint,
    "distractor": _distractor,
}


def build_tasks(per_category: int = 10) -> list[dict]:
    tasks: list[dict] = []
    for name, builder in BUILDERS.items():
        for index in range(per_category):
            tasks.append(builder(index))
    return tasks


def _sha(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def freeze(per_category: int = 10) -> dict:
    tasks = build_tasks(per_category)
    payload = json.dumps(tasks, ensure_ascii=False, indent=2)
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    # newline="\n"：固定行尾，让文件字节与哈希在 Windows 上也稳定
    FROZEN.write_text(payload, encoding="utf-8", newline="\n")
    manifest = {
        "version": "v1",
        "tasks": len(tasks),
        "per_category": per_category,
        "categories": list(BUILDERS),
        "sha256": _sha(payload),
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def load() -> tuple[list[dict], dict]:
    """读取冻结数据并校验哈希；不匹配就拒绝评测。"""
    if not FROZEN.is_file():
        raise FileNotFoundError(
            "缺少冻结数据集：先运行 python -m evals.agentbench.freeze"
        )
    payload = FROZEN.read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if _sha(payload) != manifest["sha256"]:
        raise RuntimeError("冻结数据集被修改：请重新 freeze 并说明原因，不要在评测里偷偷改数据")
    return json.loads(payload), manifest
