"""监测数据 -> 问题 -> 决策边 -> 有条件的建议。

三条硬规则：
1. 指标不达标才产生问题；指标达标不产生“建议做点什么”。
2. 没有证据的措施不进报告；证据太弱的写“参考”；完全没有的写“无证据”。
3. 外推证据（迁移距离 2/3）不许写成正式建议。
"""
from __future__ import annotations

import csv
import json

from . import config, search_links


def load_survey(path: str | None = None) -> list[dict]:
    p = path or str(config.DATA_DIR / "survey.csv")
    rows = []
    with open(p, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out = {}
            for k, v in r.items():
                if k in ("patch_id", "region_id", "survey_date"):
                    out[k] = v
                    continue
                try:
                    out[k] = float(v) if "." in str(v) else int(v)
                except (TypeError, ValueError):
                    out[k] = v
            rows.append(out)
    return rows


def _hit(value, op: str, threshold) -> bool:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return v < float(threshold) if op == "<" else v > float(threshold)


def diagnose(row: dict) -> list[dict]:
    """只返回不达标的问题。"""
    problems = []
    for rule in config.PROBLEM_RULES:
        value = row.get(rule["indicator"])
        if value in (None, ""):
            continue
        if _hit(value, rule["op"], rule["threshold"]):
            problems.append({
                **rule,
                "value": value,
                "gap": f"{rule['indicator']} = {value}{rule['unit']}，红线 {rule['op']} {rule['threshold']}{rule['unit']}",
            })
    return problems


def _loads(raw, default):
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw or "")
    except Exception:
        return default


def _condition_text(edge: dict, patch: dict) -> str:
    cond = (edge.get("condition") or "").strip()
    if cond:
        return cond
    return f"海拔带 {patch.get('elev_band', '未填')}、{patch.get('forest_type', '未填')}"


def _status_for(grade: str, level: int) -> str:
    if level >= 2:
        return "参考"
    if grade in ("高", "中"):
        return "正式建议"
    if grade == "低":
        return "参考"
    return "参考"


def build_items(store, patch: dict, problems: list[dict],
                exclude_demo: bool = False) -> list[dict]:
    """每个问题一条结论，带证据链、把握度、反证、缺口。

    exclude_demo=True 时，演示证据不参与结论，避免把“演示”当“真实”。
    """
    items = []
    # 问题侧证据：只说“这个指标确实有问题”，没有措施。用来支撑诊断，不冒充措施效果。
    pool = store.approved_evidence(800) if hasattr(store, "approved_evidence") else []
    for prob in problems:
        prob_ev = [c for c in pool
                   if c.get("outcome") == prob["target_indicator"] and not c.get("measure")][:5]
        rows = store.list_decisions(prob["uid"])
        all_ids: list[str] = []
        for r in rows:
            all_ids += _loads(r["edge"].get("evidence_ids"), [])
        cards = store.get_evidence(sorted(set(all_ids)))
        if exclude_demo:
            cards = [c for c in cards if c.get("source_type") != "demo"]
        by_id = {c["evidence_id"]: c for c in cards}

        candidates = []
        for r in rows:
            edge = r["edge"]
            ids = [i for i in _loads(edge.get("evidence_ids"), []) if i in by_id]
            # 只有人工采纳（approved）的卡能进结论；模型抽的 pending 卡不许污染报告
            usable_cards = [by_id[i] for i in ids
                            if by_id[i].get("status") == "approved"]
            if not usable_cards:
                continue
            # 该边下最好的一张卡的把握度，作为这条边的把握度
            order = {g: i for i, g in enumerate(config.GRADE_ORDER)}
            usable_cards.sort(key=lambda c: order.get(c.get("grade", "极低"), 0), reverse=True)
            best = usable_cards[0]
            grade = best.get("grade", "极低")
            edge_level = edge.get("migration_level")
            if edge_level is None:
                edge_level = best.get("migration_level")
            level = int(edge_level) if edge_level is not None else 3
            candidates.append({
                "measure": r["measure"],
                "measure_uid": r["measure_uid"],
                "indicator": edge.get("indicator") or prob["target_indicator"],
                "condition": _condition_text(edge, patch),
                "effect": edge.get("effect") or "未报告",
                "time_to_effect": edge.get("time_to_effect") or "未报告",
                "cost": edge.get("cost") or r.get("measure_cost") or "未知",
                "risk": edge.get("risk") or r.get("measure_risk") or "未报告",
                "grade": grade,
                "migration_level": level,
                "status": _status_for(grade, level),
                "evidence": usable_cards,
                "rejected_count": len(ids) - len(usable_cards),
            })

        if not candidates:
            items.append({
                "problem": prob["name"],
                "problem_uid": prob["uid"],
                "indicator": prob["target_indicator"],
                "measure": prob["measure"],
                "condition": f"海拔带 {patch.get('elev_band', '未填')}、{patch.get('forest_type', '未填')}",
                "effect": "未报告",
                "time_to_effect": "未报告",
                "cost": "未知",
                "risk": "未报告",
                "grade": "无证据",
                "migration_level": None,
                "status": "无证据",
                "evidence": [],
                "problem_evidence": prob_ev,
                "rejected_count": 0,
                "gap": prob["gap"],
                "search_hint": f"{prob['measure']} {prob['name']} 海南长臂猿",
            })
            continue

        # 同一问题下有多个措施时，正式建议优先，再按把握度排序
        rank = {"正式建议": 0, "参考": 1, "无证据": 2}
        candidates.sort(key=lambda x: (rank[x["status"]], -config.GRADE_ORDER.index(x["grade"])))
        top = candidates[0]
        top.update({
            "problem": prob["name"],
            "problem_uid": prob["uid"],
            "gap": prob["gap"],
            "problem_evidence": prob_ev,
            "alternatives": candidates[1:],
        })
        items.append(top)
    return items


def gaps_of(items: list[dict]) -> list[dict]:
    """缺口清单：无证据、只有单一来源、被驳回、外推。"""
    out = []
    for it in items:
        if it["status"] == "无证据":
            out.append({"problem": it["problem"], "kind": "完全无证据",
                        "detail": f"建议先搜：{it.get('search_hint', '')}"})
            continue
        ev = it["evidence"]
        if len(ev) == 1:
            out.append({"problem": it["problem"], "kind": "单一来源",
                        "detail": f"只有 1 条证据（{ev[0].get('title', '')}）"})
        if it.get("rejected_count"):
            out.append({"problem": it["problem"], "kind": "有被驳回证据",
                        "detail": f"{it['rejected_count']} 条证据被人工驳回，已排除"})
        if (it.get("migration_level") or 0) >= 2:
            out.append({"problem": it["problem"], "kind": "外推证据",
                        "detail": f"迁移距离 {it['migration_level']} 级，不能当本地结论"})
        if it["grade"] in ("低", "极低"):
            out.append({"problem": it["problem"], "kind": "把握度不足",
                        "detail": f"把握度 {it['grade']}，只能当参考"})
    return out


def counter_summary() -> dict:
    """从检索账本算反证检索完整率：有几次检索回填了命中数。"""
    rows = search_links.read_log()
    total = len(rows)
    filled = sum(1 for r in rows if r.get("hits") is not None)
    return {"searches": total, "filled": filled,
            "rate": round(filled / total, 3) if total else 0.0}
