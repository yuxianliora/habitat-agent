"""把一句中文问题解析成斑块指标。纯正则，不调模型，零费用。

支持的说法举例：
    海拔650米 / 650米海拔
    次生林、原生林、人工林、退化地、灌丛
    连通性0.4 / 连通度40%
    郁闭度0.35 / 冠层盖度35%
    食源密度是基线的一半 / 食源树种密度50%
    每年干扰8次 / 盗猎盗伐25次
    猿经常活动 / 偶尔出没 / 没见过猿
    距家域0.5公里 / 与最近斑块间距400米
    有村屯 / 有商品林 / 有小水电
    面积20公顷
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

VEG_WORDS: List[Tuple[str, str]] = [
    ("原生林", "原生林"), ("原始林", "原生林"), ("老龄林", "原生林"),
    ("次生林", "次生林"), ("杂木林", "次生林"), ("二代林", "次生林"),
    ("人工林", "人工林"), ("纯林", "人工林"), ("橡胶林", "人工林"), ("槟榔林", "人工林"),
    ("退化地", "退化地"), ("荒山", "退化地"), ("荒地", "退化地"), ("裸地", "退化地"),
    ("灌丛", "灌丛"), ("灌木林", "灌丛"),
]

_NUM = r"(\d{1,5}(?:\.\d+)?)"

def _num(s: str) -> float | None:
    try:
        return float(s)
    except Exception:
        return None


def _ratio(v: float | None) -> float | None:
    """把 40% / 40 这种写法压回 0-1。"""
    if v is None:
        return None
    if v > 1.0:
        return round(v / 100.0, 3)
    return v


def parse_question(text: str) -> Tuple[Dict[str, Any], List[str]]:
    """返回（指标字典，缺失的核心字段清单）。"""
    t = text or ""
    patch: Dict[str, Any] = {}
    notes: List[str] = []

    # 海拔
    m = re.search(r"海拔\s*(?:约|为|是)?\s*" + _NUM + r"\s*米", t) or \
        re.search(_NUM + r"\s*米\s*(?:的)?海拔", t) or \
        re.search(r"高程\s*(?:约|为|是)?\s*" + _NUM + r"\s*米", t)
    if m:
        patch["elevation_m"] = float(m.group(1))
    else:
        # 兜底：句子里出现"720米""1350米"这类，且前面不是"间距/距/离/宽/长"
        for m2 in re.finditer(_NUM + r"\s*米", t):
            head = t[max(0, m2.start() - 10):m2.start()]
            if re.search(r"(?:间距|间隔|缺口|相隔|距|离|宽|长|高差)", head):
                continue
            v = _num(m2.group(1))
            if v is not None and 300 <= v <= 3000:
                patch["elevation_m"] = float(v)
                break

    # 植被型
    for word, value in VEG_WORDS:
        if word in t:
            patch["vegetation_type"] = value
            break

    # 连通性
    m = re.search(r"连通(?:性|度)?(?:指数)?\s*(?:约|为|是|=)?\s*" + _NUM, t)
    if m:
        patch["connectivity"] = _ratio(_num(m.group(1)))

    # 郁闭度 / 冠层盖度
    m = re.search(r"(?:郁闭度|冠层(?:盖度|郁闭度)|盖度)\s*(?:约|为|是|=)?\s*" + _NUM, t)
    if m:
        patch["canopy_closure"] = _ratio(_num(m.group(1)))

    # 食源
    if re.search(r"食源", t):
        if "一半" in t:
            patch["food_tree_density_ratio"] = 0.5
        elif "三分之一" in t:
            patch["food_tree_density_ratio"] = 0.33
        else:
            m = re.search(r"食源[^0-9]{0,8}" + _NUM + r"\s*(?:%|％)", t)
            if m:
                patch["food_tree_density_ratio"] = _num(m.group(1)) / 100.0
            else:
                m = re.search(r"食源[^0-9]{0,8}" + _NUM, t)
                if m:
                    patch["food_tree_density_ratio"] = _ratio(_num(m.group(1)))

    # 干扰频次
    m = re.search(r"(?:干扰|盗猎|盗伐|偷猎|巡护记录)[^0-9]{0,10}(\d{1,3})\s*次", t)
    if m:
        patch["human_disturbance_per_year"] = float(m.group(1))

    # 间距
    m = re.search(r"(?:间距|间隔|缺口|相隔)[^0-9]{0,8}(\d{1,4})\s*米", t)
    if m:
        patch["patch_gap_m"] = float(m.group(1))

    # 距家域
    m = re.search(r"(?:距|离)[^0-9]{0,10}" + _NUM + r"\s*(?:公里|km|千米)", t)
    if m:
        patch["distance_to_home_range_km"] = float(m.group(1))

    # 面积
    m = re.search(_NUM + r"\s*(?:公顷|ha)", t)
    if m:
        patch["area_ha"] = float(m.group(1))

    # 猿群利用
    use = None
    if re.search(r"(?:没有|无|未见|不存在)[^。，]{0,6}(?:猿|长臂猿)", t):
        use = "none"
    elif re.search(r"(?:猿|长臂猿)[^。，]{0,8}(?:经常|频繁|常驻|一直在|天天|高频)", t) or \
            re.search(r"(?:经常|频繁|常驻)[^。，]{0,6}(?:猿|长臂猿)", t):
        use = "high"
    elif re.search(r"(?:猿|长臂猿)[^。，]{0,8}偶尔", t) or re.search(r"偶尔[^。，]{0,6}(?:猿|长臂猿)", t):
        use = "medium"
    elif re.search(r"(?:猿|长臂猿)[^。，]{0,8}(?:很少|极少)", t):
        use = "low"
    if use:
        patch["gibbon_use_intensity"] = use

    # 居民/商品林
    if re.search(r"(?:村屯|村庄|居民|住户|商品林|橡胶|槟榔|小水电|经济林)", t):
        patch["has_residents_or_plantation"] = True
    elif re.search(r"(?:无居民|没有村|无人居住|核心区无)", t):
        patch["has_residents_or_plantation"] = False

    missing = missing_fields(patch)

    return patch, missing


def missing_fields(patch: Dict[str, Any]) -> List[str]:
    """还缺哪些必要信息（用来在对话里追问）。"""
    missing = []
    if patch.get("elevation_m") is None:
        missing.append("海拔（多少米）")
    if not patch.get("vegetation_type"):
        missing.append("植被型（原生林/次生林/人工林/退化地/灌丛）")
    if not any(patch.get(k) is not None for k in
               ("connectivity", "canopy_closure", "food_tree_density_ratio", "human_disturbance_per_year")):
        missing.append("至少一项现状指标（连通性/郁闭度/食源密度/干扰次数）")
    return missing


def merge_patch(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """多轮追问：新答案覆盖旧值，旧值保留。"""
    merged = dict(old or {})
    for k, v in (new or {}).items():
        if v is not None:
            merged[k] = v
    return merged
