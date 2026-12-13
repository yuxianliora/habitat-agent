r"""端到端演示：灌种子 -> 三关 -> 入图 -> 诊断 -> 决策 -> 报告。

跑法（PowerShell，在项目根）：
    $env:PYTHONPATH='E:\pylibs'
    python v2\run_demo.py

说明：演示文献是项目组编的合成文本，source_type=demo，标题带“演示”二字。
其中一篇假定“有全文”，只为展示“正式建议”这一态；真实使用时必须换成你的 PDF。
"""
from __future__ import annotations

import datetime as dt
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import config, decide, gate, report, search_links   # noqa: E402
from core.schema import EvidenceCard                           # noqa: E402
from core.store import get_store                               # noqa: E402


DEMO_DOCS = [
    {"uid": "doc:demo_replant_2024", "title": "海南长臂猿食源植物补植试验（演示）",
     "year": 2024, "doi": "", "source_type": "demo", "availability": "abstract"},
    {"uid": "doc:demo_corridor_2023", "title": "斧头岭绳索廊道使用监测（演示）",
     "year": 2023, "doi": "", "source_type": "demo", "availability": "abstract"},
    {"uid": "doc:demo_enclosure_2022", "title": "封育对低地雨林郁闭度的影响（演示）",
     "year": 2022, "doi": "", "source_type": "demo", "availability": "abstract"},
    {"uid": "doc:demo_replant_ctrl_2024", "title": "斧头岭食源植物补植对照试验（演示，假定有全文）",
     "year": 2024, "doi": "", "source_type": "demo", "availability": "fulltext"},
]


def demo_cards() -> list[EvidenceCard]:
    common = dict(
        subject="海南长臂猿", site="斧头岭", plot_id="patch:BWL-01",
        source_type="demo", identity_status="pending",
        confidence_label="合理推测", status="approved", reviewer="demo",
        reviewed_at=dt.datetime.now().isoformat(timespec="seconds"),
    )
    return [
        EvidenceCard(
            doc_id="doc:demo_replant_2024", title="海南长臂猿食源植物补植试验（演示）", year=2024,
            quote="在斧头岭补植高山榕，两年后食源植物相对多度从 1.2% 提高到 3.8%。",
            locator="第 3 页", measure="猿食植物补植", comparator="补植前",
            outcome="食源植物相对多度", effect_value="1.2%→3.8%", effect_metric="食源植物相对多度",
            effect_delta=2.6, years=2, sample_size=30, has_control=True, study_type="对照试验",
            availability="abstract", data_window="2022-2024",
            counter_search={"databases": ["知网", "万方", "OpenAlex", "Crossref"],
                            "keywords": ["海南长臂猿", "补植", "食源"], "hits": 0},
            **common,
        ),
        EvidenceCard(
            doc_id="doc:demo_corridor_2023", title="斧头岭绳索廊道使用监测（演示）", year=2023,
            quote="斧头岭布设 38 处绳索廊道后，使用频次由每月 2 次升至 11 次，但成年雄猿始终未通过。",
            locator="第 5 页", measure="绳索廊道", comparator="布设前",
            outcome="廊道使用频次", effect_value="2→11 次/月", effect_metric="廊道使用频次",
            effect_delta=9, years=1.5, sample_size=38, has_control=False, study_type="观测",
            availability="abstract", data_window="2021-2023",
            counter_search={"databases": ["知网", "OpenAlex"], "keywords": ["长臂猿", "廊道"], "hits": 1},
            **common,
        ),
        EvidenceCard(
            doc_id="doc:demo_enclosure_2022", title="封育对低地雨林郁闭度的影响（演示）", year=2022,
            quote="封育 3 年后，郁闭度由 52% 提高到 61%，但未设对照样地。",
            locator="第 4 页", measure="封育巡护", comparator="未设对照",
            outcome="郁闭度", effect_value="52%→61%", effect_metric="郁闭度",
            effect_delta=9, years=3, sample_size=None, has_control=False, study_type="观测",
            availability="abstract", data_window="2019-2022",
            counter_search={"databases": ["知网"], "keywords": ["封育", "郁闭度"], "hits": 0},
            **common,
        ),
        EvidenceCard(
            doc_id="doc:demo_replant_ctrl_2024", title="斧头岭食源植物补植对照试验（演示，假定有全文）",
            year=2024,
            quote="2021-2023 年在斧头岭 3 个固定样地补植高山榕，处理组食源植物相对多度由 1.2% 升至 3.9%，对照组由 1.1% 升至 1.3%。",
            locator="第 6 页，表 2", measure="猿食植物补植", comparator="未补植对照样地",
            outcome="食源植物相对多度", effect_value="处理组 1.2%→3.9%，对照组 1.1%→1.3%",
            effect_metric="食源植物相对多度", effect_delta=2.7, years=2, sample_size=30,
            has_control=True, study_type="对照试验",
            availability="fulltext", data_window="2021-2023",
            counter_search={"databases": ["知网", "万方", "OpenAlex", "Crossref"],
                            "keywords": ["海南长臂猿", "补植", "对照"], "hits": 0},
            **common,
        ),
    ]


