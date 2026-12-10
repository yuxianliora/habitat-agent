"""自然语言监测记录入口。

课题组的原始记录往往不是表格，而是"霸王岭那块地郁闭度45，海拔950米"这种话。
这一层负责把这样的话整理成 survey.FIELDS 那套字段。
整理完必须让人看一眼数字再出报告：听错一个数字，后面的阈值判断就全错。
"""
from __future__ import annotations

import datetime
import re

import survey

_NL_SYSTEM = """你是热带雨林野外监测记录的整理员。用户用中文口语描述一个斑块的监测情况。
只输出一个 JSON 对象，键从下面选，值一律用字符串，数字用阿拉伯数字，不要单位、不要解释：
patch_id 斑块编号（用户没说就给 NL-01）；survey_date 调查日期（YYYY-MM-DD，没说给空字符串）；
region_id 区域；patch_area_ha 斑块面积（公顷）；canopy_cover_pct 郁闭度（百分数0-100，
"四成五"=45，"0.45"=45）；elevation_m 海拔（米）；slope_deg 坡度（度）；
patch_isolation_km 隔离度（公里）；fig_density_per_ha 榕属密度（株/公顷）；
food_species_richness 食源植物种数；group_count 长臂猿群体数；individual_count 个体数；
road_distance_m 距道路距离（米）；human_disturbance_index 人为干扰指数（0-1小数，
"干扰很大/严重"=0.8，"有干扰"=0.5，"干扰很小/几乎没有"=0.1）；
annual_rain_mm 年降水量（毫米）。
用户没提到的键不要出现。不要编造任何数字。"""

# 没有模型时的兜底：用正则把最常见的说法抠出来
_RULES: list[tuple[str, str]] = [
    ("patch_area_ha", r"面积[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*(?:公顷|ha)"),
    ("canopy_cover_pct", r"郁闭度[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*%?"),
    ("elevation_m", r"海拔[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*(?:米|m)"),
    ("slope_deg", r"坡度[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*度"),
    ("patch_isolation_km", r"隔离度[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*(?:公里|千米|km)"),
    ("fig_density_per_ha", r"(?:榕属|榕树)[^0-9]{0,10}([0-9]+(?:\.[0-9]+)?)\s*株"),
    ("group_count", r"(?:群体|猿群|长臂猿)[^0-9]{0,8}([0-9]+)\s*群"),
    ("group_count", r"([0-9]+)\s*群"),
    ("individual_count", r"([0-9]+)\s*只"),
    ("road_distance_m", r"(?:距道路|离公路|距公路)[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*米"),
    ("human_disturbance_index", r"干扰指数[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)"),
    ("annual_rain_mm", r"(?:年降雨|年降水|降雨|降水)[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*(?:毫米|mm)"),
]


def _rule_parse(text: str) -> dict:
    row: dict = {"patch_id": "NL-01"}
    for name, pattern in _RULES:
        m = re.search(pattern, text)
        if m:
            row[name] = m.group(1)
    if "canopy_cover_pct" in row and float(row["canopy_cover_pct"]) <= 1:
        row["canopy_cover_pct"] = str(float(row["canopy_cover_pct"]) * 100)
    if "干扰" in text and "human_disturbance_index" not in row:
        if any(w in text for w in ("严重", "很大", "强烈", "放牧", "采伐", "偷猎")):
            row["human_disturbance_index"] = "0.8"
        elif any(w in text for w in ("很小", "轻微", "几乎没有", "无干扰")):
            row["human_disturbance_index"] = "0.1"
    return row


def parse_free_text(text: str) -> tuple[dict, list[str], str]:
    """把一段自然语言描述整理成监测字段。

    返回 (字段字典, 提示列表, 解析方式)。这里只负责"听清楚写了什么"，
    合不合格由 survey.validate_row 判断，出报告前还必须让人确认一遍数字。
    """
    import llm as llm_mod
    notes: list[str] = []
    try:
        data = llm_mod.json_chat(_NL_SYSTEM, text, max_tokens=600)
    except Exception as e:
        data = {}
        notes.append(f"模型解析失败（{type(e).__name__}），已改用规则识别，请仔细核对数字")
    if data:
        row = {k: ("" if v is None else str(v)) for k, v in data.items()
               if k in survey.field_names()}
        method = "大模型（DeepSeek，1 次调用）"
    else:
        row = _rule_parse(text)
        method = "规则识别（不花钱，只能认出常见说法）"
    row.setdefault("patch_id", "NL-01")
    if not row.get("survey_date"):
        row["survey_date"] = datetime.date.today().isoformat()
        notes.append(f"你没说调查日期，先按今天 {row['survey_date']} 填，可以改")
    missing = [f["label"] for f in survey.FIELDS if f["required"] and not row.get(f["name"])]
    if missing:
        notes.append("还缺这些必填项，请在下面的表里补上：" + "、".join(missing))
    return row, notes, method


def confirm_row(row: dict) -> tuple[dict | None, list[str]]:
    """人确认过数字之后再走与 CSV 完全相同的校验，合格才给 survey_id。"""
    cleaned, errors = survey.validate_row(row, 1)
    if cleaned:
        cleaned["survey_id"] = f"{cleaned['patch_id']}@{cleaned['survey_date']}"
    return cleaned, errors
