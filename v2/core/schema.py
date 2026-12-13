"""数据契约：一条知识长什么样、缺什么不算知识。

这是整个 v2 的地基。字段改了必须升 CARD_SCHEMA_VERSION，并写迁移说明。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from . import config

# 必填字段：缺任何一个，这张卡不进图
REQUIRED_FIELDS = [
    "doc_id", "quote", "subject", "measure", "outcome",
    "site", "source_type", "title", "year", "confidence_label",
    "identity_status", "availability",
]

VALID_SOURCE_TYPES = {"journal", "thesis", "report", "policy", "news", "demo"}
VALID_CONFIDENCE_LABELS = {"已证实", "合理推测", "政策口径"}
VALID_IDENTITY = {"verified", "pending"}
VALID_AVAILABILITY = {"fulltext", "abstract", "record"}
VALID_GRADES = {"高", "中", "低", "极低"}


@dataclass
class EvidenceCard:
    # ---- 出处
    doc_id: str = ""
    quote: str = ""
    page: int | None = None
    locator: str = ""                 # 页码/段落/表号，人看得懂的位置
    # ---- PECO
    subject: str = ""                 # P：研究对象，例如 海南长臂猿
    measure: str = ""                 # E：措施，例如 猿食植物补植
    comparator: str = ""              # C：对照，没有就写 无对照
    outcome: str = ""                 # O：结果指标，例如 食源植物相对多度
    # effect=做了措施之后的效果；problem=只证明问题存在；recommendation=专家建议
    evidence_role: str = "effect"
    # ---- 研究质量
    effect_value: str = ""            # 原始效果，例如 1.2%→3.8%
    effect_metric: str = ""           # 指标名
    effect_delta: float | None = None # 可比较的增量，算不出就 None
    site: str = ""                    # 在哪做的
    years: float | None = None
    sample_size: int | None = None
    has_control: bool | None = None
    study_type: str = ""              # 对照试验/观测/综述/政策/演示
    # ---- 溯源元数据
    source_type: str = "journal"
    title: str = ""
    year: int = 0
    plot_id: str = ""
    data_window: str = ""
    confidence_label: str = "已证实"
    # ---- 身份与可得性
    identity_status: str = "pending"
    identity_reason: str = ""
    availability: str = "abstract"
    # ---- 适用性
    migration_level: int = 3
    grade: str = "极低"
    grade_reasons: list[str] = field(default_factory=list)
    counter_search: dict = field(default_factory=dict)
    # ---- 审核
    status: str = "pending"           # pending / approved / rejected / conflict
    reviewer: str = ""
    reviewed_at: str = ""
    review_note: str = ""
    # ---- 版本
    schema_version: str = config.CARD_SCHEMA_VERSION

    def uid(self) -> str:
        raw = f"{self.doc_id}|{self.quote}|{self.subject}|{self.measure}|{self.outcome}"
        return "ev_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["evidence_id"] = self.uid()
        return d


def normalize(text: str) -> str:
    """只做空白和全半角归一，不改字，避免把否定词弄丢。"""
    text = (text or "").replace("\u3000", " ")
    text = re.sub(r"\s+", "", text)
    return text.strip()


def quote_in_text(quote: str, text: str) -> tuple[bool, int]:
    """原话逐字核对。返回 (是否命中, 起始位置)。找不到返回 -1。"""
    q = normalize(quote)
    t = normalize(text)
    if len(q) < config.MIN_QUOTE_CHARS:
        return False, -1
    idx = t.find(q)
    return idx >= 0, idx


def migration_level(card_site: str, card_subject: str, patch: dict) -> int:
    """迁移距离：同斑块 0，同林型 1，同物种不同地点 2，其他物种 3。"""
    site = normalize(card_site)
    patch_name = normalize(patch.get("name", ""))
    patch_uid = normalize(patch.get("uid", ""))
    if site and (site == patch_name or site in patch_uid):
        return config.MIGRATION_SAME_PATCH
    # 同属霸王岭林区（不同固定样地），按同林型处理，理由在卡上写明
    if site and "霸王岭" in site and "BWL" in patch_uid.upper():
        return config.MIGRATION_SAME_FOREST
    if normalize(card_subject) == "海南长臂猿":
        # 同物种、不同地点，但没有林型信息时，按 2 处理
        return config.MIGRATION_SAME_SPECIES
    return config.MIGRATION_OTHER_SPECIES


def _drop_one(grade: str) -> str:
    i = config.GRADE_ORDER.index(grade)
    return config.GRADE_ORDER[max(0, i - 1)]


def compute_grade(card: EvidenceCard) -> tuple[str, list[str]]:
    """把握度 = 起始档 + 逐条降档。每一步都留下理由，报告里要原样展示。"""
    reasons: list[str] = []
    grade = "高"

    if card.availability == "abstract":
        grade = "低"
        reasons.append("只有摘要，未见全文：最高只能到低")
    elif card.availability == "record":
        grade = "极低"
        reasons.append("只有题录，没有正文：只能算极低")

    if card.evidence_role == "recommendation":
        grade = "极低"
        reasons.append("这是文献提出的建议，没有实施后的效果数据：不能当效果证据")
    elif card.evidence_role == "problem":
        grade = "中"
        reasons.append("现状证据：起始“中”。它证明问题存在，不证明措施有效")

    # 现状证据只陈述“现在是什么样”，不涉及因果对照，不拿对照尺子量它
    if card.evidence_role != "problem":
        if card.has_control is False:
            grade = _drop_one(grade)
            reasons.append("无对照，降一档")
        elif card.has_control is None:
            grade = _drop_one(grade)
            reasons.append("对照情况未报告，降一档")

    if card.sample_size is None:
        grade = _drop_one(grade)
        reasons.append("样本量未报告，降一档")
    elif card.sample_size < config.MIN_SAMPLE_FOR_HIGH:
        grade = _drop_one(grade)
        reasons.append(f"样本量 {card.sample_size} 偏小，降一档")

    # 横断面调查/分布模型没有“做了几年”的概念，不按年限降档
    cross_section = any(k in (card.study_type or "") for k in ("调查", "模型", "观测"))
    if not cross_section:
        if card.years is None:
            grade = _drop_one(grade)
            reasons.append("研究年限未报告，降一档")
        elif card.years < config.MIN_YEARS_FOR_HIGH:
            grade = _drop_one(grade)
            reasons.append(f"只做了 {card.years} 年，降一档")

    if card.migration_level >= 1:
        for _ in range(card.migration_level):
            grade = _drop_one(grade)
        reasons.append(f"迁移距离 {card.migration_level} 级，每级降一档")

    if card.effect_delta is None and not card.effect_value:
        grade = _drop_one(grade)
        reasons.append("没有效果量，降一档")

    reasons.append("单一来源" if card.status != "approved" else "已人工确认")
    if grade not in VALID_GRADES:
        grade = "极低"
    return grade, reasons


def validate_card(card: EvidenceCard) -> tuple[bool, list[str]]:
    """入图前的硬校验。缺字段就拒收，不补、不猜。"""
    errs: list[str] = []
    for f in REQUIRED_FIELDS:
        v = getattr(card, f, None)
        if v is None or (isinstance(v, str) and not v.strip()):
            errs.append(f"缺必填字段：{f}")
    if len(normalize(card.quote)) < config.MIN_QUOTE_CHARS:
        errs.append("原话太短，不能当证据")
    if card.source_type not in VALID_SOURCE_TYPES:
        errs.append(f"来源类型不合法：{card.source_type}")
    if card.confidence_label not in VALID_CONFIDENCE_LABELS:
        errs.append(f"置信标签不合法：{card.confidence_label}")
    if card.identity_status not in VALID_IDENTITY:
        errs.append(f"身份状态不合法：{card.identity_status}")
    if card.availability not in VALID_AVAILABILITY:
        errs.append(f"可得性不合法：{card.availability}")
    if card.source_type == "policy" and not card.data_window:
        errs.append("政策条款必须写版本或生效时间")
    return (len(errs) == 0), errs
