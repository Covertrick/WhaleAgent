"""检索评测：V1 基线（冻结）+ V2 意图分组，四套策略对照。

    python -m evals.retrieval.evaluate

- ``results_v1.json``  在 V1 数据集上重跑 vector / hybrid / hybrid_rerank，
  用来证明旧结论可复现；
- ``results.json``     V2 数据集（28 条查询，五种意图）上跑四个模式，含 adaptive。

两版查询集合不同，**数字不能横向比较**，报告里分开列。
向量后端是离线哈希嵌入，都不调用真实模型。
"""

from __future__ import annotations

import json
import math
import os
import random
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from agent.compaction.tokens import count_text
from agent.knowledge.store import KnowledgeStore

from . import dataset as ds_v2
from . import dataset_v1 as ds_v1

ROOT = Path(__file__).resolve().parents[2]
V1_RESULTS = Path(__file__).resolve().parent / "results_v1.json"
V2_RESULTS = Path(__file__).resolve().parent / "results.json"
REPORT = ROOT / "docs" / "evaluation" / "retrieval.md"

V1_MODES = ("vector", "hybrid", "hybrid_rerank")
V2_MODES = ("vector", "hybrid", "hybrid_rerank", "adaptive")
TOP_K = 10
WINDOW = 5  # 公平窗口：所有模式都只看前 5 条，避免「少返回所以浪费率低」
RECALL_AT = 5


def _build_store(corpus: list[dict]) -> KnowledgeStore:
    store = KnowledgeStore(root=Path(tempfile.mkdtemp(prefix="bench-retrieval-")))
    store._vindex = None
    for doc in corpus:
        store.remember(
            user_id="u1",
            group_id="private",
            text=doc["text"],
            title=doc["title"],
            kind="note",
            source="corpus",
        )
    return store


def _relevant(query: dict) -> list[str]:
    value = query.get("relevant")
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _recall_at(rank: int) -> float:
    return 1.0 if 0 < rank <= RECALL_AT else 0.0


