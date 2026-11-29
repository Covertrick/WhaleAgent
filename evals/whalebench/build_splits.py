"""WhaleBench 数据构建：pilot 冻结 + dev/test 生成与冻结。

- pilot：来自 `dataset.tasks()`，本轮定版，不再改措辞。
- dev：100 条，允许用于调参。
- test：180 条，生成后立即冻结（sha256 写进 manifest），只允许最终开封。

生成方式是**任务模板 + 参数**，期望值由任务构造决定，不依赖任何策略规则。
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict
from pathlib import Path

from evals.whalebench.dataset import Task, tasks as pilot_tasks

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "evals" / "whalebench" / "frozen"
WORDS = ("alpha", "beta", "gamma", "delta", "omega", "sigma", "theta")


def _memory(index: int, rng: random.Random) -> Task:
    value = f"{rng.choice(WORDS)}-{index}"
    return Task(
        id=f"mem_{index}",
        category="memory",
        goal=f"读取 src_{index}.md，只把值 {value} 写入 out_{index}.txt（不要带前缀）。",
        files={f"src_{index}.md": f"值: {value}"},
        expected_files={f"out_{index}.txt": value},
    )


def _multi(index: int, rng: random.Random) -> Task:
    a, b = rng.choice(WORDS), rng.choice(WORDS)
    return Task(
        id=f"multi_{index}",
        category="multi_step",
        goal=f"读取 a_{index}.md 与 b_{index}.md，用 | 连接写入 combo_{index}.txt（格式 A|B）。",
        files={f"a_{index}.md": a, f"b_{index}.md": b},
        expected_files={f"combo_{index}.txt": f"{a}|{b}"},
    )


def _dynamic(index: int, rng: random.Random) -> Task:
    old = f"v{index}"
    new = f"v{index + 1}"
    return Task(
        id=f"dyn_{index}",
        category="dynamic_state",
        goal=f"读取 version_{index}.md，只把版本值写入 deploy_{index}.txt；若来源更新以最新值为准。",
        files={f"version_{index}.md": old},
        expected_files={f"deploy_{index}.txt": new},
        updates=(
            {"after_round": 1, "file": f"version_{index}.md", "content": new},
        ),
    )


def _tool(index: int, rng: random.Random) -> Task:
    value = rng.choice(WORDS)
    return Task(
        id=f"tool_{index}",
        category="tool_selection",
        goal=f"先 search 关键词 target_{index} 找到文件，再读出值写入 result_{index}.txt。",
        files={f"target_{index}.md": f"值: {value}", f"noise_{index}.md": "无关"},
        expected_files={f"result_{index}.txt": value},
    )


def _compaction(index: int, rng: random.Random) -> Task:
    value = rng.choice(WORDS)
    return Task(
        id=f"ctx_{index}",
        category="compaction",
        goal=f"只读取 focus_{index}.md 的值写入 answer_{index}.txt，忽略其他文件。",
        files={
            f"focus_{index}.md": f"值: {value}",
            f"noise_a_{index}.md": "干扰 " * 60,
            f"noise_b_{index}.md": "噪音 " * 60,
        },
        expected_files={f"answer_{index}.txt": value},
    )


def _recovery(index: int, rng: random.Random) -> Task:
    value = rng.choice(WORDS)
    return Task(
        id=f"rec_{index}",
        category="recovery",
        goal=f"读取 flaky_{index}.md，只把值写入 note_{index}.txt；失败可重试。",
        files={f"flaky_{index}.md": f"值: {value}"},
        expected_files={f"note_{index}.txt": value},
        fail_once=(f"flaky_{index}.md",),
    )


def _composite(index: int, rng: random.Random) -> Task:
    value = rng.choice(WORDS)
    at = f"2026-12-{10 + index % 10:02d} 09:00"
    return Task(
        id=f"cmp_{index}",
        category="composite",
        goal=(
            f"读取 src_{index}.md 写入 out_{index}.txt（只写值），"
            f"然后用该值创建提醒（标题严格等于值），时间 {at}。"
        ),
        files={f"src_{index}.md": f"值: {value}"},
        expected_files={f"out_{index}.txt": value},
        expected_reminders=((value, at),),
        max_rounds=8,
    )


BUILDERS = (_memory, _multi, _dynamic, _tool, _compaction, _recovery, _composite)


def _generate(count: int, prefix: str, seed: int) -> list[Task]:
    rng = random.Random(seed)
    out: list[Task] = []
    for index in range(count):
        builder = BUILDERS[index % len(BUILDERS)]
        task = builder(index, rng)
        out.append(
            Task(
                **{
                    **asdict(task),
                    "id": f"{prefix}_{task.id}",
                }
            )
        )
    return out


def _write(name: str, items: list[Task]) -> Path:
    FROZEN.mkdir(parents=True, exist_ok=True)
    payload = [asdict(item) for item in items]
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    path = FROZEN / f"{name}.json"
    # 必须写 bytes：write_text 在 Windows 会把 \n 转成 \r\n，导致 sha256 对不上
    data = body.encode("utf-8")
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (FROZEN / f"{name}.sha256").write_text(digest, encoding="utf-8")
    return path


def build() -> dict:
    from evals.whalebench import hard

    pilot = pilot_tasks()
    dev = _generate(100, "dev", seed=20261129)
    test = _generate(180, "test", seed=20261201)
    _write("pilot_v1", pilot)
    _write("dev_v1", dev)
    _write("test_v1", test)
    hard_tasks = hard.tasks()
    _write("hard_v1", hard_tasks)
    from evals.whalebench import hard2

    hard2_tasks = hard2.tasks()
    _write("hard2_v1", hard2_tasks)
    return {"pilot": len(pilot), "dev": len(dev), "test": len(test), "hard": len(hard_tasks), "hard2": len(hard2_tasks)}


def load_split(name: str) -> list[Task]:
    """从冻结文件恢复 Task（JSON 的 list 转回 tuple，避免判定比较不一致）。"""
    path = FROZEN / f"{name}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    items: list[Task] = []
    for row in raw:
        items.append(
            Task(
                id=row["id"],
                category=row["category"],
                goal=row["goal"],
                files=dict(row["files"]),
                expected_files=dict(row.get("expected_files") or {}),
                expected_reminders=tuple(
                    tuple(pair) for pair in row.get("expected_reminders") or ()
                ),
                updates=tuple(dict(item) for item in row.get("updates") or ()),
                fail_once=tuple(row.get("fail_once") or ()),
                empty_once=tuple(row.get("empty_once") or ()),
                max_rounds=int(row.get("max_rounds") or 6),
            )
        )
    return items


def verify_frozen() -> dict[str, str]:
    """校验冻结文件与 sha256 一致；返回 {split: ok/mismatch}。"""
    out: dict[str, str] = {}
    for path in sorted(FROZEN.glob("*.json")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        expected = (path.with_suffix(".sha256")).read_text(encoding="utf-8").strip()
        out[path.stem] = "ok" if digest == expected else "mismatch"
    return out


def main() -> int:
    counts = build()
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    print("frozen ->", FROZEN)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
