r"""把中文期刊 PDF 接成证据卡：锚点定位原句 → 人工判定 PECO/角色 → 过第三关 → 入图。

原则：机器只负责“这句话确实在原文里”，判断由人做。
跑法：python v2\ingest_pdf.py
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
from core.schema import EvidenceCard                # noqa: E402
from core.store import L, R, get_store              # noqa: E402

DOC_DIR = ROOT / "docs"

DOCS = {
    "liu2022": {
        "json": "2023-0001.json", "lang": "zh", "uid": "doc:liu2022_forest_community",
        "title": "海南长臂猿不同海拔栖息地的森林群落特征",
        "year": 2022, "doi": "10.12356/j.2096-8884.2023-0001",
        "site": "霸王岭", "sample": 122, "years": None,
        "study_type": "样地调查",
    },
    "bi2022": {
        "json": "2022-0070.json", "lang": "zh", "uid": "doc:bi2022_suitable_habitat",
        "title": "基于环境变量的海南长臂猿适宜栖息地识别",
        "year": 2022, "doi": "10.12356/j.2096-8884.2022-0070",
        "site": "海南热带雨林国家公园", "sample": 111, "years": 1,
        "study_type": "物种分布模型",
    },
    "li2022": {
        "json": "海南长臂猿栖息地植被类型分类_李哲.json", "lang": "zh",
        "uid": "doc:li2022_vegetation",
        "title": "海南长臂猿栖息地植被类型分类",
        "year": 2022, "doi": "10.12356/j.2096-8884.2022-0082",
        "site": "霸王岭", "sample": 122, "years": None,
        "study_type": "植被调查与分类制图",
    },
    "zhong2025": {
        "json": "sciadv.adv4828(1).json", "lang": "en",
        "uid": "doc:zhong2025_sciadv",
        "title": "Science-based suggestions to save the world's rarest primate species Nomascus hainanus",
        "year": 2025, "doi": "10.1126/sciadv.adv4828",
        "site": "霸王岭", "sample": 42, "years": 2,
        "study_type": "野外调查与历史数据分析",
    },
    "cai2026": {
        "json": "zoag072.json", "lang": "en",
        "uid": "doc:cai2026_positional",
        "title": "How to be a canopy dweller? Positional behavior of Hainan gibbons (Nomascus hainanus) living in the tropical forest of Hainan Island, China",
        "year": 2026, "doi": "10.1093/cz/zoag072",
        "site": "霸王岭", "sample": 3, "years": 2,
        "study_type": "行为观察",
    },
}

# anchor 必须是原文连续片段；脚本据此截出整句作为 quote
CARDS = [
    # ---------------- 柳帅 2022
    {
        "doc": "liu2022", "anchor": "食源植物相对多度显著高于低海拔生境",
        "measure": "", "outcome": "食源植物相对多度", "role": "problem",
        "comparator": "高海拔原始林 vs 低海拔次生林", "control": True,
        "effect": "t=−2.92, P=0.004", "metric": "食源植物相对多度",
        "label": "已证实", "note": "低海拔食源相对多度显著低于高海拔",
    },
    {
        "doc": "liu2022", "anchor": "南亚松（Pinus latteri, IV=7.57%）",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "低海拔次生林", "control": False,
        "effect": "南亚松重要值 IV=7.57%", "metric": "重要值",
        "label": "已证实", "note": "南亚松是低海拔大径级优势种",
    },
    {
        "doc": "liu2022", "anchor": "生境内大量分布的南亚松限制了群落内其他食源树种生长",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "高海拔原始林", "control": True,
        "effect": "", "metric": "林分结构",
        "label": "已证实", "note": "作者结论：南亚松压制食源树种",
    },
    {
        "doc": "liu2022", "anchor": "需适当考虑择伐低海拔生境内的南亚松",
        "measure": "择伐与带状改造", "outcome": "林分结构", "role": "recommendation",
        "comparator": "无", "control": False,
        "effect": "", "metric": "林分结构",
        "label": "合理推测", "note": "作者建议，无实施效果数据",
    },
    # ---------------- 毕玉 2022
    {
        "doc": "bi2022", "anchor": "适宜栖息地的面积为272.76",
        "measure": "", "outcome": "适宜栖息地面积", "role": "problem",
        "comparator": "全国家公园规划面积", "control": False,
        "effect": "272.76 km2，占规划面积 6.39%", "metric": "适宜栖息地面积",
        "label": "已证实", "note": "适宜栖息地极少",
    },
    {
        "doc": "bi2022", "anchor": "次适宜区面积达1 309.02",
        "measure": "", "outcome": "适宜栖息地面积", "role": "problem",
        "comparator": "适宜区 272.76 km2", "control": False,
        "effect": "1 309.02 km2", "metric": "次适宜区面积",
        "label": "已证实", "note": "廊道缓冲空间大",
    },
    {
        "doc": "bi2022", "anchor": "建议有针对性地恢复和管理连接适宜栖息地之间的次适宜区域",
        "measure": "绳索廊道", "outcome": "廊道使用频次", "role": "recommendation",
        "comparator": "无", "control": False,
        "effect": "", "metric": "连通性",
        "label": "合理推测", "note": "作者建议，无廊道使用数据",
    },
    {
        "doc": "bi2022", "anchor": "旱季可利用果实不足和高大食源植物匮乏",
        "measure": "", "outcome": "食源植物相对多度", "role": "problem",
        "comparator": "无", "control": False,
        "effect": "", "metric": "旱季食源",
        "label": "已证实", "note": "旱季食源是种群恢复瓶颈",
    },
    # ---------------- 李哲 2022
    {
        "doc": "li2022", "anchor": "食源植物共包含14 个群系",
        "measure": "", "outcome": "食源群系面积", "role": "problem",
        "comparator": "全栖息地植被 32 个群系", "control": False,
        "effect": "低地 1 960.32 hm2（60.92%）+ 山地 1 141.32 hm2（35.47%）",
        "metric": "食源群系面积",
        "label": "已证实", "note": "食源群系以低地雨林为主，面积约 3 101.64 hm2",
    },
    {
        "doc": "li2022", "anchor": "而E 家族群所有植被类型均属于热带低地雨林",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "A、B、C、D 家族群", "control": True,
        "effect": "E 群植被类型单一，全属低地雨林", "metric": "植被型多样性",
        "label": "已证实", "note": "E 群栖息地植被最单一",
    },
    {
        "doc": "li2022", "anchor": "分别包含13、17、1、1 个群系",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "无", "control": False,
        "effect": "4 个植被型、32 个群系", "metric": "群系数量",
        "label": "已证实", "note": "栖息地植被分类底图",
    },
    # ---------------- Zhong 2025, Sci. Adv.
    {
        "doc": "zhong2025", "anchor": "confined the remaining population to an area of approximately 14 km2",
        "measure": "", "outcome": "适宜栖息地面积", "role": "problem",
        "comparator": "历史分布区", "control": False,
        "effect": "约 14 km2", "metric": "有效栖息地面积",
        "label": "已证实", "note": "现存种群被压缩在约 14 km2",
    },
    {
        "doc": "zhong2025", "anchor": "isolated from the current Hainan gibbon population by a highway",
        "measure": "", "outcome": "适宜栖息地面积", "role": "problem",
        "comparator": "当前种群所在斑块", "control": False,
        "effect": "约 10 km2 原始林/老龄次生林，被公路隔离", "metric": "可利用斑块面积",
        "label": "已证实", "note": "有一块 10 km2 成熟林被公路隔开，是廊道的具体目标",
    },
    {
        "doc": "zhong2025", "anchor": "population gradually increased to 42 individuals by 2024",
        "measure": "", "outcome": "种群规模", "role": "problem",
        "comparator": "2003 年 13 只", "control": True,
        "effect": "42 只 / 7 群 / 12 只繁殖雌性（2024）", "metric": "种群数量",
        "label": "已证实", "note": "种群在增长，但基数极小",
    },
    {
        "doc": "zhong2025", "anchor": "signaling a high risk for inbreeding",
        "measure": "", "outcome": "遗传多样性", "role": "problem",
        "comparator": "历史配对", "control": False,
        "effect": "新形成配偶亲缘度上升", "metric": "近交风险",
        "label": "已证实", "note": "近交风险高，是种群长期存续的独立威胁",
    },
    {
        "doc": "zhong2025", "anchor": "annual average daily energy expenditure",
        "measure": "", "outcome": "食源植物相对多度", "role": "problem",
        "comparator": "圈养黄颊长臂猿", "control": True,
        "effect": "DEE 427.14 kcal/day；NEI 508.44 kcal/day（净摄入 > 支出）",
        "metric": "能量收支",
        "label": "已证实",
        "note": "当前食源能量上够吃，与“食源相对多度低”方向不同，属争议证据",
    },
    {
        "doc": "zhong2025", "anchor": "should prioritize expanding available habitat over restoring existing habitat",
        "measure": "绳索廊道", "outcome": "廊道使用频次", "role": "recommendation",
        "comparator": "修复现有栖息地", "control": False,
        "effect": "", "metric": "栖息地扩张优先级",
        "label": "合理推测", "note": "主张优先扩廊道，而不是先修现有林",
    },
    # ---------------- Cai 2026, Current Zoology
    {
        "doc": "cai2026", "anchor": "sitting (51.1%), brachiation (26.5%)",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "无", "control": False,
        "effect": "sit 51.1%、brachiation 26.52%、suspend 13.94%、leap 3.47%",
        "metric": "姿势谱",
        "label": "已证实", "note": "14 种姿势，臂行占 26.5%，是主要移动方式",
    },
    {
        "doc": "cai2026", "anchor": "occurring significantly more frequently than on boughs",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "bough/twig/liana", "control": True,
        "effect": "branch(2–10 cm) 上臂行/跳跃显著多于 bough(≥10 cm)/twig/liana",
        "metric": "基质利用",
        "label": "已证实", "note": "移动靠中等枝条，不是靠大枝；大枝主要供取食夜宿",
    },
    {
        "doc": "cai2026", "anchor": "if retaining sufficient structural complexity",
        "measure": "", "outcome": "林分结构", "role": "problem",
        "comparator": "结构单一林分", "control": False,
        "effect": "",
        "metric": "结构复杂性",
        "label": "合理推测",
        "note": "认为次生林只要结构足够复杂就能支撑，与“低海拔次生林不满足需求”方向不同",
    },
]


def _key(s: str, lang: str) -> str:
    """英文 PDF 断词会留 'ex- panding'，匹配前去掉连字符和空白。"""
    if lang == "en":
        s = re.sub(r"-\s*", "", s).lower()
    return re.sub(r"\s+", "", s)


def locate(pages: list[dict], anchor: str, lang: str) -> tuple[int, str]:
    a = _key(anchor, lang)
    for p in pages:
        if lang == "en":
            flat = p["text"].replace("\n", " ")
            sents = re.split(r"(?<=[.!?])\s+", flat)
        else:
            flat = p["text"].replace("\n", "")
            sents = re.split(r"(?<=[。；])", flat)
        for sent in sents:
            if a in _key(sent, lang):
                return p["page"], sent.strip()
    return 0, ""


def main() -> None:
    store = get_store()
    inserted = []

    for key, d in DOCS.items():
        pages = json.loads((DOC_DIR / d["json"]).read_text(encoding="utf-8"))
        store.delete_evidence_by_doc(d["uid"])
        store.upsert_document({
            "uid": d["uid"], "title": d["title"], "year": d["year"], "doi": d["doi"],
            "source_type": "journal", "identity_status": "pending",
            "availability": "fulltext", "file": d["json"],
        })

        for spec in [c for c in CARDS if c["doc"] == key]:
            page, quote = locate(pages, spec["anchor"], d["lang"])
            if not quote:
                print(f"[未命中] {spec['anchor']}")
                continue
            card = EvidenceCard(
                doc_id=d["uid"], quote=quote, page=page, locator=f"第 {page} 页",
                subject="海南长臂猿", measure=spec["measure"],
                comparator=spec["comparator"], outcome=spec["outcome"],
                evidence_role=spec["role"],
                effect_value=spec["effect"], effect_metric=spec["metric"],
                effect_delta=None,
                site=d["site"], years=d["years"], sample_size=d["sample"],
                has_control=spec["control"], study_type=d["study_type"],
                source_type="journal", title=d["title"], year=d["year"],
                plot_id="", data_window=str(d["year"]),
                confidence_label=spec["label"],
                identity_status="pending",
                identity_reason=f"期刊 PDF；DOI {d['doi']} 已核，待签字",
                availability="fulltext",
                status="approved", reviewer="我（PDF 人工核）",
                review_note=spec["note"],
            )
            g3 = gate.gate3_applicability(card, store.get_patch("patch:BWL-01"))
            if not g3["usable"]:
                print(f"[不收] {spec['note']}｜{g3['reasons'][0]}")
                continue
            eid = store.upsert_evidence(card)
            store.link_evidence_patch(eid, "patch:BWL-01")
            inserted.append((card, spec))
            print(f"[入图] {card.grade}｜{card.evidence_role}｜{spec['note']}｜p{page}")

    edges = [
        ("measure:replant", "problem:food_scarcity", "食源植物相对多度"),
        ("measure:thinning", "problem:forest_degradation", "林分结构"),
        ("measure:corridor", "problem:fragmentation", "适宜栖息地面积"),
    ]
    for muid, puid, indicator in edges:
        pool = [(c, s) for c, s in inserted if c.outcome == indicator]
        if not pool:
            print(f"[无边] {indicator}：没有可用证据")
            continue
        eff = [x for x in pool if x[0].evidence_role == "effect"]
        order = {g: i for i, g in enumerate(config.GRADE_ORDER)}
        card, spec = sorted(eff or pool, key=lambda x: order.get(x[0].grade, 0), reverse=True)[0]
        store.upsert_decision(muid, puid, {
            "indicator": indicator,
            "condition": f"{card.site}；{f'{card.years:g} 年' if card.years else '年限未报告'}；{card.study_type}",
            "effect": card.effect_value or "未报告（仅现状证据）",
            # 现状/建议类证据没有“实施后多久见效”，不拿调查年份冒充
            "time_to_effect": (f"{card.years:g} 年" if (card.years and card.evidence_role == "effect")
                               else "未报告"),
            "cost": next(m["cost"] for m in config.MEASURES if m["uid"] == muid),
            "risk": next(m["risk"] for m in config.MEASURES if m["uid"] == muid),
            "confidence": card.grade,
            "evidence_ids": [c.uid() for c, _ in pool[:4]],
            "migration_level": card.migration_level,
            "status": "正式建议" if card.grade in ("高", "中") and card.evidence_role == "effect" else "参考",
        })
        print(f"[建边] {muid} → {puid}｜{card.grade}｜{card.evidence_role}｜{len(pool)} 条证据")

    print("\n图库：", store.stats())
    print("覆盖：", store.coverage())
    store.close()


if __name__ == "__main__":
    main()
