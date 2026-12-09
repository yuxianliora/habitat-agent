"""把判定结果写成对话框里能直接读的回答（不调模型）。"""

from __future__ import annotations

from typing import Any, Dict, List

ICON = {"推荐": "✅", "需现场核实": "⚠️", "不推荐": "❌"}


def _top_threats(threats: List[Dict[str, Any]], n: int = 2) -> str:
    if not threats:
        return "（本斑块未诊断退化，不排威胁）"
    lines = []
    for i, t in enumerate(threats[:n], 1):
        ev = (t.get("evidence") or "").strip()
        src = (t.get("source_file") or "").replace(".txt", "").replace(".md", "")
        lines.append(f"{i}. **{t['threat']}** — {ev}" + (f"（出处：{src}）" if src else ""))
    return "\n".join(lines)


def answer_from_result(result: Dict[str, Any], question: str = "") -> str:
    patch = result["patch"]
    diag = result["diagnosis"]
    traps = result["traps"]
    measures = result["measures"]
    threats = result["threats"]

    elev = diag["elevation"]
    name = patch.get("patch_name") or patch.get("patch_id") or "该斑块"

    L: List[str] = []

    # 结论
    if diag["triggered"]:
        types = "、".join(f"{t['name']}（{t['severity']}）" for t in diag["triggered"])
        L.append(f"**诊断**：{name}位于 {elev['label']}，判为 {types}。")
    else:
        L.append(f"**诊断**：{name}位于 {elev['label']}，各项指标未触发退化判据，这块地暂时不需要修复工程。")
    L.append("")

    # 威胁
    if diag["triggered"]:
        L.append("**主导威胁（来自图谱）**")
        L.append(_top_threats(threats))
        L.append("")

    # 陷阱
    if traps:
        for t in traps:
            L.append(f"**⚠️ 先别动手：{t['name']}**")
            L.append(f"{t['alert']}")
            L.append(f"处置：{t['consequence']}")
            L.append("")

    # 措施分组
    ok = [m for m in measures if m["status"] == "推荐"]
    chk = [m for m in measures if m["status"] == "需现场核实"]
    no = [m for m in measures if m["status"] == "不推荐"]

    if ok:
        L.append(f"**该做的（{len(ok)} 条）**")
        for m in ok:
            L.append(f"✅ **{m['name']}**：{m['one_line']}")
            if m["reasons"]:
                L.append(f"　- 依据：{m['reasons'][0]}")
            conds = [c for c in m["conditions"]]
            if conds:
                hit = "；".join(f"{c['label']}→{c['state']}" for c in conds[:3])
                L.append(f"　- 条件核对：{hit}")
            L.append(f"　- 规模：{m['scale_hint']}" if m.get("scale_hint") else "")
        L.append("")

    if chk:
        L.append(f"**先核实再做（{len(chk)} 条）**")
        for m in chk:
            L.append(f"⚠️ **{m['name']}**：{'；'.join(m['reasons']) or '条件偏弱，需现场确认'}")
        L.append("")

    if no:
        L.append(f"**别做（{len(no)} 条）**")
        for m in no:
            L.append(f"❌ **{m['name']}**：{'；'.join(m['reasons']) or '条件不满足'}")
        L.append("")

    # 依据
    dois = set()
    for t in diag["triggered"]:
        b = t.get("basis") or {}
        if b.get("doi"):
            dois.add(b["doi"])
    for t in traps:
        e = t.get("evidence") or {}
        if e.get("doi"):
            dois.add(e["doi"])
    if dois:
        from habitat_agent.report import _ledger_text

        segs = []
        for d in sorted(dois):
            status = _ledger_text(d)
            status = status if len(status) <= 60 else status[:60] + "…"
            segs.append(f"{d}（{status}）")
        L.append("**依据**：判定阈值与关键结论取自文献原文摘句，DOI：" + "、".join(segs) + "。其他依据见图谱证据句与来源文件。")
        L.append("")

    # 缺口
    g = result.get("meta", {}).get("gaps") or []
    if g:
        L.append("**还缺这些数据（补齐后判断会更准）**")
        for x in g[:4]:
            L.append(f"- {x}")
        L.append("")

    files = result.get("files") or {}
    if files.get("markdown"):
        L.append(f"_完整报告（含证据句与逐条条件表）已生成：{files['markdown']}_")

    return "\n".join([x for x in L if x is not None])
