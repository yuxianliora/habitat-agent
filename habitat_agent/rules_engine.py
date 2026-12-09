"""三道判断里的第 1 道（退化判据）与第 3 道（措施适用性 + 认知陷阱）。

全部是写死的规则，不调模型。规则来自 rules/*.yaml。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# 退化类型 -> 可能的主导威胁关键词（用来在图谱证据里排序）
THREAT_KEYWORDS = {
    "栖息地破碎化": ["破碎", "孤岛", "伐木", "砍伐", "道路", "公路", "经济林", "分割"],
    "冠层结构缺失": ["砍伐", "伐木", "人工林", "经济林", "桉", "松", "橡胶", "槟榔"],
    "食源匮乏": ["砍伐", "经济林", "树种", "退化"],
    "人为干扰": ["盗猎", "偷猎", "盗伐", "村庄", "林场", "干扰", "道路", "旅游"],
}


# ================= 基础工具 =================

def _get(patch: Dict[str, Any], field: str):
    return patch.get(field)


def _missing(v) -> bool:
    return v is None or v == "" or v == [] or v == {}


def _compare(op: str, actual, expected) -> Optional[bool]:
    """返回 True/False/None（None=数据缺失，判不了）。"""
    if _missing(actual):
        return None
    try:
        if op == "between":
            lo, hi = expected
            return lo <= float(actual) <= hi
        if op == "in":
            return actual in expected
        if op == "is_true":
            return bool(actual) is True
        if op == "==":
            return actual == expected
        if op == "<":
            return float(actual) < float(expected)
        if op == "<=":
            return float(actual) <= float(expected)
        if op == ">":
            return float(actual) > float(expected)
        if op == ">=":
            return float(actual) >= float(expected)
    except (TypeError, ValueError):
        return None
    return None


def elevation_band(patch: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    """判断这块地在哪个海拔带（决定'该不该投入'）。"""
    elev_rules = rules["degradation"]["elevation"]
    elev = _get(patch, "elevation_m")
    if _missing(elev):
        return {"band": "unknown", "label": "海拔未提供，无法判断是否在适宜带", "elevation_m": None}

    elev = float(elev)
    if elev < elev_rules["low_band_min"]:
        return {
            "band": "below",
            "label": f"{elev:.0f} 米，低于适宜带（低于 {elev_rules['low_band_min']} 米）",
            "elevation_m": elev,
            "note": "种群现有活动集中在 700-1300 米；此带单独修复难被利用",
        }
    if elev <= elev_rules["low_band_max"]:
        return {
            "band": "low",
            "label": f"{elev:.0f} 米，低海拔修复带（{elev_rules['low_band_min']}-{elev_rules['low_band_max']} 米）",
            "elevation_m": elev,
            "note": "历史适宜带、现多为退化地，是修复主战场",
        }
    if elev <= elev_rules["core_max"]:
        return {
            "band": "core",
            "label": f"{elev:.0f} 米，核心活动带（{elev_rules['core_min']}-{elev_rules['core_max']} 米）",
            "elevation_m": elev,
            "note": "猿群主要活动区，干预须格外谨慎",
        }
    return {
        "band": "high",
        "label": f"{elev:.0f} 米，高海拔非适宜带（高于 {elev_rules['core_max']} 米）",
        "elevation_m": elev,
        "note": "仅占活动记录 1.4%，大额修复边际收益极低",
    }


# ================= 第 1 道判断：退化 =================

def diagnose(patch: Dict[str, Any], rules: Dict[str, Any]) -> Dict[str, Any]:
    triggered: List[Dict[str, Any]] = []
    normal: List[Dict[str, Any]] = []
    not_evaluated: List[Dict[str, Any]] = []

    for rule in rules["degradation"]["rules"]:
        field = rule["indicator"]
        value = _get(patch, field)
        hit = _compare(rule["op"], value, rule["threshold"])

        base = {
            "id": rule["id"],
            "name": rule["name"],
            "indicator": field,
            "value": value,
            "op": rule["op"],
            "threshold": rule["threshold"],
            "unit": rule.get("unit", ""),
            "implication": rule.get("implication", ""),
            "basis": rule.get("basis") or {},
            "basis_note": rule.get("basis_note", ""),
            "provenance": rule.get("provenance", "unspecified"),
            "calibration_needed": bool(rule.get("calibration_needed", False)),
        }

        if hit is None:
            base["reason"] = "指标缺失，无法判定"
            not_evaluated.append(base)
            continue

        if not hit:
            normal.append(base)
            continue

        # 定等级
        severity = "中度"
        if rule["op"] in ("<", "<=") and "severe_below" in rule:
            if float(value) <= float(rule["severe_below"]):
                severity = "重度"
        if rule["op"] in (">", ">=") and "severe_above" in rule:
            if float(value) >= float(rule["severe_above"]):
                severity = "重度"
        base["severity"] = severity
        base["judge"] = f"{value} {rule['op']} {rule['threshold']}（{rule.get('unit','')}）"
        triggered.append(base)

    return {
        "triggered": triggered,
        "normal": normal,
        "not_evaluated": not_evaluated,
        "degradation_names": [t["name"] for t in triggered],
        "elevation": elevation_band(patch, rules),
    }


# ================= 第 3 道判断之一：认知陷阱 =================

def check_traps(patch: Dict[str, Any], diagnosis: Dict[str, Any], rules: Dict[str, Any]) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    deg_names = diagnosis["degradation_names"]

    for trap in rules["measures"]["traps"]:
        matched = True
        details = []

        for cond in trap["when_all"]:
            field = cond["field"]
            op = cond["op"]

            if field == "any_degradation":
                ok = any(d in cond["value"] for d in deg_names)
                details.append(f"已诊断退化类型与陷阱条件{'吻合' if ok else '不吻合'}")
                matched = matched and ok
                continue
            if field == "no_degradation":
                ok = (len(deg_names) == 0)
                details.append(f"未诊断出退化：{ok}")
                matched = matched and (ok == cond["value"])
                continue

            res = _compare(op, _get(patch, field), cond["value"])
            details.append(f"{field} {op} {cond['value']} -> {res}")
            if res is False:
                matched = False
            elif res is None:
                matched = False  # 数据缺失不算命中，避免误报

        if matched:
            alerts.append({
                "id": trap["id"],
                "name": trap["name"],
                "alert": trap["alert"],
                "consequence": trap["consequence"],
                "basis_note": trap.get("basis_note", ""),
                "evidence": trap.get("evidence") or {},
                "details": details,
            })

    return alerts


# ================= 第 3 道判断之二：措施适用性 =================

def _measure_evidence_from_rules(measure: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return measure.get("evidence_lit")


def evaluate_measures(
    patch: Dict[str, Any],
    diagnosis: Dict[str, Any],
    rules: Dict[str, Any],
    traps: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    deg_names = diagnosis["degradation_names"]
    trap_ids = [t["id"] for t in traps]
    # 只靠"课题组暂定阈值"撑起来的退化类型：据此推荐的措施降级为需现场核实
    weak_basis_names = {
        t["name"] for t in diagnosis.get("triggered", []) if t.get("calibration_needed")
    }
    results: List[Dict[str, Any]] = []

    for m in rules["measures"]["measures"]:
        cond_rows = []
        hard_fail = False
        unknown = False
        soft_fail = False

        for c in m.get("conditions", []):
            res = _compare(c["op"], _get(patch, c["field"]), c["value"])
            state = "通过" if res is True else ("不满足" if res is False else "数据缺失")
            cond_rows.append({
                "label": c["label"],
                "field": c["field"],
                "op": c["op"],
                "value": c["value"],
                "state": state,
            })
            if res is False:
                if c.get("hard"):
                    hard_fail = True
                else:
                    soft_fail = True
            elif res is None:
                if c.get("hard"):
                    unknown = True
                else:
                    soft_fail = True

        # 排除条件
        excluded = None
        for ex in m.get("excluded_when", []) or []:
            if _compare(ex["op"], _get(patch, ex["field"]), ex["value"]) is True:
                excluded = ex

        # 是否对上了本斑块的退化类型
        hits_degradation = False
        if "__always__" in m.get("applies_when", []):
            hits_degradation = True
        else:
            hits_degradation = any(d in m.get("applies_when", []) for d in deg_names)

        reasons: List[str] = []
        if excluded:
            status = "不推荐"
            reasons.append(f"命中禁用条件：{excluded['reason']}")
        elif not hits_degradation:
            status = "不推荐"
            reasons.append("本斑块未诊断出该措施针对的退化类型，属于无的放矢")
        elif hard_fail:
            status = "不推荐"
            reasons.append("硬性适用条件不满足")
        elif unknown:
            status = "需现场核实"
            reasons.append("关键指标缺失，先补测再定")
        elif soft_fail:
            status = "需现场核实"
            reasons.append("次要条件偏弱或缺失，需现场确认后实施")
        else:
            status = "推荐"

        # 认知陷阱对结论的修正（这是最要紧的一层）
        if "T1" in trap_ids:
            if m["id"] == "M5":
                status = "不推荐"
                reasons.append("命中陷阱 T1：猿群高频利用的次生林禁止改造")
            elif m["id"] == "M2":
                status = "需现场核实"
                reasons.append("命中陷阱 T1：只允许小规模点补食源，禁止整片补植")
            elif m["id"] == "M1":
                status = "需现场核实"
                reasons.append("命中陷阱 T1：不做大规模整地修复，只做林窗式微改造")
            elif m["id"] == "M4":
                status = "推荐"
                reasons.append("命中陷阱 T1：封育+监测是本斑块的首选，替代工程性修复")
        if any(t in trap_ids for t in ("T2", "T3")) and m["id"] in ("M1", "M2", "M5"):
            status = "不推荐"
            reasons.append("海拔不在适宜带，修复投入难以被利用（见陷阱 T2/T3）")
        if "T4" in trap_ids and m["id"] != "M8":
            status = "不推荐"
            reasons.append("原生林无退化，无需修复工程（见陷阱 T4）")

        # 依据强度不足时的降级：阈值是课题组暂定值，只能给"去现场核实"
        if status == "推荐" and weak_basis_names:
            hits = [d for d in m.get("applies_when", []) if d in weak_basis_names]
            if hits:
                status = "需现场核实"
                reasons.append(
                    f"该措施面向的「{'、'.join(hits)}」判据用的是课题组暂定阈值，尚无文献校准，"
                    f"先现场核实指标再定投入"
                )

        results.append({
            "id": m["id"],
            "name": m["name"],
            "one_line": m["one_line"],
            "status": status,
            "reasons": reasons,
            "conditions": cond_rows,
            "targets_threats": m.get("targets_threats", []),
            "scale_hint": m.get("scale_hint", ""),
            "cost_hint": m.get("cost_hint", ""),
            "risk": m.get("risk", ""),
            "evidence_lit": _measure_evidence_from_rules(m),
            "aliases": m.get("aliases", []),
        })

    # 排序：推荐 > 需核实 > 不推荐
    order = {"推荐": 0, "需现场核实": 1, "不推荐": 2}
    results.sort(key=lambda x: (order[x["status"]], x["id"]))
    return results


def summarize(measures: List[Dict[str, Any]]) -> Dict[str, int]:
    out = {"推荐": 0, "需现场核实": 0, "不推荐": 0}
    for m in measures:
        out[m["status"]] = out.get(m["status"], 0) + 1
    return out
