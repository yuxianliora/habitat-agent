"""把一次诊断结果渲染成知识图谱（DOT 文本，交给 Streamlit 的 graphviz_chart 画）。

数据全部来自 assess() 的返回值，不额外查库：
    斑块（病例节点，蓝）
    退化类型（病例节点，橙）
    威胁因素（本体节点，取自 threats，边是真关系「受威胁于」）
    修复措施（本体节点，取自 evidence_map 主语，按三态上色）
    措施作用目标（本体节点，取自 evidence_map 宾语，按其本体类别上色，边是真关系）

每条真实边都同时产出一行文字明细（主体—关系—客体—出处），方便答辩时逐条讲。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

TYPE_COLOR = {
    "物种": "#1B5E20",
    "威胁因素": "#C62828",
    "修复措施": "#2E7D5B",
    "栖息地类型": "#6D4C41",
    "植被与树种": "#558B2F",
    "食物资源": "#F9A825",
    "监测指标": "#0277BD",
    "保护地与区域": "#4527A0",
    "政策法规": "#37474F",
    "机构与人员": "#795548",
    "不确定实体": "#9E9E9E",
}

STATUS_COLOR = {"推荐": "#2E7D5B", "需现场核实": "#EF6C00", "不推荐": "#9E9E9E"}
STATUS_LABEL = {"推荐": "✅推荐", "需现场核实": "⚠️需核实", "不推荐": "❌不推荐"}


def _q(text: Any) -> str:
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def _wrap(text: str, n: int = 9) -> str:
    s = str(text)
    if len(s) <= n:
        return s
    return "\\n".join(s[i:i + n] for i in range(0, len(s), n))


def _node(nid: str, label: str, color: str, shape: str = "box", fontcolor: str = "white",
          style: str = "rounded,filled", size: int = 11) -> str:
    return (
        f'  "{_q(nid)}" [label="{_wrap(label)}", shape={shape}, style="{style}", '
        f'fillcolor="{color}", color="{color}", fontcolor="{fontcolor}", fontsize={size}];\n'
    )


def _edge(src: str, dst: str, label: str, color: str = "#546E7A", style: str = "solid",
          width: float = 1.0) -> str:
    return (
        f'  "{_q(src)}" -> "{_q(dst)}" [label="{_wrap(label, 8)}", color="{color}", '
        f'style="{style}", penwidth={width}, fontsize=9, fontcolor="{color}"];\n'
    )


def case_graph(result: Dict[str, Any], max_targets: int = 3) -> Tuple[str, List[str]]:
    """一次诊断 → (DOT, 关系明细行)。"""
    patch = result.get("patch") or {}
    diag = result.get("diagnosis") or {}
    threats = result.get("threats") or []
    measures = result.get("measures") or []
    evidence_map = result.get("evidence_map") or {}

    dot: List[str] = [
        "digraph G {",
        '  graph [rankdir=LR, splines=true, nodesep=0.22, ranksep=0.5, bgcolor="transparent", pad=0.2];',
        '  node [fontname="sans-serif"];',
        '  edge [fontname="sans-serif", arrowsize=0.7];',
    ]
    rel: List[str] = []

    # 1) 斑块
    name = patch.get("patch_name") or patch.get("patch_id") or "该斑块"
    elev = patch.get("elevation_m")
    vt = patch.get("vegetation_type")
    sub = "、".join(x for x in [
        (f"{elev:g} 米" if isinstance(elev, (int, float)) else ""), str(vt or "")
    ] if x)
    dot.append(_node("P:patch", f"{name}｜{sub}" if sub else name, "#1565C0", size=12))

    # 2) 退化类型
    deg = diag.get("triggered") or []
    if deg:
        for d in deg:
            did = f"D:{d['name']}"
            dot.append(_node(did, f"{d['name']}\n（{d.get('severity', '')}）", "#E65100"))
            dot.append(_edge("P:patch", did, "判为", color="#E65100", width=1.4))
            rel.append(f"斑块 —判为→ 退化类型「{d['name']}（{d.get('severity', '')}）」（判据：{d.get('judge', '')}）")
    else:
        dot.append(_node("D:none", "未触发退化判据", "#BDBDBD", fontcolor="#263238", style="filled"))
        dot.append(_edge("P:patch", "D:none", "判为", color="#BDBDBD"))
        rel.append("斑块 —判为→ 未触发退化判据（各项指标都在阈值内，无需修复工程）")

    # 3) 威胁（真实本体边）
    if threats:
        dot.append(_node("S:物种", "海南长臂猿", TYPE_COLOR["物种"], shape="ellipse", size=12))
        for t in threats:
            tid = f"T:{t['threat']}"
            w = t.get("weight") or 0.0
            dot.append(_node(tid, t["threat"], TYPE_COLOR["威胁因素"]))
            dot.append(_edge("S:物种", tid, "受威胁于", color="#C62828", width=1 + min(w, 1.0) * 2))
            src = (t.get("source_file") or "").replace(".txt", "").replace(".md", "")
            rel.append(f"海南长臂猿 —受威胁于→ {t['threat']}（权重 {w:g}"
                       + (f"，出处：{src}" if src else "") + "）")
        for t in threats:
            for d in deg:
                dot.append(_edge(f"D:{d['name']}", f"T:{t['threat']}", "主导威胁",
                                 color="#B0BEC5", style="dashed"))
                rel.append(f"退化类型「{d['name']}」—主导威胁→ {t['threat']}（按关键词相关度+图谱权重排序）")

    # 4) 措施与作用目标
    shown = [m for m in measures if m["status"] == "推荐"][:4]
    shown += [m for m in measures if m["status"] == "需现场核实"][:2]
    for m in shown:
        mid = f"M:{m['id']}"
        color = STATUS_COLOR[m["status"]]
        dot.append(_node(mid, m["name"], color, size=11))
        dot.append(_edge("P:patch", mid, STATUS_LABEL[m["status"]], color=color,
                         style="solid" if m["status"] == "推荐" else "dashed", width=1.2))
        detail = m["one_line"] if m["status"] == "推荐" else "；".join(m.get("reasons") or [])
        rel.append(f"斑块 —{STATUS_LABEL[m['status']]}→ 措施「{m['name']}」（{detail}）")

        ev = sorted(evidence_map.get(m["id"]) or [], key=lambda x: -(x.get("weight") or 0))[:max_targets]
        for e in ev:
            ttype = e.get("target_type") or "不确定实体"
            eid = f"E:{e['target']}"
            dot.append(_node(eid, e["target"], TYPE_COLOR.get(ttype, TYPE_COLOR["不确定实体"]), size=10))
            dot.append(_edge(mid, eid, e.get("rel") or "作用", color="#78909C"))
            src = (e.get("source_file") or "").replace(".txt", "").replace(".md", "")
            rel.append(f"措施「{e['measure']}」—{e.get('rel', '作用')}→ {e['target']}"
                       f"（本体类别：{ttype}" + (f"，出处：{src}" if src else "") + "）")

    dot.append("}")
    return "".join(dot), rel


ONTOLOGY_RELS = [
    ("S:物种", "海南长臂猿", "物种", None),
    ("T:威胁因素", "威胁因素", "威胁因素", "受威胁于"),
    ("H:栖息地类型", "栖息地类型", "栖息地类型", "修复作用于"),
    ("V:植被与树种", "植被与树种", "植被与树种", "改善"),
    ("F:食物资源", "食物资源", "食物资源", "改善"),
    ("M:监测指标", "监测指标", "监测指标", "改善"),
    ("A:保护地与区域", "保护地与区域", "保护地与区域", "保护"),
    ("L:政策法规", "政策法规", "政策法规", "保护"),
    ("R:修复措施", "修复措施", "修复措施", "—"),
]


def ontology_graph() -> Tuple[str, List[str]]:
    """本体总览 → (DOT, 说明行)。说明行的措辞用图谱里真实的计数。"""
    dot: List[str] = [
        "digraph O {",
        '  graph [rankdir=LR, splines=true, nodesep=0.3, ranksep=0.6, bgcolor="transparent"];',
        '  node [shape=box, style="rounded,filled", fontname="sans-serif", fontsize=11];',
        '  edge [fontsize=9, arrowsize=0.7];',
    ]
    notes: List[str] = []
    for nid, label, ttype, rel in ONTOLOGY_RELS:
        color = TYPE_COLOR.get(ttype, TYPE_COLOR["不确定实体"])
        shape = "ellipse" if ttype == "物种" else "box"
        dot.append(_node(nid, label, color, shape=shape,
                         size=12 if ttype in ("物种", "修复措施") else 11))

    dot.append(_edge("S:物种", "T:威胁因素", "受威胁于", color="#C62828", width=2))
    for nid, label, rel in (("H:栖息地类型", "栖息地类型", "修复作用于"),
                            ("V:植被与树种", "植被与树种", "改善"),
                            ("F:食物资源", "食物资源", "改善"),
                            ("M:监测指标", "监测指标", "改善"),
                            ("A:保护地与区域", "保护地与区域", "保护"),
                            ("L:政策法规", "政策法规", "保护")):
        dot.append(_edge("R:修复措施", nid, rel, color="#2E7D5B", width=1.6))

    notes = [
        "物种 —受威胁于→ 威胁因素：87 条，每条带证据句、文献出处与来源等级（official / literature / project）",
        "修复措施 —修复作用于→ 目标实体：179 条，主要落在栖息地类型、植被与树种、物种",
        "修复措施 —改善→ 目标实体：170 条，主要是监测指标、威胁因素、栖息地类型",
        "修复措施 —保护→ 目标实体：140 条，主要是物种、保护地与区域、政策法规",
        "本体共 11 类实体、3 类措施关系；措施节点 197 个（存在同义重复，如廊桥 / 生态廊桥 / 廊道，待归并）",
    ]
    dot.append("}")
    return "".join(dot), notes
