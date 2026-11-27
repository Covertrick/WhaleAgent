"""检索评测数据集：合成语料 + 按意图分组的查询。

查询分五组，对应 Adaptive Retrieval 的意图：

- ``keyword``     主题词，考精确匹配
- ``paraphrase``  改写措辞，考语义/部分匹配
- ``exact_fact``  时间戳 / ID / 路径，考字面检索
- ``constraint``  「必须包含 X」，考约束型查询
- ``history``     「上次/之前/历史上」，考时间指代

``relevant`` 是文档 id 列表（通常两篇：主篇 + 同主题背景篇），
这样 recall 与 waste rate 才有意义。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

DATASET_DIR = Path(__file__).resolve().parent / "dataset"
FROZEN = DATASET_DIR / "frozen_v2.json"
MANIFEST = DATASET_DIR / "manifest_v2.json"

TOPICS = [
    (
        "上线窗口",
        "上线窗口改到了 2026-12-05T21:00:00+08:00，灰度批次 B3 分批放量。",
        "发布时间为什么推迟",
    ),
    (
        "回滚预案",
        "回滚检查项包括数据库迁移与缓存预热，operation_id=op_7f31。",
        "出问题怎么退回去",
    ),
    (
        "预算审批",
        "本季度预算上限 12 万，超出部分需要走加签流程。",
        "钱不够了找谁批",
    ),
    (
        "会议纪要",
        "周三例会确认了负责人分工，纪要写在 vault/项目/例会.md。",
        "上次开会谁负责什么",
    ),
    (
        "简历投递",
        "简历投递记录：字节 Agent 岗已投，等一面通知。",
        "找工作进展到哪一步",
    ),
    (
        "检索方案",
        "检索用混合方式，向量召回再叠关键词，减少专有名词漏召。",
        "怎么让搜索更准",
    ),
    (
        "压缩策略",
        "上下文压缩保留用户约束，历史对话归档为转录文件。",
        "聊太久怎么节省上下文",
    ),
    (
        "提醒机制",
        "截止提醒只在两侧资料都读完后创建，回执未知不重发。",
        "到点怎么催我",
    ),
]

EXACT_QUERIES = [
    ("2026-12-05T21:00:00+08:00", 0),
    ("operation_id=op_7f31", 1),
    ("vault/项目/例会.md", 3),
    ("预算上限 12 万", 2),
]

CONSTRAINT_QUERIES = [
    ("必须包含灰度批次", 0),
    ("必须提到回滚检查项", 1),
    ("预算上限必须写清楚", 2),
    ("负责人分工必须保留", 3),
]

HISTORY_QUERIES = [
    ("历史上讨论的上线窗口", 0),
    ("之前定的回滚预案", 1),
    ("上次聊的检索方案", 5),
    ("过去定的截止提醒", 7),
]

# 更多改写查询：压低单条查询带来的噪声（8 条时一条差 12.5 个百分点）
PARAPHRASE_EXTRA = [
    ("上线时间往后挪了是怎么回事", 0),
    ("回滚要准备哪些动作", 1),
    ("预算超了走什么流程", 2),
    ("例会定下来的分工", 3),
    ("简历投到哪一步了", 4),
    ("搜索怎么才能召回得准", 5),
    ("上下文太长该怎么处理", 6),
    ("到点提醒是怎么触发的", 7),
]


def build_corpus() -> list[dict]:
    """每个主题三篇：主篇 + 两篇同主题背景篇。"""
    docs: list[dict] = []
    for index, (title, text, _paraphrase) in enumerate(TOPICS):
        docs.append(
            {
                "id": f"d{index}_0",
                "title": title,
                "text": text,
                "topic": index,
                "primary": True,
            }
        )
        docs.append(
            {
                "id": f"d{index}_1",
                "title": title,
                "text": f"{title}的背景材料：与 {title} 相关的历史讨论。",
                "topic": index,
                "primary": False,
            }
        )
        docs.append(
            {
                "id": f"d{index}_2",
                "title": f"{title}（附录）",
                "text": f"{title}附录里列了流程与检查清单。",
                "topic": index,
                "primary": False,
            }
        )
    return docs


def _siblings(index: int) -> list[str]:
    return [f"d{index}_0", f"d{index}_1"]


def build_queries() -> list[dict]:
    queries: list[dict] = []
    for index, (title, _text, paraphrase) in enumerate(TOPICS):
        queries.append(
            {
                "id": f"q{index}_kw",
                "query": title,
                "type": "keyword",
                "intent": "exact_fact" if len(title) <= 4 else "default",
                "relevant": _siblings(index),
            }
        )
        queries.append(
            {
                "id": f"q{index}_pp",
                "query": paraphrase,
                "type": "paraphrase",
                "intent": "semantic",
                "relevant": _siblings(index),
            }
        )
    for index, (query, topic) in enumerate(EXACT_QUERIES):
        queries.append(
            {
                "id": f"q{index}_ex",
                "query": query,
                "type": "exact_fact",
                "intent": "exact_fact",
                "relevant": [f"d{topic}_0"],
            }
        )
    for index, (query, topic) in enumerate(CONSTRAINT_QUERIES):
        queries.append(
            {
                "id": f"q{index}_cs",
                "query": query,
                "type": "constraint",
                "intent": "constraint",
                "relevant": [f"d{topic}_0"],
            }
        )
    for index, (query, topic) in enumerate(HISTORY_QUERIES):
        queries.append(
            {
                "id": f"q{index}_hs",
                "query": query,
                "type": "history",
                "intent": "history",
                "relevant": _siblings(topic),
            }
        )
    for index, (query, topic) in enumerate(PARAPHRASE_EXTRA):
        queries.append(
            {
                "id": f"q{index}_pp2",
                "query": query,
                "type": "paraphrase",
                "intent": "semantic",
                "relevant": _siblings(topic),
            }
        )
    return queries


def _payload() -> str:
    return json.dumps(
        {"corpus": build_corpus(), "queries": build_queries()},
        ensure_ascii=False,
        indent=2,
    )


def freeze() -> dict:
    payload = _payload()
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    FROZEN.write_text(payload, encoding="utf-8", newline="\n")
    manifest = {
        "version": "v2",
        "corpus": len(build_corpus()),
        "queries": len(build_queries()),
        "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
    }
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def load() -> tuple[list[dict], list[dict]]:
    if not FROZEN.is_file():
        raise FileNotFoundError("缺少冻结数据：先跑 python -m evals.retrieval.freeze")
    payload = FROZEN.read_text(encoding="utf-8")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if hashlib.sha256(payload.encode("utf-8")).hexdigest() != manifest["sha256"]:
        raise RuntimeError("冻结数据集被修改：重新 freeze 并说明原因")
    data = json.loads(payload)
    return data["corpus"], data["queries"]
