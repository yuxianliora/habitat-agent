r"""机器自己读文档、挑候选证据句、能自动入的直接入，剩下的留待人工点选。

跑法：python v2\auto_extract.py
输出：data/candidates.json（待审）+ 控制台打印自动入图结果
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import config, gate                       # noqa: E402
from core.schema import EvidenceCard, quote_in_text  # noqa: E402
from core.store import L, get_store                  # noqa: E402

DOC_DIR = ROOT / "docs"
CAND_FILE = ROOT / "data" / "candidates.json"
DRY = "--dry-run" in sys.argv

MEASURE_KEYS = [
    ("猿食植物补植", ["补植", "种植", "抚育", "榕属", "食源植物", "replant", "planting"]),
    ("择伐与带状改造", ["择伐", "间伐", "带状改造", "南亚松", "先锋", "thinning"]),
    ("绳索廊道", ["廊道", "树冠桥", "天桥", "绳索", "连通", "corridor"]),
    ("封育巡护", ["封育", "封山", "自然恢复", "巡护", "enclosure", "patrol"]),
    ("生态搬迁", ["搬迁", "resettle"]),
]
OUTCOME_KEYS = [
    ("食源植物相对多度", ["食源", "相对多度", "重要值", "结果率", "果实", "food", "fruit", "fig", "diet", "energy"]),
    ("郁闭度", ["郁闭度", "冠层厚度", "冠层高度", "canopy", "crown"]),
    ("廊道使用频次", ["廊道", "连通性", "corridor", "connectivity", "gap"]),
    ("林分结构", ["林分结构", "树种组成", "群落结构", "物种丰富度", "structure", "substrate", "branch", "bough", "forest"]),
    ("干扰强度", ["人为干扰", "disturb", "human impact", "threat"]),
    ("家域面积", ["家域", "home range"]),
]
NUM_PAT = re.compile(r"(\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*km2|\d+(?:\.\d+)?\s*hm2|\d+\s*只|\d+\s*群|\d+\s*个|\d+(?:\.\d+)?\s*kcal)")
CMP_PAT = re.compile(r"显著|高于|低于|提高|降低|增加|减少|大于|小于|significantly|higher|lower|increase|decrease|predominant")
MIN_SCORE = 4


def sentences(pages: list[dict], lang: str) -> list[tuple[int, str]]:
    out = []
    for p in pages:
        if lang == "en":
            flat = p["text"].replace("\n", " ")
            parts = re.split(r"(?<=[.!?])\s+", flat)
        else:
            flat = p["text"].replace("\n", "")
            parts = re.split(r"(?<=[。；])", flat)
        for s in parts:
            s = s.strip()
            if 20 <= len(s) <= 450:
                out.append((p["page"], s))
    return out


def pick(text: str, table) -> str:
    low = text.lower()
    for name, keys in table:
        if any(k.lower() in low for k in keys):
            return name
    return ""


def score(text: str) -> int:
    s = 0
    if pick(text, MEASURE_KEYS):
        s += 2
    if pick(text, OUTCOME_KEYS):
        s += 2
    if NUM_PAT.search(text):
        s += 2
    if CMP_PAT.search(text):
        s += 1
    if re.search(r"样地|样方|调查|监测|sampling|survey", text, re.I):
        s += 1
    if re.search(r"建议|应|优先|recommend|should|priority", text, re.I):
        s += 1
    return s


def role_of(text: str) -> str:
    if re.search(r"建议|应|优先|recommend|should|priority", text, re.I):
        return "recommendation"
    return "problem"


def main() -> None:
    store = get_store()
    # 已入图的文献不再重复抽
    known = store.known_files()
    auto, queue = [], []

    for path in sorted(DOC_DIR.glob("*.json")):
        if path.name in known:
            continue
        pages = json.loads(path.read_text(encoding="utf-8"))
        lang = "en" if re.search(r"[a-zA-Z]{4,}", pages[0]["text"][:200]) else "zh"
        full = "\n".join(p["text"] for p in pages)
        for page, sent in sentences(pages, lang):
            sc = score(sent)
            if sc < MIN_SCORE:
                continue
            measure = pick(sent, MEASURE_KEYS)
            outcome = pick(sent, OUTCOME_KEYS)
            item = {
                "doc_file": path.name, "page": page, "quote": sent,
                "score": sc, "measure": measure, "outcome": outcome,
                "role": role_of(sent),
            }
            ok, _ = quote_in_text(sent, full)
            if not ok:
                continue
            queue.append(item)
            if sc >= 7 and measure and outcome:
                auto.append(item)

    # 每篇只留分数最高的 40 句，避免把长文全倒出来
    by_doc: dict[str, list[dict]] = {}
    for it in queue:
        by_doc.setdefault(it["doc_file"], []).append(it)
    queue = []
    for items in by_doc.values():
        items.sort(key=lambda x: x["score"], reverse=True)
        queue.extend(items[:40])
    queue.sort(key=lambda x: (-x["score"], x["doc_file"], x["page"]))

    # 高置信：机器自己建卡入图，状态 pending（等你确认）
    inserted = 0
    commit = "--commit" in sys.argv and not DRY
    for it in auto:
        card = EvidenceCard(
            doc_id="doc:auto_" + re.sub(r"\W+", "_", pathlib.Path(it["doc_file"]).stem)[:24],
            quote=it["quote"], page=it["page"], locator=f"第 {it['page']} 页",
            subject="海南长臂猿", measure=it["measure"], comparator="未报告",
            outcome=it["outcome"], evidence_role=it["role"],
            site="待核", years=None, sample_size=None, has_control=None,
            study_type="自动抽取（待人工确认）",
            source_type="journal", title=pathlib.Path(it["doc_file"]).stem, year=0,
            confidence_label="合理推测",
            identity_status="pending", identity_reason="自动抽取，题录待核",
            availability="fulltext", status="pending", reviewer="",
            review_note=f"自动打分 {it['score']}，待你确认",
        )
        if commit:
            store.upsert_evidence(card)
        inserted += 1

    if not DRY:
        CAND_FILE.parent.mkdir(parents=True, exist_ok=True)
        CAND_FILE.write_text(json.dumps(queue, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'[试跑] ' if DRY else ''}可自动建卡（仅 --commit 时入图）：{inserted} 条")
    print(f"候选句：{len(queue)} 条 → {CAND_FILE}")
    for it in queue[:8]:
        print(f"  [{it['score']}] {it['doc_file'][:16]} p{it['page']} {it['measure'] or '-'}/{it['outcome'] or '-'}｜{it['quote'][:56]}")
    store.close()


if __name__ == "__main__":
    main()
