"""问答式入口：不懂 JSON 也能用。回答八个中文问题，直接出报告。"""

from __future__ import annotations

from typing import Any, Dict

VEG_ALIASES = {
    "原生林": "原生林", "原始林": "原生林", "老林": "原生林",
    "次生林": "次生林", "二代林": "次生林", "杂木林": "次生林",
    "人工林": "人工林", "纯林": "人工林", "橡胶": "人工林", "槟榔": "人工林", "松": "人工林", "桉": "人工林",
    "退化地": "退化地", "荒地": "退化地", "草坡": "退化地", "裸露地": "退化地",
    "灌丛": "灌丛", "灌木": "灌丛",
}

USE_ALIASES = {
    "在用": "high", "经常": "high", "高频": "high", "有猿": "high", "high": "high",
    "偶尔": "medium", "有时": "medium", "medium": "medium",
    "很少": "low", "偶尔经过": "low", "low": "low",
    "没有": "none", "无": "none", "none": "none",
    "不清楚": "unknown", "不知道": "unknown", "unknown": "unknown",
}

YES = {"有", "是", "y", "yes", "true", "1"}


def _ask_num(prompt: str, default: float | None = None) -> float | None:
    tip = f"{prompt}" + (f"（直接回车＝{default}）" if default is not None else "（不清楚就回车，会记为缺失）")
    raw = input(tip + "：").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print("   → 不是数字，按缺失处理")
        return None


def _ask_text(prompt: str, aliases: dict, default: str | None = None) -> str | None:
    tip = prompt + (f"（直接回车＝{default}）" if default else "（不清楚就回车）")
    raw = input(tip + "：").strip()
    if not raw:
        return default
    for k, v in aliases.items():
        if k in raw:
            return v
    return default


def interactive_patch() -> Dict[str, Any]:
    print("\n海南长臂猿生境修复 · 斑块问诊")
    print("一共 13 项，回车可跳过。不清楚的别猜，留空会在报告里记为'数据缺口'。\n")

    pid = input("1) 斑块编号（例：BW-04）：").strip() or "BW-NEW"
    name = input("2) 斑块名称（例：霸王岭南侧次生林）：").strip() or "未命名斑块"
    elev = _ask_num("3) 海拔（米）", 650)
    veg = _ask_text("4) 植被型（原生林/次生林/人工林/退化地/灌丛）", VEG_ALIASES, "次生林")
    area = _ask_num("5) 面积（公顷）", 20)
    conn = _ask_num("6) 连通性指数（0-1，1 为完全连通）", 0.4)
    canopy = _ask_num("7) 冠层郁闭度（0-1）", 0.35)
    food = _ask_num("8) 食源树种密度（相对未干扰林分的比例，0-1）", 0.5)
    dist = _ask_num("9) 每年人为干扰次数（盗猎/盗伐/采集/穿越合计）", 8)
    use = _ask_text("10) 猿群利用强度（在用/偶尔/很少/没有/不清楚）", USE_ALIASES, "unknown")
    home = _ask_num("11) 距现有家域（公里）", 0.5)
    gap = _ask_num("12) 与最近斑块间距（米）", 400)
    residents_raw = input("13) 斑块内有居民点/商品林/小水电吗（有/无，回车＝无）：").strip()
    residents = residents_raw.lower() in YES

    return {
        "patch_id": pid,
        "patch_name": name,
        "elevation_m": elev,
        "vegetation_type": veg,
        "area_ha": area,
        "connectivity": conn,
        "canopy_closure": canopy,
        "food_tree_density_ratio": food,
        "human_disturbance_per_year": dist,
        "gibbon_use_intensity": use,
        "distance_to_home_range_km": home,
        "patch_gap_m": gap,
        "has_residents_or_plantation": residents,
        "notes": "问答式录入",
    }
