"""推理层：监测数值 -> 问题 -> 图谱里的候选措施。

走的是一条确定的链路，不是让模型自由发挥：
  1. 拿监测值和本体里配置的阈值比对，命中问题码；
  2. 按问题码指定的关系去知识层查候选措施；
  3. 每条候选措施带着自己的证据编号交出去，后面才谈能不能用。
"""
from __future__ import annotations

import ontology


def diagnose(survey: dict) -> list[dict]:
    """把一个斑块的监测值翻译成问题清单。"""
    out: list[dict] = []
    for code, spec in ontology.PROBLEMS.items():
        value = survey.get(spec["indicator"])
        if value is None:
            continue
        op, thr = spec["op"], float(spec["threshold"])
        hit = (value < thr) if op == "<" else (value > thr)
        if hit:
            out.append({
                "code": code, "label": spec["label"], "indicator": spec["indicator"],
                "value": value, "threshold": thr, "op": op,
                "remedy_rel": spec["remedy_rel"], "remedy_target_type": spec["remedy_target_type"],
            })
    return out


def candidate_measures(store, problems: list[dict]) -> list[dict]:
    """按问题码去知识层取措施，每个措施带上证据编号。"""
    results: list[dict] = []
    seen: set[str] = set()
    for prob in problems:
        edges = store.list_edges(rel=prob["remedy_rel"], o_type=prob["remedy_target_type"])
        # 先按该问题的对口措施筛一遍，筛不出来再退回同关系的全部措施
        prefer = ontology.PROBLEMS.get(prob["code"], {}).get("prefer_measures") or []
        picked = [e for e in edges if e["s_name"] in prefer] if prefer else edges
        picked = picked or edges
        for e in picked:
            key = f"{e['s_name']}|{prob['code']}"
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "measure": e["s_name"],
                "problem_code": prob["code"],
                "problem_label": prob["label"],
                "via_rel": prob["remedy_rel"],
                "via_rel_label": ontology.REL_LABEL.get(prob["remedy_rel"], prob["remedy_rel"]),
                "target": e["o_name"],
                "claim_ids": e.get("claim_ids", []),
                "edge_confidence": float(e.get("confidence") or 0),
            })
    return results


def suitability(measure_name: str, survey: dict) -> tuple[str, str]:
    """措施与斑块条件的适宜性判定，返回 (结论, 说明)。

    结论取值：ok 适宜 / not_ok 不适宜 / unknown 缺少参数。
    参数来自 ontology.yaml 的 measure_baseline，由专家维护。
    """
    baseline = ontology.baseline_measures()
    spec = baseline.get(measure_name)
    if not spec:
        return "unknown", "本体里没有该措施的适宜性参数"
    props = spec.get("props") or {}
    notes: list[str] = []
    verdict = "ok"
    elev = survey.get("elevation_m")
    rain = survey.get("annual_rain_mm")
    if "elev_min" in props and elev is not None and elev < props["elev_min"]:
        verdict = "not_ok"; notes.append(f"海拔 {elev} 低于适宜下限 {props['elev_min']}")
    if "elev_max" in props and elev is not None and elev > props["elev_max"]:
        verdict = "not_ok"; notes.append(f"海拔 {elev} 高于适宜上限 {props['elev_max']}")
    if "rain_min" in props and rain is not None and rain < props["rain_min"]:
        verdict = "not_ok"; notes.append(f"年降水 {rain} 低于适宜下限 {props['rain_min']}")
    if not props:
        return "unknown", "该措施无地域参数约束"
    return verdict, ("；".join(notes) if notes else "海拔与降水均在适宜区间")
