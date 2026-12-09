"""把一句中文口语，解析成斑块指标。不调模型，纯规则。

做法：按顺序把已经认出来的片段从原句里"抠掉"，再认下一个，
避免"400 米"这种数字被前面的字段误吃。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

VEG_WORDS = [
    ("原生林", ["原生林", "原始林", "老林", "原始森林"]),
    ("次生林", ["次生林", "二代林", "杂木林", "次生"]),
    ("人工林", ["人工林", "纯林", "橡胶林", "槟榔林", "桉树", "松林", "杉木"]),
    ("退化地", ["退化地", "荒地", "草坡", "裸露", "光板地"]),
    ("灌丛", ["灌丛", "灌木林", "灌木"]),
]

USE_WORDS = [
    ("high", ["经常在用", "高频利用", "高频", "经常活动", "长期在用", "正在用", "猿在用", "有猿群", "猿群利用"]),
    ("medium", ["偶尔", "有时", "间断"]),
    ("low", ["很少", "偶尔经过", "基本不去"]),
    ("none", ["没有", "不在", "已经迁出", "未见"]),
]


class _Text:
    """可抠词的文本：认出来的部分抹掉，防止重复匹配。"""

    def __init__(self, s: str):
        self.s = s

    def take(self, pattern: str, group: int = 1) -> Optional[str]:
        m = re.search(pattern, self.s)
        if not m:
            return None
        val = m.group(group)
        self.s = self.s[: m.start()] + " " * (m.end() - m.start()) + self.s[m.end():]
        return val

    def take_num(self, pattern: str, group: int = 1) -> Optional[float]:
        v = self.take(pattern, group)
        if v is None:
            return None
        try:
            return float(v)
        except ValueError:
            return None

    def take_words(self, words: List[str]) -> bool:
        for w in words:
            if w in self.s:
                self.s = self.s.replace(w, " " * len(w), 1)
                return True
        return False

    def has(self, *words: str) -> bool:
        return any(w in self.s for w in words)


def parse_patch(text: str, patch_id: str = "NL-01") -> Dict[str, Any]:
    raw = (text or "").strip()
    tx = _Text(raw)
    patch: Dict[str, Any] = {"patch_id": patch_id, "patch_name": "对话输入斑块", "notes": raw}

    # 1. 斑块间距（先认，避免和海拔抢"米"）
    gap = tx.take_num(r"(?:间距|间隔|缺口)\D{0,6}(\d+(?:\.\d+)?)\s*米")
    patch["patch_gap_m"] = gap

    # 2. 海拔
    elev = tx.take_num(r"海拔\D{0,4}(\d{3,4})")
    if elev is None:
        elev = tx.take_num(r"(\d{3,4})\s*米")
    patch["elevation_m"] = elev

    # 3. 面积
    patch["area_ha"] = tx.take_num(r"(\d+(?:\.\d+)?)\s*(?:公顷|ha)")

    # 4. 连通性
    patch["connectivity"] = tx.take_num(r"连通性\D{0,8}(0?\.\d+|0|1)(?!\d)")

    # 5. 郁闭度（支持百分号）
    m = re.search(r"郁闭度\D{0,8}(\d+(?:\.\d+)?)\s*(%|％)?", tx.s)
    if m:
        v = float(m.group(1))
        patch["canopy_closure"] = round(v / 100, 3) if (m.group(2) or v > 1) else v
        tx.s = tx.s[: m.start()] + " " * (m.end() - m.start()) + tx.s[m.end():]
    else:
        patch["canopy_closure"] = None

    # 6. 食源
    food = None
    m = re.search(r"食源\D{0,10}(\d+(?:\.\d+)?)\s*(%|％)", tx.s)
    if m:
        food = round(float(m.group(1)) / 100, 3)
        tx.s = tx.s[: m.start()] + " " * (m.end() - m.start()) + tx.s[m.end():]
    else:
        for word, val in (("一半", 0.5), ("五成", 0.5), ("三成", 0.3), ("七成", 0.7), ("八成", 0.8)):
            if word in tx.s:
                food = val
                tx.s = tx.s.replace(word, " " * len(word), 1)
                break
        if food is None:
            food = tx.take_num(r"食源\D{0,10}(0?\.\d+)")
    patch["food_tree_density_ratio"] = food

    # 7. 干扰次数
    patch["human_disturbance_per_year"] = tx.take_num(r"(?:干扰|盗猎|盗伐)\D{0,8}(\d+)\s*次") or tx.take_num(
        r"(\d+)\s*次"
    )

    # 8. 猿群利用
    use = None
    for key, words in USE_WORDS:
        if tx.take_words(words):
            use = key
            break
    patch["gibbon_use_intensity"] = use or "unknown"

    # 9. 距家域
    patch["distance_to_home_range_km"] = tx.take_num(r"距\D{0,12}?(\d+(?:\.\d+)?)\s*(?:公里|km)")

    # 10. 植被型
    veg = None
    for name, words in VEG_WORDS:
        if any(w in raw for w in words):
            veg = name
            break
    patch["vegetation_type"] = veg

    # 11. 居民/商品林
    patch["has_residents_or_plantation"] = any(
        w in raw for w in ["村", "居民", "商品林", "橡胶", "槟榔", "小水电", "果园"]
    )

    return patch


def missing_fields(patch: Dict[str, Any]) -> List[str]:
    labels = [
        ("elevation_m", "海拔"),
        ("vegetation_type", "植被型"),
        ("connectivity", "连通性"),
        ("canopy_closure", "郁闭度"),
        ("food_tree_density_ratio", "食源密度"),
        ("human_disturbance_per_year", "干扰次数"),
        ("patch_gap_m", "斑块间距"),
    ]
    return [label for field, label in labels if patch.get(field) is None]
