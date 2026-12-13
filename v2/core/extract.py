"""从一段文本抽证据卡。

两种模式：
- 规则抽取：不花钱，先跑通链路，产出“候选卡”，必须人工过目；
- 模型抽取：配了 key 才走，产出同样要过三关。

铁律：抽不出来就留空，不猜、不补。空字段会在三关那一步把卡拦下来。
"""
from __future__ import annotations

import re

from . import config, llm_client
from .schema import EvidenceCard

_SPLIT = re.compile(r"(?<=[。！？!?；;])\s*|\n+")
_NUM = r"(\d+(?:\.\d+)?)"


def split_sentences(text: str, min_len: int = 8) -> list[str]:
    parts = [p.strip() for p in _SPLIT.split(text or "") if p and p.strip()]
    return [p for p in parts if len(p) >= min_len]


def detect_measure(sentence: str) -> str:
    for m in config.MEASURES:
        if m["name"] in sentence:
            return m["name"]
        # 常见别名
        alias = {"猿食植物补植": ["补植", "种植食源"], "绳索廊道": ["廊道"],
                 "择伐与带状改造": ["择伐", "带状改造"], "封育巡护": ["封育", "封山"],
                 "生态搬迁": ["搬迁"]}.get(m["name"], [])
        if any(a in sentence for a in alias):
            return m["name"]
    return ""


def detect_outcome(sentence: str) -> str:
    names = [p["target_indicator"] for p in config.PROBLEM_RULES]
    names += ["食源植物相对多度", "郁闭度", "廊道使用频次", "家域面积", "种群数", "繁殖间隔"]
    for n in names:
        if n in sentence:
            return n
    # 指标别名
    if "相对多度" in sentence or "食源植物密度" in sentence:
        return "食源植物相对多度"
    if "冠层覆盖" in sentence or "郁闭" in sentence:
        return "郁闭度"
    if "使用频次" in sentence or "通过次数" in sentence:
        return "廊道使用频次"
    if "家域" in sentence:
        return "家域面积"
    return ""


def detect_site(sentence: str) -> str:
    for p in config.PATCHES:
        if p["name"] in sentence:
            return p["name"]
    for loc in ("霸王岭", "东崩岭", "斧头岭", "雅加大岭", "白沙", "昌江"):
        if loc in sentence:
            return loc
    return ""


def extract_effect(sentence: str) -> tuple[str, float | None]:
    """返回 (原始效果文本, 可比较增量)。算不出增量就 None。"""
    m = re.search(rf"{_NUM}\s*%?\s*(?:提高到|升至|达到|增加到|增至)\s*{_NUM}", sentence)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return m.group(0), round(b - a, 4)
    m = re.search(rf"(?:提高|增加|上升|提升)\s*(?:了)?\s*{_NUM}\s*(%|个百分点)", sentence)
    if m:
        return m.group(0), float(m.group(1))
    m = re.search(rf"(?:降低|减少|下降)\s*(?:了)?\s*{_NUM}\s*(%|个百分点)", sentence)
    if m:
        return m.group(0), -float(m.group(1))
    return "", None


def _guess_years(sentence: str) -> float | None:
    m = re.search(rf"{_NUM}\s*(?:年|个月)", sentence)
    if not m:
        return None
    v = float(m.group(1))
    return round(v / 12, 2) if "个月" in m.group(0) else v


def _guess_sample(sentence: str) -> int | None:
    m = re.search(rf"{_NUM}\s*(?:株|棵|个样地|块样地|个样方|群|只|次)", sentence)
    return int(float(m.group(1))) if m else None


def rule_cards(text: str, doc: dict, patch: dict) -> list[EvidenceCard]:
    """规则候选：只有同时认出“措施 + 指标”的句子才成卡。"""
    cards: list[EvidenceCard] = []
    for i, sent in enumerate(split_sentences(text)):
        measure = detect_measure(sent)
        outcome = detect_outcome(sent)
        if not measure or not outcome:
            continue
        effect_text, delta = extract_effect(sent)
        card = EvidenceCard(
            doc_id=doc["uid"], quote=sent, locator=f"第{i + 1}句",
            subject="海南长臂猿", measure=measure, comparator="补植前" if "补植" in sent else "未报告",
            outcome=outcome, effect_value=effect_text, effect_metric=outcome,
            effect_delta=delta, site=detect_site(sent) or patch.get("name", ""),
            years=_guess_years(sent), sample_size=_guess_sample(sent),
            has_control=None, study_type="规则候选",
            source_type=doc.get("source_type", "journal"), title=doc.get("title", ""),
            year=int(doc.get("year") or 0), plot_id=patch.get("uid", ""),
            data_window=str(doc.get("year") or ""),
            confidence_label="合理推测",
            identity_status=doc.get("identity_status", "pending"),
            availability=doc.get("availability", "abstract"),
        )
        cards.append(card)
    return cards


_EXTRACT_SYSTEM = """你是生态修复领域的资料员。从给定段落里抽“证据卡”，只抽原文明确写出的内容。

必须遵守：
1. 每条卡必须有一段原文逐字引用，不许改写、不许拼接。
2. 抽不出“措施、结果指标、地点、年限、样本量”中的任何一项，就留空字符串，不许猜。
3. 效果量只抄原文数字，原文没写就留空。
4. 只输出 JSON 数组，每项字段：
doc_id, quote, subject, measure, comparator, outcome, effect_value,
site, years, sample_size, has_control, study_type
5. 与研究问题无关的句子不要输出。
"""


def llm_cards(text: str, doc: dict, patch: dict) -> list[EvidenceCard]:
    data = llm_client.chat_json(_EXTRACT_SYSTEM, f"文献片段：\n{text}\n\n请输出 JSON 数组。", 1600)
    if not data:
        return []
    items = data if isinstance(data, list) else data.get("items") or []
    cards = []
    for it in items:
        if not isinstance(it, dict) or not it.get("quote"):
            continue
        effect_value = str(it.get("effect_value") or "")
        delta = extract_effect(effect_value)[1] if effect_value else None
        cards.append(EvidenceCard(
            doc_id=doc["uid"], quote=str(it["quote"]).strip(), locator=str(it.get("locator") or ""),
            subject=str(it.get("subject") or ""), measure=str(it.get("measure") or ""),
            comparator=str(it.get("comparator") or ""), outcome=str(it.get("outcome") or ""),
            effect_value=effect_value, effect_metric=str(it.get("outcome") or ""),
            effect_delta=delta, site=str(it.get("site") or ""),
            years=float(it["years"]) if it.get("years") not in (None, "") else None,
            sample_size=int(it["sample_size"]) if it.get("sample_size") not in (None, "") else None,
            has_control=it.get("has_control") if isinstance(it.get("has_control"), bool) else None,
            study_type=str(it.get("study_type") or "模型抽取"),
            source_type=doc.get("source_type", "journal"), title=doc.get("title", ""),
            year=int(doc.get("year") or 0), plot_id=patch.get("uid", ""),
            data_window=str(doc.get("year") or ""), confidence_label="合理推测",
            identity_status=doc.get("identity_status", "pending"),
            availability=doc.get("availability", "abstract"),
        ))
    return cards


def extract_cards(text: str, doc: dict, patch: dict, use_llm: bool = False) -> list[EvidenceCard]:
    if use_llm and llm_client.available():
        cards = llm_cards(text, doc, patch)
        if cards:
            return cards
    return rule_cards(text, doc, patch)