def seed(store) -> None:
    for p in config.PATCHES:
        store.upsert_patch(p)
    for g in config.GROUPS:
        store.upsert_group(g)
    for t in config.TREES:
        store.upsert_tree(t)
    for m in config.MEASURES:
        store.upsert_measure(m)
    for prob in config.PROBLEM_RULES:
        store.upsert_problem(prob, f"indicator:{prob['target_indicator']}")
    for d in DEMO_DOCS:
        store.upsert_document(d)


def ingest_demo(store) -> dict[str, list[str]]:
    ids: dict[str, list[str]] = {}
    target = store.get_patch("patch:BWL-01")
    for card in demo_cards():
        g3 = gate.gate3_applicability(card, target)
        print(f"[三关] {card.measure} / {card.availability}：把握度 {g3['grade']}；"
              f"可用={g3['usable']}；迁移距离={g3['migration_level']}")
        eid = store.upsert_evidence(card)
        store.link_evidence_patch(eid, "patch:BWL-01")
        ids.setdefault(card.measure, []).append(eid)
    return ids


def log_counter_searches() -> None:
    """把“搜了哪几个库、什么词、几条命中”记进账本，报告才有据可写。"""
    search_links.log_search("海南长臂猿 补植 食源", ["知网", "万方", "OpenAlex", "Crossref"], hits=0)
    search_links.log_search("长臂猿 廊道", ["知网", "OpenAlex"], hits=1)
    search_links.log_search("封育 郁闭度", ["知网"], hits=0)


def build_edges(store, ids: dict[str, list[str]]) -> None:
    replant = ids.get("猿食植物补植", [])
    corridor = ids.get("绳索廊道", [])
    enclosure = ids.get("封育巡护", [])

    store.upsert_decision("measure:replant", "problem:food_scarcity", {
        "indicator": "食源植物相对多度",
        "condition": "海拔 780 米、低地雨林、退化次生林",
        "effect": "两年提高约 2.6 个百分点（处理组 1.2%→3.9%，对照组 1.1%→1.3%）",
        "time_to_effect": "2 年",
        "cost": "中",
        "risk": "需防南亚松、黄牛木压制",
        "confidence": "高",
        "evidence_ids": replant,
        "migration_level": 0,
        "status": "正式建议",
    })
    store.upsert_decision("measure:corridor", "problem:fragmentation", {
        "indicator": "廊道使用频次",
        "condition": "海拔 780 米、低地雨林、斑块隔离 4.5 公里",
        "effect": "使用频次 2→11 次/月；成年雄猿未通过",
        "time_to_effect": "1.5 年",
        "cost": "低",
        "risk": "不能宣称对全群有效",
        "confidence": "低",
        "evidence_ids": corridor,
        "migration_level": 0,
        "status": "参考",
    })
    store.upsert_decision("measure:enclosure", "problem:canopy_deficit", {
        "indicator": "郁闭度",
        "condition": "海拔 780 米、低地雨林",
        "effect": "3 年郁闭度 52%→61%（无对照）",
        "time_to_effect": "3 年",
        "cost": "低",
        "risk": "见效慢；无对照，效果可能含自然恢复",
        "confidence": "低",
        "evidence_ids": enclosure,
        "migration_level": 0,
        "status": "参考",
    })


def main() -> None:
    print(config.describe())
    store = get_store()
    run_id = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

    print("\n[1/5] 灌种子数据")
    seed(store)

    print("\n[2/5] 演示证据卡过第三关并入图")
    ids = ingest_demo(store)
    log_counter_searches()

    print("\n[3/5] 建决策边")
    build_edges(store, ids)

    print("\n[4/5] 读监测、诊断、决策")
    rows = decide.load_survey()
    row = next(r for r in rows if r["patch_id"] == "BWL-01")
    patch = store.get_patch("patch:BWL-01")
    problems = decide.diagnose(row)
    print("问题：" + "、".join(p["name"] for p in problems))
    items = decide.build_items(store, patch, problems)
    for it in items:
        print(f"  - {it['problem']} -> {it['measure']}：{it['status']}（{it['grade']}）")

    print("\n[5/5] 出报告")
    coverage = store.coverage()
    gaps = decide.gaps_of(items)
    md = report.render(patch, row, problems, items, coverage, gaps, run_id,
                       doc_stats={"total": 0, "fulltext": 0,
                                  "abstract": 0, "record": 0, "demo": len(DEMO_DOCS)})
    path = report.save(md, run_id, "BWL-01")
    print(f"\n报告已写入：{path}\n")
    print(md[:2200])
    print("\n[图库统计]", store.stats())
    store.close()


if __name__ == "__main__":
    main()
