"""监测数据入口。

这里是"监测数据驱动图谱推理"的第一步：数据必须先过字段校验才能进库。
自由文本问答不可靠，也不可复现，所以决策链路一律从结构化字段出发。
"""
from __future__ import annotations

import csv
import pathlib
import re

# 字段定义：名称、中文标签、是否必填、取值范围
FIELDS: list[dict] = [
    {"name": "patch_id", "label": "斑块编号", "required": True, "kind": "str"},
    {"name": "survey_date", "label": "调查日期", "required": True, "kind": "str"},
    {"name": "region_id", "label": "区域", "required": False, "kind": "str"},
    {"name": "patch_area_ha", "label": "斑块面积(公顷)", "required": True, "kind": "num", "min": 0},
    {"name": "canopy_cover_pct", "label": "郁闭度(%)", "required": True, "kind": "num", "min": 0, "max": 100},
    {"name": "elevation_m", "label": "海拔(m)", "required": True, "kind": "num", "min": 0, "max": 2000},
    {"name": "slope_deg", "label": "坡度(度)", "required": False, "kind": "num", "min": 0, "max": 90},
    {"name": "patch_isolation_km", "label": "斑块隔离度(km)", "required": True, "kind": "num", "min": 0},
    {"name": "fig_density_per_ha", "label": "榕属密度(株/公顷)", "required": True, "kind": "num", "min": 0},
    {"name": "food_species_richness", "label": "食源植物种数", "required": False, "kind": "num", "min": 0},
    {"name": "group_count", "label": "种群群体数", "required": True, "kind": "num", "min": 0},
    {"name": "individual_count", "label": "个体数", "required": False, "kind": "num", "min": 0},
    {"name": "road_distance_m", "label": "距道路距离(m)", "required": True, "kind": "num", "min": 0},
    {"name": "human_disturbance_index", "label": "人为干扰指数", "required": True, "kind": "num", "min": 0, "max": 1},
    {"name": "annual_rain_mm", "label": "年降水量(mm)", "required": True, "kind": "num", "min": 0},
]


def field_names() -> list[str]:
    return [f["name"] for f in FIELDS]


def validate_row(row: dict, row_no: int) -> tuple[dict | None, list[str]]:
    """单行校验。任何一条不过，整行退回，不允许"部分入库"。"""
    errors: list[str] = []
    cleaned: dict = {}
    for f in FIELDS:
        name, kind = f["name"], f["kind"]
        raw = (row.get(name) or "").strip()
        if not raw:
            if f["required"]:
                errors.append(f"第{row_no}行 缺少必填字段 {name}（{f['label']}）")
            continue
        if kind == "num":
            try:
                val = float(raw)
            except ValueError:
                errors.append(f"第{row_no}行 字段 {name}（{f['label']}）不是数字：{raw}")
                continue
            if "min" in f and val < f["min"]:
                errors.append(f"第{row_no}行 字段 {name}（{f['label']}）小于下限 {f['min']}：{val}")
            if "max" in f and val > f["max"]:
                errors.append(f"第{row_no}行 字段 {name}（{f['label']}）超过上限 {f['max']}：{val}")
            cleaned[name] = val
        else:
            cleaned[name] = raw
    return (None if errors else cleaned), errors


def load_survey_csv(path: str | pathlib.Path) -> tuple[list[dict], list[str]]:
    """读 CSV，返回 (通过的调查记录, 错误清单)。"""
    surveys: list[dict] = []
    errors: list[str] = []
    p = pathlib.Path(path)
    with open(p, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            return [], ["文件没有表头，无法识别字段"]
        missing_cols = [f["name"] for f in FIELDS
                        if f["required"] and f["name"] not in (reader.fieldnames or [])]
        if missing_cols:
            return [], [f"表头缺少必填列：{', '.join(missing_cols)}"]
        for i, row in enumerate(reader, start=2):
            cleaned, errs = validate_row(row, i)
            if errs:
                errors.extend(errs)
                continue
            cleaned["survey_id"] = f"{cleaned['patch_id']}@{cleaned['survey_date']}"
            surveys.append(cleaned)
    return surveys, errors
