"""知识图谱视图：从 SQLite 取出实体间真实关系，渲染成可拖动的交互图。

数据来源是 scripts/export_graph.py 导出的 entity_edges 表（已剔除实体消歧用的
SIMILAR 噪声边），关系名、方向、权重、出处全部沿用图谱里原有的，不做任何改写。

两类视图：
    case_subgraph(result)   一次诊断涉及的关系子图（病例节点 + 本体节点）
    neighborhood(center)    任选一个实体，向外展开两跳的邻域
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict, deque
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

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
    "未知": "#9E9E9E",
    "斑块": "#0D47A1",
    "退化类型": "#D84315",
}

STATUS_COLOR = {"推荐": "#2E7D5B", "需现场核实": "#EF6C00", "不推荐": "#9E9E9E"}
STATUS_TEXT = {"推荐": "✅推荐", "需现场核实": "⚠️需核实", "不推荐": "❌不推荐"}

ASSETS = Path(__file__).resolve().parent / "assets" / "vis-network.min.js"


class GraphStore:
    """把 entity_edges 读进内存，提供邻居查询。"""

    def __init__(self, db_path: str | Path):
        self.out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.inn: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.type_of: Dict[str, str] = {}
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        for r in con.execute(
            "SELECT src, rel, dst, src_type, dst_type, weight, source_file, evidence FROM entity_edges"
        ):
            rec = {
                "rel": r["rel"], "weight": r["weight"] or 0.0,
                "source_file": r["source_file"] or "", "evidence": r["evidence"] or "",
            }
            self.out[r["src"]].append({**rec, "other": r["dst"]})
            self.inn[r["dst"]].append({**rec, "other": r["src"]})
            self.type_of.setdefault(r["src"], r["src_type"] or "未知")
            self.type_of.setdefault(r["dst"], r["dst_type"] or "未知")
        con.close()
        for d in (self.out, self.inn):
            for k in d:
                d[k].sort(key=lambda x: -(x["weight"] or 0))

    # -- 查询 -------------------------------------------------------------
    def degree(self, node: str) -> int:
        return len(self.out.get(node, [])) + len(self.inn.get(node, []))

    def neighbors(self, node: str, limit: int = 4,
                  exclude_rels: Iterable[str] = ()) -> List[Dict[str, Any]]:
        """按权重取最相关的邻居，带方向（out=本→它，in=它→本）。"""
        excl = set(exclude_rels)
        ranked = [(e, "out") for e in self.out.get(node, []) if e["rel"] not in excl]
        ranked += [(e, "in") for e in self.inn.get(node, []) if e["rel"] not in excl]
        ranked.sort(key=lambda x: -(x[0]["weight"] or 0))
        seen, out = set(), []
        for e, d in ranked:
            key = (e["rel"], e["other"], d)
            if key in seen:
                continue
            seen.add(key)
            out.append({**e, "dir": d})
            if len(out) >= limit:
                break
        return out

    def top_nodes(self, kinds: Tuple[str, ...] = ("威胁因素", "修复措施"), k: int = 12) -> List[Tuple[str, str, int]]:
        best = defaultdict(int)
        for node, t in self.type_of.items():
            if t in kinds:
                best[node] = self.degree(node)
        ranked = sorted(best.items(), key=lambda x: -x[1])[:k]
        return [(n, self.type_of[n], d) for n, d in ranked]


# ------------------------------------------------------------------ 建图

def _node(nid: str, label: str, group: str, fontsize: int = 18, shape: str = "box",
          extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    n = {
        "id": nid,
        "label": label,
        "group": group,
        "shape": shape,
        "font": {"size": fontsize, "color": "#FFFFFF", "face": "Microsoft YaHei, sans-serif", "vadjust": 1},
        "color": {"background": TYPE_COLOR.get(group, "#9E9E9E"), "border": TYPE_COLOR.get(group, "#9E9E9E"),
                  "highlight": {"background": "#FFB300", "border": "#FF6F00"}},
        "borderWidth": 2,
        "margin": 10,
    }
    if extra:
        n.update(extra)
    return n


def _edge(src: str, dst: str, label: str, width: float = 1.0, dashed: bool = False,
          color: str = "#78909C") -> Dict[str, Any]:
    return {
        "from": src, "to": dst, "label": label,
        "arrows": {"to": {"enabled": True, "scaleFactor": 0.6}},
        "color": {"color": color, "highlight": "#FF6F00", "opacity": 1},
        "font": {"size": 14, "color": "#37474F", "face": "Microsoft YaHei, sans-serif",
                 "background": "#FFFFFFCC", "strokeWidth": 0},
        "width": width,
        "dashes": dashed,
        "smooth": {"enabled": True, "type": "dynamic"},
    }


def case_subgraph(store: GraphStore, result: Dict[str, Any],
                  max_measure: int = 8, max_per_node: int = 3) -> Dict[str, Any]:
    """一次诊断 → 交互图数据（节点 + 边 + 图例）。"""
    patch = result.get("patch") or {}
    diag = result.get("diagnosis") or {}
    threats = result.get("threats") or []
    measures = result.get("measures") or []
    evidence_map = result.get("evidence_map") or {}

    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    names = {}

    def add(n: Dict[str, Any]) -> None:
        nodes[n["id"]] = n
        names[n["id"]] = n["label"]

    # 斑块
    pid = "CASE:斑块"
    name = patch.get("patch_name") or patch.get("patch_id") or "该斑块"
    bits = []
    if isinstance(patch.get("elevation_m"), (int, float)):
        bits.append(f"{patch['elevation_m']:g} 米")
    if patch.get("vegetation_type"):
        bits.append(str(patch["vegetation_type"]))
    add(_node(pid, name + ("\n" + "·".join(bits) if bits else ""), "斑块", fontsize=18))

    # 退化类型
    deg = diag.get("triggered") or []
    if deg:
        for d in deg:
            did = f"CASE:退化:{d['name']}"
            add(_node(did, f"{d['name']}\n{d.get('severity', '')}", "退化类型", fontsize=20))
            edges.append(_edge(pid, did, "判为", width=2, color="#EF6C00"))
    else:
        did = "CASE:退化:无"
        add(_node(did, "未触发退化判据", "退化类型", fontsize=20))
        edges.append(_edge(pid, did, "判为", width=2, color="#BDBDBD"))

    # 威胁（真实边：受威胁于） + 威胁的邻域（真实边）
    if threats:
        sid = "本体:海南长臂猿"
        add(_node(sid, "海南长臂猿", "物种", fontsize=20, shape="ellipse"))
        for t in threats:
            tid = t["threat"]
            if tid not in nodes:
                add(_node(tid, tid, "威胁因素", fontsize=18))
            w = float(t.get("weight") or 0.0)
            edges.append(_edge(sid, tid, "受威胁于", width=1.5 + min(w, 1.0) * 2.5, color="#C62828"))
            # 斑块与主导威胁之间是"推断"关系，用虚线区分，避免和本体边混淆
            edges.append(_edge(pid, tid, "主导威胁(推断)", width=1, dashed=True, color="#90A4AE"))
            # 威胁的两跳邻域（排除回到物种的边）
            for nb in store.neighbors(tid, limit=max_per_node, exclude_rels=("受威胁于",)):
                nid = nb["other"]
                if nid in nodes:
                    continue
                ntype = store.type_of.get(nid, "未知")
                add(_node(nid, nid, ntype, fontsize=18))
                if nb["dir"] == "out":
                    edges.append(_edge(tid, nid, nb["rel"], width=1 + nb["weight"]))
                else:
                    edges.append(_edge(nid, tid, nb["rel"], width=1 + nb["weight"]))

    # 措施（三态上色） + 每条措施在库里真实作用的对象
    shown = [m for m in measures if m["status"] == "推荐"][:max_measure]
    shown += [m for m in measures if m["status"] == "需现场核实"][:2]
    for m in shown:
        mid = f"MEASURE:{m['id']}"
        color = STATUS_COLOR[m["status"]]
        add({
            **_node(mid, m["name"], "修复措施", fontsize=20),
            "color": {"background": color, "border": color, "highlight": {"background": "#FFB300", "border": "#FF6F00"}},
        })
        edges.append(_edge(pid, mid, STATUS_TEXT[m["status"]], width=2,
                           dashed=m["status"] != "推荐", color=color))

        # 库里的真实连边：优先用 evidence_map，其次用别名在 store 里的节点
        ev = sorted(evidence_map.get(m["id"]) or [], key=lambda x: -(x.get("weight") or 0))
        if ev:
            for e in ev[:max_per_node]:
                target = e["target"]
                ttype = e.get("target_type") or "未知"
                if target not in nodes:
                    add(_node(target, target, ttype, fontsize=18))
                edges.append(_edge(mid, target, e.get("rel") or "作用", width=1 + (e.get("weight") or 0)))
        else:
            db_node = next((a for a in (m.get("aliases") or []) if a in store.type_of), None)
            if db_node:
                for nb in store.neighbors(db_node, limit=max_per_node):
                    if nb["other"] in nodes:
                        continue
                    add(_node(nb["other"], nb["other"], store.type_of.get(nb["other"], "未知"), fontsize=18))
                    if nb["dir"] == "out":
                        edges.append(_edge(mid, nb["other"], nb["rel"], width=1 + nb["weight"]))
                    else:
                        edges.append(_edge(nb["other"], mid, nb["rel"], width=1 + nb["weight"]))

    return _finalize(nodes, edges)


def neighborhood(store: GraphStore, center: str, depth: int = 2, cap: int = 55, branch: int = 7) -> Dict[str, Any]:
    """以某个实体为中心展开邻域（广度优先，按权重优先）。"""
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    seen_edges = set()

    ctype = store.type_of.get(center, "未知")
    nodes[center] = _node(center, center, ctype, fontsize=20,
                          shape="ellipse" if ctype == "物种" else "box")
    queue = deque([(center, 0)])
    while queue and len(nodes) < cap:
        cur, d = queue.popleft()
        if d >= depth:
            continue
        for nb in store.neighbors(cur, limit=branch):
            other = nb["other"]
            if other not in nodes and len(nodes) < cap:
                nodes[other] = _node(other, other, store.type_of.get(other, "未知"), fontsize=18)
                queue.append((other, d + 1))
            if other in nodes:
                key = (cur, other, nb["rel"]) if nb["dir"] == "out" else (other, cur, nb["rel"])
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                if nb["dir"] == "out":
                    edges.append(_edge(cur, other, nb["rel"], width=1 + nb["weight"]))
                else:
                    edges.append(_edge(other, cur, nb["rel"], width=1 + nb["weight"]))
    return _finalize(nodes, edges)


def _finalize(nodes: Dict[str, Dict[str, Any]], edges: List[Dict[str, Any]]) -> Dict[str, Any]:
    used = {e["from"] for e in edges} | {e["to"] for e in edges}
    keep = {k: v for k, v in nodes.items() if k in used or len(nodes) <= 2}
    return {"nodes": list(keep.values()), "edges": edges}


# ------------------------------------------------------------------ 渲染

@lru_cache(maxsize=1)
def _vis_js() -> str:
    return ASSETS.read_text(encoding="utf-8")


_TEMPLATE = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
 html,body {{margin:0;padding:0;height:100%;background:transparent;font-family:"Microsoft YaHei",sans-serif;}}
 #net {{width:100%;height:{height}px;border:1px solid #E0E0E0;border-radius:10px;background:#FAFBFA;}}
 #hint {{position:absolute;left:10px;bottom:8px;font-size:11px;color:#78909C;background:#FFFFFFCC;
         padding:3px 7px;border-radius:6px;}}
 .toolbar {{position:absolute;right:10px;top:8px;display:flex;gap:6px;}}
 .toolbar button {{font-size:12px;padding:3px 9px;border:1px solid #CFD8DC;background:#fff;border-radius:6px;cursor:pointer;}}
</style>
<script>{vis_js}</script>
</head>
<body>
<div style="position:relative">
  <div id="net"></div>
  <div class="toolbar">
    <button onclick="net.moveTo({{scale:1.4, animation:true}})">放大</button>
    <button onclick="net.moveTo({{scale:0.5, animation:true}})">缩小</button>
    <button onclick="net.fit({{animation:true}})">适应</button>
  </div>
  <div id="hint">滚轮/双指缩放 · 拖动节点 · 点节点看全名</div>
</div>
<script>
var nodes = new vis.DataSet({nodes});
var edges = new vis.DataSet({edges});
var container = document.getElementById('net');
var data = {{nodes: nodes, edges: edges}};
var options = {{
  physics: {{solver: 'forceAtlas2Based', forceAtlas2Based: {{gravitationalConstant: -45, springLength: 90,
             springConstant: 0.09, avoidOverlap: 0.35}}, stabilization: {{iterations: 400}}, minVelocity: 0.6}},
  interaction: {{hover: true, tooltipDelay: 150, navigationButtons: false, keyboard: false,
                multiselect: false, zoomSpeed: 0.6}},
  nodes: {{chosen: false, widthConstraint: {{maximum: 170}}}},
  edges: {{selectionWidth: 2, smooth: {{enabled: true, type: 'dynamic'}}}},
  layout: {{improvedLayout: true}}
}};
var net = new vis.Network(container, data, options);
net.once('stabilizationIterationsDone', function() {{
  net.setOptions({{physics: {{enabled: false}}}});
  net.fit({{animation: {{duration: 500}}}});
}});
setTimeout(function() {{ if (net.getScale() < 0.6) {{ net.fit({{animation: {{duration: 400}}}}); }} }}, 1500);
net.on('click', function(p) {{
  if (p.nodes.length) {{
    var n = nodes.get(p.nodes[0]);
    container.style.borderColor = '#FFB300';
    document.getElementById('hint').textContent = n.label.replace(/\\n/g, ' ');
    setTimeout(function() {{ container.style.borderColor = '#E0E0E0'; }}, 1200);
  }}
}});
</script>
</body></html>"""


def render(data: Dict[str, Any], height: int = 560) -> str:
    """生成自包含 HTML（vis-network 已随仓库打包，无需外网/CDN）。"""
    return _TEMPLATE.format(
        height=height,
        vis_js=_vis_js(),
        nodes=json.dumps(data["nodes"], ensure_ascii=False),
        edges=json.dumps(data["edges"], ensure_ascii=False),
    )
