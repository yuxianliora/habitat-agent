"""把判据结果写成一份能直接给导师看的 Markdown / JSON 报告。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

STATUS_ICON = {"推荐": "✅", "需现场核实": "⚠️", "不推荐": "❌"}


def _fmt_value(v):
    if v is None or v == "":
        return "未提供"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _ledger() -> List[Dict[str, Any]]:
    """核验台账：统一由 graphrag_agent.verification.ledger 提供（全项目一份）。"""
    try:
        from graphrag_agent.verification import ledger as _ledger_mod

        return _ledger_mod.items()
    except Exception:
        return []


def _ledger_text(doi: str, file_name: str = "") -> str:
    for item in _ledger():
        hit = (doi and item.get("doi") == doi) or (file_name and item.get("file") == file_name)
        if not hit:
            continue
        verdict = item.get("verdict")
        checks = item.get("checks") or {}
        label = {"verified": "已核验可入库", "doubtful": "存疑待复核", "rejected": "核验未通过"}.get(verdict, verdict)
        if isinstance(checks, dict):
            detail = "；".join(f"{k}={v}" for k, v in checks.items())
        else:
            detail = str(checks)[:240]
        return f"{label}（{detail}）"
    return "未核验（台账无记录）"


def generate_markdown(
    patch: Dict[str, Any],
    diagnosis: Dict[str, Any],
    traps: List[Dict[str, Any]],
    measures: List[Dict[str, Any]],
    threats: List[Dict[str, Any]],
    evidence_map: Dict[str, List[Dict[str, Any]]],
    meta: Dict[str, Any],
) -> str:
    L: List[str] = []
    elev = diagnosis["elevation"]
    summary = {s: sum(1 for m in measures if m["status"] == s) for s in ("推荐", "需现场核实", "不推荐")}

    # 标题
    L.append(f"# 生境退化诊断与修复决策报告 · {patch.get('patch_name') or patch.get('patch_id')}")
    L.append("")
    L.append(f"**斑块编号**：{patch.get('patch_id', '')}")
    L.append(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L.append(f"**规则版本**：{meta.get('rules_version', '')}")
    L.append(f"**图谱规模**：{meta.get('graph_stats_text', '未连接图谱')}")
    L.append(f"**生成方式**：离线规则判定 + 图谱证据检索（未调用大模型，结果可复现）")
    L.append("")
    L.append("---")
    L.append("")

    # 一、结论
    L.append("## 一、一句话结论")
    L.append("")
    if diagnosis["triggered"]:
        types = "、".join(f"{t['name']}（{t['severity']}）" for t in diagnosis["triggered"])
        if threats:
            L.append(f"该斑块诊断为 **{types}**，海拔 {elev['label']}；主导威胁为 **{threats[0]['threat']}**。")
        else:
            L.append(f"该斑块诊断为 **{types}**，海拔 {elev['label']}。")
    else:
        L.append(f"该斑块未触发任何退化判据，海拔 {elev['label']}。")
    L.append("")
    L.append(
        f"措施结论：推荐 **{summary['推荐']}** 条，需现场核实 **{summary['需现场核实']}** 条，"
        f"不推荐 **{summary['不推荐']}** 条。"
    )
    if traps:
        L.append("")
        L.append(f"**认知陷阱告警 {len(traps)} 条**：" + "；".join(t["name"] for t in traps))
    L.append("")

    # 二、输入
    L.append("## 二、输入指标")
    L.append("")
    L.append("| 指标 | 数值 | 说明 |")
    L.append("|---|---|---|")
    rows = [
        ("海拔", f"{_fmt_value(patch.get('elevation_m'))} 米", elev["label"]),
        ("植被型", _fmt_value(patch.get("vegetation_type")), ""),
        ("面积", f"{_fmt_value(patch.get('area_ha'))} 公顷", ""),
        ("连通性指数", _fmt_value(patch.get("connectivity")), "1 为完全连通"),
        ("冠层郁闭度", _fmt_value(patch.get("canopy_closure")), "0-1"),
        ("食源树种密度", _fmt_value(patch.get("food_tree_density_ratio")), "相对同类型未干扰林分"),
        ("年人为干扰", f"{_fmt_value(patch.get('human_disturbance_per_year'))} 次/年", "盗猎、盗伐、采集、穿越合计"),
        ("猿群利用强度", _fmt_value(patch.get("gibbon_use_intensity")), "high/medium/low/none/unknown"),
        ("距现有家域", f"{_fmt_value(patch.get('distance_to_home_range_km'))} 公里", ""),
        ("与最近斑块间距", f"{_fmt_value(patch.get('patch_gap_m'))} 米", ""),
        ("有无居民/商品林", _fmt_value(patch.get("has_residents_or_plantation")), ""),
    ]
    for name, val, note in rows:
        L.append(f"| {name} | {val} | {note} |")
    L.append("")

    # 三、诊断
    L.append("## 三、诊断：退化类型与等级")
    L.append("")
    if diagnosis["triggered"]:
        for t in diagnosis["triggered"]:
            L.append(f"### {t['name']} · {t['severity']}（{t['id']}）")
            L.append("")
            L.append(f"- 判据：{t['judge']}")
            if t.get("implication"):
                L.append(f"- 含义：{t['implication']}")
            basis = t.get("basis") or {}
            if basis.get("quote_en"):
                L.append(f"- 依据（原文摘句）：*“{basis['quote_en']}”*")
                L.append(f"  - 出处：{basis.get('file', '')}｜DOI {basis.get('doi', '')}")
            elif t.get("basis_note"):
                L.append(f"- 依据说明：{t['basis_note']}")
            if t.get("calibration_needed"):
                L.append("- ⚠️ **依据强度**：该阈值为课题组暂定值，未经文献校准；据此推荐的措施一律降级为「需现场核实」")
            L.append("")
    else:
        L.append("未触发任何退化判据。")
        L.append("")

    if diagnosis["normal"]:
        L.append("**判定为正常的指标**：" + "、".join(
            f"{n['name']}（{_fmt_value(n['value'])}）" for n in diagnosis["normal"]
        ))
        L.append("")
    if diagnosis["not_evaluated"]:
        L.append("**无法判定的指标（缺数据）**：" + "、".join(n["name"] for n in diagnosis["not_evaluated"]))
        L.append("")

    # 四、威胁
    L.append("## 四、主导威胁（来自图谱，按相关度与证据强度排序）")
    L.append("")
    if threats:
        for i, t in enumerate(threats, 1):
            L.append(f"**{i}. {t['threat']}**（相关度命中 {t['relevance_hits']}，图谱权重 {t['weight']:.2f}，综合 {t['score']:.2f}）")
            if t.get("evidence"):
                L.append(f"　- 图中证据句：{t['evidence']}")
            if t.get("source_file"):
                L.append(f"　- 来源：{t['source_file']}（{t.get('source_tier') or '未标层级'}）")
            L.append("")
    else:
        if diagnosis["triggered"]:
            L.append("图谱中未检索到威胁证据（可能未连接数据库或数据未覆盖该区域）。")
        else:
            L.append("本斑块未诊断出任何退化类型，因此不对主导威胁排序——无病就不找因。")
        L.append("")

    # 五、措施
    L.append("## 五、修复措施与适用条件判断")
    L.append("")
    L.append("每条措施给出三种结论之一：✅ 推荐 / ⚠️ 需现场核实 / ❌ 不推荐。判定依据是海拔、植被型、连通性等条件，不是模型的主观判断。")
    L.append("")
    for m in measures:
        L.append(f"### {STATUS_ICON.get(m['status'], '')} {m['name']}（{m['id']}）— {m['status']}")
        L.append("")
        L.append(f"{m['one_line']}")
        L.append("")
        if m["reasons"]:
            L.append("**判定理由**：")
            for r in m["reasons"]:
                L.append(f"- {r}")
            L.append("")
        if m["conditions"]:
            L.append("**适用条件逐条核对**：")
            L.append("")
            L.append("| 条件 | 本斑块要求 | 核对结果 |")
            L.append("|---|---|---|")
            for c in m["conditions"]:
                L.append(f"| {c['label']} | {c['op']} {c['value']} | {c['state']} |")
            L.append("")
        ev = evidence_map.get(m["id"]) or []
        if ev:
            L.append("**图谱证据**：")
            for e in ev[:4]:
                L.append(f"- {e['measure']} —[{e['rel']}]→ {e['target']}（w={e['weight']:.2f}）")
                if e.get("evidence"):
                    L.append(f"　- {e['evidence']}")
                if e.get("source_file"):
                    L.append(f"　- 来源：{e['source_file']}")
            L.append("")
        lit = m.get("evidence_lit")
        if lit and lit.get("quote_en"):
            L.append(f"**文献依据**：*“{lit['quote_en']}”*（DOI {lit.get('doi','')}）")
            L.append("")
        if m["status"] != "不推荐" and (m.get("scale_hint") or m.get("cost_hint") or m.get("risk")):
            L.append("**实施要点**：")
            if m.get("scale_hint"):
                L.append(f"- 规模：{m['scale_hint']}")
            if m.get("cost_hint"):
                L.append(f"- 成本量级：{m['cost_hint']}")
            if m.get("risk"):
                L.append(f"- 风险：{m['risk']}")
            L.append("")

    # 六、陷阱
    L.append("## 六、认知陷阱检查")
    L.append("")
    if traps:
        for t in traps:
            L.append(f"### ⚠️ {t['name']}（{t['id']}）")
            L.append("")
            L.append(f"- 告警：{t['alert']}")
            L.append(f"- 处置：{t['consequence']}")
            if t.get("basis_note"):
                L.append(f"- 背景：{t['basis_note']}")
            evd = t.get("evidence") or {}
            if evd.get("quote_en"):
                L.append(f"- 依据：*“{evd['quote_en']}”*（DOI {evd.get('doi','')}）")
            L.append("")
    else:
        L.append("本斑块未命中任何认知陷阱判据。")
        L.append("")

    # 七、不该做什么
    L.append("## 七、明确不做什么")
    L.append("")
    neg = [m for m in measures if m["status"] == "不推荐"]
    if neg:
        for m in neg:
            reason = m["reasons"][0] if m["reasons"] else "条件不满足"
            L.append(f"- **不做 {m['name']}**：{reason}")
    else:
        L.append("- 无被否定的措施。")
    L.append("")

    # 八、依据与溯源
    L.append("## 八、依据与溯源")
    L.append("")
    L.append("| 结论 | 依据类型 | 出处 | 核验状态 |")
    L.append("|---|---|---|---|")
    for t in diagnosis["triggered"]:
        basis = t.get("basis") or {}
        if basis.get("doi"):
            L.append(f"| {t['name']}判据 | 文献原文 | {basis.get('file','')}｜DOI {basis['doi']} | {_ledger_text(basis['doi'], basis.get('file',''))} |")
        elif t.get("basis_note"):
            strength = "课题组暂定（待校准）" if t.get("calibration_needed") else "课题组暂定值"
            L.append(f"| {t['name']}判据 | {strength} | {t['basis_note']} | 待核 |")
    for t in threats:
        if t.get("source_file"):
            L.append(f"| 威胁「{t['threat']}」 | 图谱关系 | {t['source_file']} | {t.get('source_tier') or '未标'} |")
    L.append("")

    # 九、审计与缺口
    L.append("## 九、审计信息与数据缺口")
    L.append("")
    L.append(f"- 规则版本：{meta.get('rules_version', '')}")
    L.append(f"- 图谱查询：{meta.get('query_count', 0)} 次（只读）")
    L.append(f"- 判定耗时：{meta.get('elapsed', 0):.2f} 秒")
    L.append(f"- 内存中未使用的模型：无（本报告零模型调用）")
    L.append("")
    gaps = meta.get("gaps") or []
    if gaps:
        L.append("**本斑块的数据缺口（下一轮采集清单）**：")
        for g in gaps:
            L.append(f"- {g}")
        L.append("")

    L.append("---")
    L.append("")
    L.append("*本报告由「海南长臂猿生境修复智能体」决策线自动生成；判定全部由可审计规则产生，未使用大模型自由发挥。*")

    return "\n".join(L)


def collect_gaps(
    patch: Dict[str, Any],
    diagnosis: Dict[str, Any],
    measures: List[Dict[str, Any]],
    evidence_map: Dict[str, List[Dict[str, Any]]] | None = None,
    graph_stats_text: str = "",
) -> List[str]:
    gaps = []
    for n in diagnosis["not_evaluated"]:
        gaps.append(f"缺指标「{n['name']}」（{n['indicator']}），无法判定该退化类型")
    for m in measures:
        if m["status"] == "需现场核实":
            missing = [c["label"] for c in m["conditions"] if c["state"] == "数据缺失"]
            if missing:
                gaps.append(f"措施「{m['name']}」缺条件数据：" + "；".join(missing))
    if patch.get("gibbon_use_intensity") in (None, "", "unknown"):
        gaps.append("缺猿群利用强度（鸣唱定位/红外相机记录），适用性判断会偏保守")

    # 阈值缺少文献支撑的，登记为待补
    for t in diagnosis["triggered"]:
        if t.get("basis_note") and not (t.get("basis") or {}).get("doi"):
            gaps.append(f"退化判据「{t['name']}」阈值为课题组暂定，尚无文献支撑，需补依据")

    # 图谱里同一措施存在多个名字（实体未归并）
    for mid, evs in (evidence_map or {}).items():
        names = {e["measure"] for e in evs}
        if len(names) > 1:
            gaps.append(f"措施 {mid} 在图谱中有 {len(names)} 个同义名（" + "、".join(sorted(names)) + "），需做实体归并")

    if "文献 4 篇" in (graph_stats_text or ""):
        gaps.append("S16A 已落盘但未入图（上次建图早于文件写入），需跑一次增量更新")
    return gaps


def write_reports(
    patch: Dict[str, Any],
    markdown: str,
    payload: Dict[str, Any],
    out_dir: Path,
    tag: str = "",
) -> Dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    pid = patch.get("patch_id") or "patch"
    base = f"诊断_{pid}{('_' + tag) if tag else ''}_{stamp}"
    md_path = out_dir / f"{base}.md"
    json_path = out_dir / f"{base}.json"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"markdown": str(md_path), "json": str(json_path)}