def _ndcg(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    dcg = 0.0
    for index, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in relevant:
            dcg += 1.0 / math.log2(index + 1)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0


def _first_rank(ranked: list[str], relevant: set[str]) -> int:
    for index, doc_id in enumerate(ranked, start=1):
        if doc_id in relevant:
            return index
    return 0


def _paired_delta(
    rows: list[dict], mode_a: str, mode_b: str, key: str, *, n: int = 2000, seed: int = 20261127
) -> dict:
    """按 query_id 配对，对差值做 bootstrap，给 95% 区间。"""
    left = {r["query_id"]: r[key] for r in rows if r["mode"] == mode_a}
    right = {r["query_id"]: r[key] for r in rows if r["mode"] == mode_b}
    ids = sorted(set(left) & set(right))
    if not ids:
        return {}
    diffs = [left[i] - right[i] for i in ids]
    mean = sum(diffs) / len(diffs)
    rng = random.Random(seed)
    samples = sorted(
        sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(n)
    )
    return {
        "delta": round(mean, 4),
        "lo": round(samples[int(0.025 * n)], 4),
        "hi": round(samples[int(0.975 * n)], 4),
        "n": len(diffs),
    }


def evaluate_dataset(dataset_mod, modes: tuple[str, ...]) -> dict:
    corpus = dataset_mod.build_corpus()
    queries = dataset_mod.build_queries()
    store = _build_store(corpus)
    doc_ids = [doc["id"] for doc in corpus]
    rec_to_doc = {
        record.id: doc_ids[index] for index, record in enumerate(store._records)
    }
    texts = {doc["id"]: doc["text"] for doc in corpus}

    rows: list[dict] = []
    for mode in modes:
        with patch.dict(os.environ, {"QQ_RETRIEVAL": mode}):
            for query in queries:
                relevant = set(_relevant(query))
                started = time.perf_counter()
                hits = store.recall(
                    user_id="u1", query=query["query"], top_k=TOP_K, touch=False
                )
                latency_ms = (time.perf_counter() - started) * 1000
                ranked_all = [rec_to_doc[r.id] for r, _ in hits if r.id in rec_to_doc]
                ranked = ranked_all[:WINDOW]
                rank = _first_rank(ranked, relevant)
                retrieved = len(ranked)
                relevant_hits = sum(1 for doc_id in ranked if doc_id in relevant)
                rows.append(
                    {
                        "mode": mode,
                        "query_id": query["id"],
                        "type": query["type"],
                        "intent": query.get("intent", query["type"]),
                        "query": query["query"],
                        "rank": rank,
                        "retrieved": retrieved,
                        # 集合召回：检索到多少相关文档 / 全部相关文档。
                        # 用命中率会让「少返回」的系统显得更差，不公平。
                        "recall": round(
                            relevant_hits / len(relevant), 4
                        ) if relevant else 0.0,
                        "hit@5": _recall_at(rank),
                        "rr": round(1.0 / rank, 4) if rank else 0.0,
                        "ndcg@10": round(_ndcg(ranked, relevant, k=WINDOW), 4),
                        "waste_rate": round(
                            1 - relevant_hits / retrieved, 4
                        ) if retrieved else 0.0,
                        "context_tokens": sum(
                            count_text(texts[doc_id]) for doc_id in ranked
                        ),
                        "latency_ms": round(latency_ms, 3),
                    }
                )
    return {"rows": rows, "queries": len(queries), "docs": len(corpus)}


def _aggregate(rows: list[dict]) -> dict:
    if not rows:
        return {}
    count = len(rows)
    return {
        "recall": round(sum(r["recall"] for r in rows) / count, 4),
        "hit@5": round(sum(r["hit@5"] for r in rows) / count, 4),
        "mrr@10": round(sum(r["rr"] for r in rows) / count, 4),
        "ndcg@10": round(sum(r["ndcg@10"] for r in rows) / count, 4),
        "waste_rate": round(sum(r["waste_rate"] for r in rows) / count, 4),
        "context_tokens": round(sum(r["context_tokens"] for r in rows) / count),
        "retrieved": round(sum(r["retrieved"] for r in rows) / count, 2),
        "latency_ms": round(sum(r["latency_ms"] for r in rows) / count, 2),
        "queries": count,
    }


def summarize(payload: dict, modes: tuple[str, ...]) -> dict:
    rows = payload["rows"]
    overall = {mode: _aggregate([r for r in rows if r["mode"] == mode]) for mode in modes}
    types = sorted({r["type"] for r in rows})
    by_type = {
        mode: {
            t: _aggregate([r for r in rows if r["mode"] == mode and r["type"] == t])
            for t in types
        }
        for mode in modes
    }
    compare: dict[str, dict] = {}
    if "adaptive" in modes and "hybrid_rerank" in modes:
        for key in ("recall", "ndcg@10", "waste_rate", "context_tokens"):
            compare[key] = _paired_delta(rows, "adaptive", "hybrid_rerank", key)
    return {
        "overall": overall,
        "by_type": by_type,
        "types": types,
        "compare": compare,
    }


class _FrozenV2:
    """把冻结文件包装成 dataset 模块的接口。"""

    def __init__(self, corpus: list[dict], queries: list[dict]) -> None:
        self._corpus = corpus
        self._queries = queries

    def build_corpus(self) -> list[dict]:
        return self._corpus

    def build_queries(self) -> list[dict]:
        return self._queries


def main() -> int:
    v1_payload = evaluate_dataset(ds_v1, V1_MODES)
    v1_summary = summarize(v1_payload, V1_MODES)
    V1_RESULTS.write_text(
        json.dumps({"summary": v1_summary, **v1_payload}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    v2_corpus, v2_queries = ds_v2.load()
    v2_manifest = json.loads(ds_v2.MANIFEST.read_text(encoding="utf-8"))
    v2_payload = evaluate_dataset(_FrozenV2(v2_corpus, v2_queries), V2_MODES)
    v2_payload["manifest"] = v2_manifest
    v2_summary = summarize(v2_payload, V2_MODES)
    V2_RESULTS.write_text(
        json.dumps({"summary": v2_summary, **v2_payload}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    _write_report(v1_summary, v2_summary, v2_manifest)
    print("V1（16 查询，冻结基线）")
    _print_table(v1_summary, V1_MODES)
    v2_queries = v2_summary["overall"]["hybrid"]["queries"]
    print(f"\nV2（{v2_queries} 查询，含 adaptive）")
    _print_table(v2_summary, V2_MODES)
    print(f"\nV1 原始行：{V1_RESULTS.relative_to(ROOT)}")
    print(f"V2 原始行：{V2_RESULTS.relative_to(ROOT)}")
    print(f"报告：{REPORT.relative_to(ROOT)}")
    return 0


def _write_report(v1: dict, v2: dict, manifest: dict) -> None:
    lines = [
        "# 检索对照：V1 基线与 V2 意图分组",
        "",
        f"V2 冻结数据 `{manifest['version']}`：{manifest['corpus']} 篇文档、"
        f"{manifest['queries']} 条查询，sha256 `{manifest['sha256'][:16]}…`。",
        "由 `python -m evals.retrieval.evaluate` 生成，不调用真实模型；向量后端是",
        "离线哈希嵌入。两版数据集的查询集合不同，**不能跨版本比数字**。",
        "",
        "## V1：冻结基线（16 查询，3 个模式可复现）",
        "",
        "保留这一节的目的：确认新代码没有改坏旧结论。V1 数据见 `dataset_v1.py`。",
        "",
        "| 模式 | 召回率 | 命中@5 | MRR@10 | nDCG@10 | 浪费率 | 返回条数 | token | 延迟(ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in v1["overall"].items():
        lines.append(
            f"| `{name}` | {row['recall']:.1%} | {row['hit@5']:.1%} | {row['mrr@10']:.3f} | "
            f"{row['ndcg@10']:.3f} | {row['waste_rate']:.1%} | {row['retrieved']:.1f} | "
            f"{row['context_tokens']} | {row['latency_ms']:.2f} |"
        )
    lines += [
        "",
        "## V2：按意图分组（36 查询，4 个模式）",
        "",
        "| 模式 | 召回率 | 命中@5 | MRR@10 | nDCG@10 | 浪费率 | 返回条数 | token | 延迟(ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in v2["overall"].items():
        lines.append(
            f"| `{name}` | {row['recall']:.1%} | {row['hit@5']:.1%} | {row['mrr@10']:.3f} | "
            f"{row['ndcg@10']:.3f} | {row['waste_rate']:.1%} | {row['retrieved']:.1f} | "
            f"{row['context_tokens']} | {row['latency_ms']:.2f} |"
        )
    lines += [
        "",
        "### adaptive − hybrid_rerank（按 query 配对，bootstrap 2000 次）",
        "",
        "| 指标 | 差值 | 95% 区间 | 配对数 |",
        "| --- | ---: | --- | ---: |",
    ]
    for key, row in (v2.get("compare") or {}).items():
        if not row:
            continue
        if key == "context_tokens":
            delta = f"{row['delta']:+.0f} token"
            interval = f"[{row['lo']:+.0f}, {row['hi']:+.0f}]"
        else:
            delta = f"{row['delta'] * 100:+.1f} pt"
            interval = f"[{row['lo'] * 100:+.1f}, {row['hi'] * 100:+.1f}] pt"
        lines.append(f"| {key} | {delta} | {interval} | {row['n']} |")
    lines += [
        "",
        "区间跨 0 就说明「在这批样本上分不出胜负」，不要把它写成提升。",
        "",
        "### 按查询类型（V2，recall@5 / 浪费率）",
        "",
        "| 模式 | " + " | ".join(v2["types"]) + " |",
        "| --- | " + " | ".join("---:" for _ in v2["types"]) + " |",
    ]
    for name, per_type in v2["by_type"].items():
        cells = " | ".join(
            f"{per_type[t]['recall']:.0%} / {per_type[t]['waste_rate']:.0%}"
            for t in v2["types"]
        )
        lines.append(f"| `{name}` | {cells} |")
    lines += [
        "",
        "## 怎么读",
        "",
        "- `waste_rate` = 召回结果里不相关文档的比例。Agent 记忆场景下它比 recall 更贵：",
        "  无关内容会直接进上下文并干扰判断。",
        "- `adaptive` 先判意图再选通道与 top-k：精确事实只走 FTS、取 2 条；语义改写走向量 +",
        "  rerank；两路都不确定时补通道重融合一次。",
        "- 哈希嵌入不是语义模型，`paraphrase` 组的天花板由它决定，换 fastembed 后必须重跑。",
        "",
        "## 已知局限",
        "",
        "- 合成语料 24 篇、查询 28 条，规模小、模板化，真实语料会更难。",
        "- 意图分类是规则实现，未与模型分类器对照。",
        "- 单次运行，规则系统确定性，暂不需要置信区间。",
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def _print_table(summary: dict, modes: tuple[str, ...]) -> None:
    header = f"{'模式':<16}{'召回':>8}{'命中':>8}{'MRR':>8}{'nDCG':>8}{'浪费':>8}{'条数':>6}{'token':>7}{'ms':>7}"
    print(header)
    print("-" * len(header))
    for mode in modes:
        row = summary["overall"][mode]
        print(
            f"{mode:<16}{row['recall']:>7.1%}{row['hit@5']:>8.1%}{row['mrr@10']:>8.3f}"
            f"{row['ndcg@10']:>8.3f}{row['waste_rate']:>8.1%}{row['retrieved']:>6.1f}"
            f"{row['context_tokens']:>7}{row['latency_ms']:>7.2f}"
        )


if __name__ == "__main__":
    raise SystemExit(main())
