"""知识图谱可视化。

设计取舍：
1. 不引任何外部 JS/CSS（vis-network、echarts 都走 CDN）。云端在国内，CDN 时通时不通，
   一旦挂掉整个图就白屏；所以这里把布局算在 Python 端，前端只画 SVG + 少量原生 JS。
2. 布局是「放射状分层 + 力导向微调」：以度数最大的实体为圆心，按跳数一层层往外摆，
   每个节点的扇区按它的叶子数分配，所以同一篇文献抽出来的关系会聚在一起，
   不会像纯力导向那样把 15 个点甩到四个角、中间一片空白。
   同一个库每次画出来位置一样（固定随机种子），论文截图可复现。
3. 图里的线只画已经入库的关系边；虚线表示该边证据不算硬（置信度低于 0.75
   或含 L2 证据），一眼能看出哪条结论站得稳、哪条还虚。
4. 节点数上百时标签会糊成一团，所以只给度数靠前的节点常显标签，其余鼠标移上去才显示。
"""
from __future__ import annotations

import json
import math
import random
from collections import defaultdict

import cite

# 类型 -> (中文名, 颜色)。颜色按"物种/食源/威胁/措施"这些含义区分，不看图例也能猜个大概。
TYPE_STYLE = {
    "Species": ("物种", "#E8833A"),
    "FoodPlant": ("食源植物", "#6BA84F"),
    "HabitatPatch": ("生境斑块", "#4C7BE0"),
    "Location": ("地点", "#2F6F8F"),
    "Threat": ("威胁", "#C0392B"),
    "Measure": ("修复措施", "#2E7D6B"),
    "Indicator": ("监测指标", "#4AA3B8"),
}
DEFAULT_STYLE = ("其他", "#8A8A8A")


def _style(etype: str) -> tuple[str, str]:
    return TYPE_STYLE.get(etype, DEFAULT_STYLE)


# ---------------------------------------------------------------- 布局

# 同心环：一种颜色一圈，从里到外分开，互不混。
# 顺序按"离主角多远"排：主角 → 它待的地方 → 吃的东西 → 受的威胁 → 人的措施 → 怎么监测。
_LAYER_ORDER = ["Species", "Location", "HabitatPatch", "FoodPlant", "Threat", "Measure", "Indicator"]
_AX, _AY = 1.10, 0.86


def _layout_concentric(nodes: list[dict], width: float, height: float) -> dict:
    """同心环布局：每种类型独占一圈，同类的点均匀摆在这圈上。

    以后多出几类就多几圈，各归各圈，不会挤到别人地盘里。
    返回每圈半径和类型名位置，前端把圈画成虚线椭圆、名字写在圈上。
    """
    by: dict[str, list[dict]] = {}
    for nd in nodes:
        by.setdefault(nd.get("type") or "Other", []).append(nd)
    for t in by:
        by[t].sort(key=lambda x: -x["deg"])

    layers: list[list[str]] = [[t] for t in _LAYER_ORDER if t in by]
    known = set(_LAYER_ORDER)
    layers += [[t] for t in by if t not in known]
    if not layers:
        layers = [[t] for t in by]

    pos: dict[str, tuple[float, float]] = {}
    rings: list[float] = []
    labels: list[dict] = []
    prev_r = 0.0

    for li, types in enumerate(layers):
        k_all = sum(len(by[t]) for t in types)
        # 一圈上摆 k 个点，短轴方向也得留够间距，所以半径至少这么大；
        # 同时跟里面那圈保持固定间距，层与层才不会叠在一起
        need = k_all / (2 * math.pi * _AY) * 1.05
        r = max(prev_r + 0.95, need)
        rings.append(r)

        n_types = len(types)
        gap = 0.12 * n_types if n_types > 1 else 0.0
        usable = 2 * math.pi - gap
        start = -math.pi / 2
        for t in types:
            items = by[t]
            span = usable * len(items) / k_all
            if li == 0 and k_all == 1:
                # 正中间只有一个主角，就摆在圆心，别让它歪到一边
                pos[items[0]["id"]] = (0.0, 0.0)
                label, color = _style(t)
                labels.append({"type": t, "text": label, "n": 1, "color": color, "a": -math.pi / 2, "r": r})
                continue
            for i, nd in enumerate(items):
                a = start + span * (i + 0.5) / len(items)
                pos[nd["id"]] = (r * math.cos(a), r * math.sin(a))
            label, color = _style(t)
            # 一类一圈时名字摆在正上方，正好落在两个点中间，不压节点
            a_lbl = -math.pi / 2
            labels.append({"type": t, "text": label, "n": len(items), "color": color,
                           "a": a_lbl, "r": r})
            start += span + gap / max(len(types), 1)
        prev_r = r

    # 画布是横的：横向拉开、纵向压扁
    for k in list(pos):
        pos[k] = (pos[k][0] * _AX, pos[k][1] * _AY)
    rmax = rings[-1]
    pad_x, pad_top, pad_bottom = 52.0, 64.0, 104.0
    s = min((width - 2 * pad_x) / (2 * rmax * _AX),
            (height - pad_top - pad_bottom) / (2 * rmax * _AY))
    cx, cy = width / 2, pad_top + (height - pad_top - pad_bottom) / 2
    for nd in nodes:
        x, y = pos.get(nd["id"], (0.0, 0.0))
        nd["x"] = round(cx + x * s, 1)
        nd["y"] = round(cy + y * s, 1)

    ring_colors = [_style(lb["type"])[1] for lb in labels]
    out_rings = [{"rx": round(r * _AX * s, 1), "ry": round(r * _AY * s, 1), "color": ring_colors[i]}
                 for i, r in enumerate(rings)]
    out_labels = []
    for lb in labels:
        # 名字一律摆在圈的正上方（那一格永远是空的，节点都错开了半个步长），
        # 这样各层名字竖着排成一条，不会互相压
        out_labels.append({"text": lb["text"], "n": lb["n"], "color": lb["color"],
                           "x": round(cx, 1), "y": round(cy - lb["r"] * _AY * s - 10, 1)})
    return {"cx": round(cx, 1), "cy": round(cy, 1), "rings": out_rings, "labels": out_labels}


def _components(nodes: list[dict], edges: list[dict]) -> tuple[list[list[str]], dict]:
    """把图拆成连通分量，返回 (分量列表, 邻接表)。分量按大小排序，最大的在前。"""
    adj: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        adj[e["s"]].append(e["o"])
        adj[e["o"]].append(e["s"])
    seen: set[str] = set()
    comps: list[list[str]] = []
    for nd in nodes:
        start = nd["id"]
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    return comps, adj


def _radial(comp: list[str], adj: dict, deg: dict,
            rotation: float = 0.0) -> dict[str, tuple[float, float]]:
    """单个连通分量的放射布局：度数最大的点当圆心，按 BFS 跳数分层。"""
    root = max(comp, key=lambda k: (deg.get(k, 0), k))
    level = {root: 0}
    parent = {root: None}
    order = [root]
    for u in order:
        for v in adj[u]:
            if v not in level:
                level[v] = level[u] + 1
                parent[v] = u
                order.append(v)
    children: dict[str, list[str]] = defaultdict(list)
    for v, p in parent.items():
        if p is not None:
            children[p].append(v)
    for p in children:
        children[p].sort(key=lambda k: (-deg.get(k, 0), k))

    # 叶子权重：一个节点占的扇区大小跟它下面有多少个点成正比，避免大簇被挤成一条线
    weight: dict[str, float] = {}

    def calc(u: str) -> float:
        kids = children.get(u, [])
        weight[u] = 1.0 + sum(calc(c) for c in kids) if kids else 1.0
        return weight[u]

    calc(root)

    ang: dict[str, float] = {root: 0.0}
    span: dict[str, float] = {root: 2 * math.pi}

    stack = [(root, 0.0, 2 * math.pi)]
    while stack:
        u, a0, a1 = stack.pop()
        kids = children.get(u, [])
        if not kids:
            continue
        total = sum(weight[c] for c in kids) or 1.0
        cur = a0
        for c in kids:
            share = (a1 - a0) * weight[c] / total
            ang[c] = cur + share / 2
            span[c] = share
            stack.append((c, cur, cur + share))
            cur += share

    maxlv = max(level.values()) or 1
    pos: dict[str, tuple[float, float]] = {}
    cos_r, sin_r = math.cos(rotation), math.sin(rotation)
    for u in comp:
        lv = level[u]
        if lv == 0:
            pos[u] = (0.0, 0.0)
            continue
        r = (lv / maxlv) ** 0.85
        r = 0.34 + 0.66 * r
        x, y = math.cos(ang[u]) * r, math.sin(ang[u]) * r
        # 每个簇整体转一个角度，避免所有簇都横着排成一条线
        pos[u] = (x * cos_r - y * sin_r, x * sin_r + y * cos_r)
    return pos


def _place_circle(placed: list[tuple[float, float, float]], r: float) -> tuple[float, float]:
    """圆打包：给半径 r 的新圆找一个不压住已有圆的位置，从内往外螺旋试。"""
    r0 = placed[0][2] if placed else 0.0
    base = r0 + r
    for step in range(0, 40):
        ring = base + step * max(0.05, r * 0.5)
        for k in range(36):
            a = 2 * math.pi * k / 36 + step * 0.42
            cx, cy = math.cos(a) * ring, math.sin(a) * ring
            if all(math.hypot(cx - px, cy - py) >= (r + pr) * 1.03 for px, py, pr in placed):
                return cx, cy
    a = 2 * math.pi * len(placed) / 7
    return math.cos(a) * base * 2.0, math.sin(a) * base * 2.0


def _layout(nodes: list[dict], edges: list[dict], width: float = 1080, height: float = 940,
            seed: int = 20261210) -> list[dict]:
    """原地写入 x / y。返回按类型分的区块（没分区块时是空列表）。

    点不多、类型又齐的时候按类型分区放，同类固定在一块地盘里，一眼能看出
    这批知识里"物种-威胁-措施-地点"各占多少，不会像力导向那样混成一团。
    """
    n = len(nodes)
    if n == 0:
        return {}
    if n == 1:
        nodes[0]["x"], nodes[0]["y"] = width / 2, height / 2
        return {}
    kinds = {nd.get("type") for nd in nodes}
    if n <= 80 and len(kinds) >= 3:
        return _layout_concentric(nodes, width, height)

    deg: dict[str, int] = {}
    for e in edges:
        deg[e["s"]] = deg.get(e["s"], 0) + 1
        deg[e["o"]] = deg.get(e["o"], 0) + 1

    comps, adj = _components(nodes, edges)
    pos: dict[str, tuple[float, float]] = {}
    placed: list[tuple[float, float, float]] = []

    for i, comp in enumerate(comps):
        local = _radial(comp, adj, deg, rotation=i * 2.399)
        # 簇的大小跟它的节点数走：2 个点的簇就小，8 个点的簇就大，
        # 不这样缩放的话，所有簇都挤成半径 1 的小团，簇内两点直接叠在一起。
        k_s = 0.75 * math.sqrt(len(comp))
        lr = k_s
        if i == 0:
            cx, cy = 0.0, 0.0
        else:
            cx, cy = _place_circle(placed, lr + 0.34)
        placed.append((cx, cy, lr + 0.34))
        for u, (x, y) in local.items():
            pos[u] = (cx + x * k_s, cy + y * k_s)

    # 力导向微调：簇内弹簧 + 节点斥力 + 整体向心。
    # 向心力是关键——纯斥力会让几簇小图各占一角、中间一大片空白；
    # 加了向心，各簇会被压成一个致密的圆盘，边不重叠又挨得近。
    rnd = random.Random(seed)
    idx = list(pos)
    xs = [pos[u][0] for u in pos]
    ys = [pos[u][1] for u in pos]
    span_all = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    cx0 = (min(xs) + max(xs)) / 2
    cy0 = (min(ys) + max(ys)) / 2
    idx.sort(key=lambda u: -deg.get(u, 0))
    force: dict[str, list[float]] = {u: [0.0, 0.0] for u in pos}
    dense_graph = n <= 160
    k = 0.78 if dense_graph else 0.34
    iters = 130 if dense_graph else 40
    pull = 0.011 if dense_graph else 0.018
    for it in range(iters):
        for f in force.values():
            f[0] = f[1] = 0.0
        for i2, u in enumerate(idx):
            xu, yu = pos[u]
            for j in range(i2 + 1, len(idx)):
                v = idx[j]
                dx, dy = xu - pos[v][0], yu - pos[v][1]
                d2 = dx * dx + dy * dy
                if d2 < 1e-6:
                    dx, dy, d2 = rnd.uniform(-1, 1), rnd.uniform(-1, 1), 1e-3
                d = math.sqrt(d2)
                # 只在挨太近时排斥，远了不管，免得整图被斥力撑开
                if d > 2.20:
                    continue
                rep = min(k * k / max(d, 0.08), 0.30) * (1 - d / 2.20)
                force[u][0] += dx / d * rep; force[u][1] += dy / d * rep
                force[v][0] -= dx / d * rep; force[v][1] -= dy / d * rep
        for e in edges:
            if e["s"] not in pos or e["o"] not in pos:
                continue
            a, b = pos[e["s"]], pos[e["o"]]
            dx, dy = a[0] - b[0], a[1] - b[1]
            d = math.hypot(dx, dy) or 1e-3
            att = max(0.0, d - 1.62) * 0.30
            force[e["s"]][0] -= dx / d * att; force[e["s"]][1] -= dy / d * att
            force[e["o"]][0] += dx / d * att; force[e["o"]][1] += dy / d * att
        for u in idx:
            force[u][0] -= (pos[u][0] - cx0) * pull
            force[u][1] -= (pos[u][1] - cy0) * pull
        step_all = (0.011 * (1 - it / iters) + 0.0016)
        for u in idx:
            fx, fy = force[u]
            d = math.hypot(fx, fy) or 1e-9
            step = min(d, step_all)
            pos[u] = (pos[u][0] + fx / d * step, pos[u][1] + fy / d * step)
        for u in idx:
            fx, fy = force[u]
            d = math.hypot(fx, fy) or 1e-9
            step = min(d, step_all)
            pos[u] = (pos[u][0] + fx / d * step, pos[u][1] + fy / d * step)

    # 归一化：一单位 ≈ 一个节点的期望间距。点少时给 78px，点多时收紧到 38px，
    # 再受画布大小约束，取小者——这样 18 个点会聚成一块紧凑的网，不会被摊在画布上。
    # 底部多留 120px，因为图例浮在那儿，不留白就会把最下面一排节点压住。
    pad_x, pad_top, pad_bottom = 74.0, 52.0, 118.0
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    spanx = (maxx - minx) or 1.0
    spany = (maxy - miny) or 1.0
    s_fit = min((width - 2 * pad_x) / spanx, (height - pad_top - pad_bottom) / spany)
    if n <= 6:
        s_target = 210.0
    elif n <= 12:
        s_target = 165.0
    elif n <= 30:
        s_target = 135.0
    elif n <= 90:
        s_target = 72.0
    elif n <= 220:
        s_target = 50.0
    else:
        s_target = 38.0
    s = min(s_fit, s_target)

    midx = (minx + maxx) / 2
    midy = (miny + maxy) / 2
    cy_canvas = pad_top + (height - pad_top - pad_bottom) / 2
    for nd in nodes:
        x, y = pos.get(nd["id"], (0.0, 0.0))
        nd["x"] = round(width / 2 + (x - midx) * s, 1)
        nd["y"] = round(cy_canvas + (y - midy) * s, 1)
    return {}


# ---------------------------------------------------------------- 取数

def build_payload(store, seeds: list[str] | None = None, max_nodes: int = 900,
                  hops: int | None = None, include_pending: bool = True,
                  box_w: int = 1080, box_h: int = 940) -> dict:
    """从库里取出实体和关系边，整理成前端能直接画的 payload。

    seeds 传了就只画这些节点及其邻居（hops 控制几跳，默认 1 跳），
    用于「本次报告/本次提问用到了哪些图谱路径」。
    include_pending=True 时，还没采信的证据（待审 / 冲突）也画进图里，
    用灰色虚线表示——它们也是库里已经抽出来的知识，只是还没过人审。
    """
    accepted = store.list_edges()
    all_claims = store.list_claims()
    claims = {c["claim_id"]: c for c in all_claims}
    entities = {e["name"]: e for e in store.list_entities()}

    edges: list[dict] = []
    for e in accepted:
        edges.append({**e, "_status": "accepted"})
    if include_pending:
        # 待审/冲突的三元组：只补那些还没物化成边的，避免同一条关系画两遍
        seen = {(e["s_name"], e["rel"], e["o_name"]) for e in accepted}
        for c in all_claims:
            if c.get("review_status") not in ("pending", "conflict"):
                continue
            key = (c["s_name"], c["rel"], c["o_name"])
            if key in seen:
                continue
            seen.add(key)
            edges.append({"s_name": c["s_name"], "rel": c["rel"], "o_name": c["o_name"],
                          "confidence": c.get("confidence") or 0.0,
                          "claim_ids": [c["claim_id"]], "_status": "pending"})

    all_names = {e["s_name"] for e in edges} | {e["o_name"] for e in edges}
    if seeds:
        # 报告里写的是"廊道建设"这类措施名，图谱里可能叫"生态廊道"，
        # 所以除了精确匹配还要做一次包含匹配，否则小图会空。
        seed_set: set[str] = set()
        for sd in seeds:
            if sd in all_names:
                seed_set.add(sd)
                continue
            cands = [nm for nm in all_names if sd in nm or nm in sd]
            if cands:
                seed_set.add(max(cands, key=len))
        steps = 1 if hops is None else max(0, hops)
        for _ in range(steps):
            grow = set(seed_set)
            for e in edges:
                if e["s_name"] in seed_set or e["o_name"] in seed_set:
                    grow.add(e["s_name"]); grow.add(e["o_name"])
            seed_set = grow
        edges = [e for e in edges if e["s_name"] in seed_set and e["o_name"] in seed_set]
        all_names = seed_set

    deg: dict[str, int] = {}
    for e in edges:
        deg[e["s_name"]] = deg.get(e["s_name"], 0) + 1
        deg[e["o_name"]] = deg.get(e["o_name"], 0) + 1

    names: list[str] = []
    for e in edges:
        for nm in (e["s_name"], e["o_name"]):
            if nm not in names:
                names.append(nm)
    truncated = 0
    if len(names) > max_nodes:
        # 太大的库按度数截断，保证前端不卡；被砍掉的量会报给界面
        names.sort(key=lambda nm: -deg.get(nm, 0))
        truncated = len(names) - max_nodes
        names = names[:max_nodes]

    n = len(names)
    base_r = 11.0 if n <= 40 else (9.5 if n <= 120 else (6.4 if n <= 300 else 4.8))
    k_r = 3.8 if n <= 120 else (3.2 if n <= 300 else 2.0)

    max_deg = max(deg.values(), default=1) or 1
    label_cut = 0
    if n > 160:
        # 点太多时只让重要的节点常显名字，其余鼠标移上去再看
        sorted_deg = sorted(deg.values(), reverse=True)
        label_cut = sorted_deg[int(n * 0.45)] if sorted_deg else 0

    nodes = []
    for nm in names:
        ent = entities.get(nm) or {}
        etype = ent.get("type") or _guess_type(nm, edges)
        tlabel, color = _style(etype)
        d = deg.get(nm, 0)
        nodes.append({
            "id": nm, "label": nm, "type": etype, "tlabel": tlabel, "color": color,
            "deg": d, "r": round(base_r + k_r * math.sqrt(d), 1),
            "fs": round(10.8 + min(4.2, 1.7 * math.sqrt(d)), 1),
        })
    zones = _layout(nodes, [{"s": e["s_name"], "o": e["o_name"]} for e in edges], box_w, box_h)

    node_edges = []
    chunk_pool: dict[str, str] = {}
    lit_pool: dict[str, str] = {}
    cite_pool: dict[str, dict] = {}
    for e in edges:
        if e["s_name"] not in names or e["o_name"] not in names:
            continue
        ids = e.get("claim_ids") or []
        levels = [(claims.get(i) or {}).get("evidence_level") for i in ids]
        conf = float(e.get("confidence") or 0)
        quotes = [(claims.get(i) or {}).get("quote") or "" for i in ids]
        docs = {(claims.get(i) or {}).get("doc_id") or "" for i in ids}
        ev = []
        for cid in ids[:4]:
            c = claims.get(cid) or {}
            chid = c.get("chunk_id") or ""
            if chid and chid not in chunk_pool:
                chunk_pool[chid] = (store.get_chunk(chid) or {}).get("text") or ""
            did = c.get("doc_id") or ""
            if did and did not in lit_pool:
                lit_pool[did] = (store.get_literature(did) or {}).get("title") or ""
            if did and did not in cite_pool:
                cite_pool[did] = cite.doc_cite(store, did)
            ev.append({
                "q": (c.get("quote") or "")[:400],
                "cid": chid,
                "a": int(c.get("char_start") or -1),
                "b": int(c.get("char_end") or -1),
                "doc": (lit_pool.get(did) or "")[:90],
                "did": did,
                "page": c.get("page"),
                "lv": c.get("evidence_level") or "",
                "st": c.get("review_status") or "",
            })
        node_edges.append({
            "s": e["s_name"], "o": e["o_name"], "rel": e["rel"],
            "rel_label": _rel_label(e["rel"]), "conf": round(conf, 2),
            "claims": len(ids), "levels": levels,
            "docs": len([d for d in docs if d]),
            "pending": e.get("_status") == "pending",
            "dashed": conf < 0.75 or any(lv == "L2" for lv in levels),
            "quote": next((q for q in quotes if q), "")[:110],
            "ev": ev,
        })

    legend = [{"label": v[0], "color": v[1]} for k, v in TYPE_STYLE.items()
              if any(n["type"] == k for n in nodes)]
    return {
        "nodes": nodes, "edges": node_edges, "legend": legend, "zones": zones,
        "chunks": chunk_pool, "cites": cite_pool,
        "truncated": truncated, "box": {"w": int(box_w), "h": int(box_h)},
        "stats": {"nodes": len(nodes), "edges": len(node_edges),
                  "solid": sum(1 for e in node_edges if not e["dashed"] and not e["pending"]),
                  "dashed": sum(1 for e in node_edges if e["dashed"] and not e["pending"]),
                  "pending": sum(1 for e in node_edges if e["pending"]),
                  "isolated": sum(1 for n in nodes if n["deg"] == 0),
                  "truncated": truncated},
    }


def _guess_type(name: str, edges: list[dict]) -> str:
    """实体表里查不到类型时的兜底：按关系方向猜，宁可显示成"其他"也别崩。"""
    for e in edges:
        if e["s_name"] == name:
            return {"FEEDS_ON": "Species", "DISTRIBUTED_IN": "Species",
                    "THREATENS": "Threat", "MITIGATES": "Measure",
                    "RESTORES": "Measure", "REQUIRES": "Measure",
                    "INDICATES": "Indicator"}.get(e["rel"], "Measure")
        if e["o_name"] == name:
            return {"DISTRIBUTED_IN": "Location", "THREATENS": "Threat",
                    "MITIGATES": "Threat", "FEEDS_ON": "FoodPlant"}.get(e["rel"], "HabitatPatch")
    return "Other"


def _rel_label(rel: str) -> str:
    try:
        import ontology
        return ontology.REL_LABEL.get(rel, rel)
    except Exception:
        return rel


_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<style>
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         background:#fff; color:#26313d; }
  #wrap { position:relative; height:__HEIGHT__px; border:1px solid #e3e8ee;
          border-radius:10px; overflow:hidden; background:#fff; }
  #stage { width:100%; height:100%; cursor:grab; }
  #stage.dragging { cursor:grabbing; }
  .edge { stroke:#ccd5df; stroke-width:1.2; fill:none; }
  .ring { fill:none; stroke-width:1.4; stroke-dasharray:8 6; stroke-opacity:.5; }
  .ringlabel { font-size:10.5px; paint-order:stroke; stroke:#fff; stroke-width:3.2px; stroke-linejoin:round; }
  .edge.strong { stroke:#93a4b7; }
  .edge.dashed { stroke-dasharray:6 5; }
  .edge.pending { stroke:#ccd6e0; stroke-dasharray:3 4; }
  .edge.hot { stroke:#E8833A; stroke-width:2.6; opacity:1; }
  .edge.off { display:none; }
  .elabel { font-size:11.5px; fill:#7c8894; opacity:0; pointer-events:none; }
  .elabel.show { opacity:.92; }
  .elabel.off { display:none; }
  .node circle { stroke:#fff; stroke-width:2; cursor:pointer; }
  .node text { font-size:12px; fill:#33414f; text-anchor:middle; pointer-events:none;
               paint-order:stroke; stroke:#fff; stroke-width:3.5px; }
  .node.small text { font-size:10.5px; }
  .node.hidelbl text { opacity:0; }
  .node.hidelbl:hover text { opacity:1; }
  .node.dim { display:none; }
  .node.hot circle { stroke:#26313d; stroke-width:2.5; }
  .node.hit circle { animation:pulse 1.2s ease-out 3; }
  @keyframes pulse { 0%{stroke-width:2} 50%{stroke-width:6;stroke:#E8833A} 100%{stroke-width:2} }
  #bar { position:absolute; left:12px; top:12px; width:250px; }
  #q { width:100%; padding:7px 10px; border:1px solid #d6dee7; border-radius:8px;
       font-size:13px; outline:none; background:rgba(255,255,255,.96); }
  #q:focus { border-color:#8fa8c8; }
  #hits { margin-top:6px; background:rgba(255,255,255,.97); border:1px solid #e3e8ee;
          border-radius:8px; overflow:hidden; display:none; max-height:180px; overflow-y:auto; }
  #hits div { padding:6px 10px; font-size:12.5px; cursor:pointer; border-bottom:1px solid #f2f5f8; }
  #hits div:last-child { border-bottom:none; }
  #hits div:hover { background:#f3f7fb; }
  #hits div i { width:9px; height:9px; border-radius:50%; display:inline-block; margin-right:6px; }
  #meta { position:absolute; right:12px; bottom:12px; font-size:11.5px; color:#8a97a5;
          background:rgba(255,255,255,.9); padding:3px 8px; border-radius:7px; }
  #legend { position:absolute; left:12px; bottom:12px; background:rgba(255,255,255,.94);
            border:1px solid #e3e8ee; border-radius:10px; padding:9px 12px; font-size:12px;
            display:flex; flex-wrap:wrap; gap:5px 13px; max-width:62%; }
  #legend span { display:flex; align-items:center; gap:6px; }
  #legend i { width:11px; height:11px; border-radius:50%; display:inline-block; }
  #zoom { position:absolute; right:12px; top:12px; display:flex; flex-direction:column; gap:6px; }
  #zoom button { width:32px; height:32px; border-radius:8px; border:1px solid #d6dee7;
                 background:#fff; font-size:15px; cursor:pointer; color:#3d4c5c; }
  #zoom button:hover { background:#f3f7fb; }
  #zoom button.on { background:#e8f2ff; border-color:#8fbdea; color:#1f5fa8; }
  #panel { position:absolute; right:12px; top:56px; width:320px; max-height:76%;
           overflow:auto; background:rgba(255,255,255,.97); border:1px solid #e3e8ee;
           border-radius:10px; padding:12px; font-size:12.5px; display:none; line-height:1.55; }
  #panel h3 { margin:0 0 8px; font-size:14px; }
  #panel .tag { display:inline-block; padding:1px 7px; border-radius:8px; background:#f0f4f8;
                color:#4a5a6a; margin-left:6px; font-size:11px; }
  #panel .rel { margin:6px 0; padding-left:8px; border-left:2px solid #e3e8ee; }
  #panel .q { color:#6b7885; font-size:11.5px; }
  #panel .evbtn { display:inline-block; margin-top:4px; font-size:11.5px; color:#2b6cb0; cursor:pointer; }
  #panel .evbtn:hover { text-decoration:underline; }
  #panel .ev1 { margin:6px 0; }
  #panel .evmeta { font-size:11px; color:#8a97a5; margin-bottom:3px; }
  #panel .evsrc { font-size:11px; color:#5f6d7c; margin-bottom:2px; }
  #panel .evsrc a { color:#2f6fb3; text-decoration:none; }
  #panel .evtext { max-height:180px; overflow:auto; background:#fbfcfd; border:1px solid #e8edf2;
                   border-radius:7px; padding:7px 9px; font-size:11.8px; line-height:1.75;
                   white-space:pre-wrap; }
  #panel .evtext mark { background:#FFE066; padding:0 1px; }
  #panel .close { float:right; cursor:pointer; color:#8a97a5; }
  #panel .allbtn { display:inline-block; margin:2px 0 8px; padding:3px 10px; border:1px solid #d7dfe7;
                   border-radius:14px; font-size:12px; color:#4a5a6a; background:#f7fafc; cursor:pointer; }
  #panel .allbtn:hover { background:#eef4f9; }
  #empty { position:absolute; inset:0; display:flex; align-items:center; justify-content:center;
           color:#8a97a5; font-size:14px; text-align:center; }
</style></head>
<body><div id="wrap">
  <svg id="stage" viewBox="0 0 __W__ __H__" preserveAspectRatio="xMidYMid meet">
    <g id="viewport">
      <g id="zones"></g><g id="edges"></g><g id="elabels"></g><g id="nodes"></g>
    </g>
  </svg>
  <div id="bar">
    <input id="q" placeholder="搜实体名，回车跳过去（例：霸王岭）">
    <div id="hits"></div>
  </div>
  <div id="legend">__LEGEND__</div>
  <div id="zoom"><button id="zin">+</button><button id="zout">−</button><button id="zreset">⤢</button><button id="ztxt" title="显示/隐藏关系名">Aa</button><button id="zundo" title="恢复原来的样子（拖乱的点和缩放都复原）">↺</button></div>
  <div id="meta">__META__</div>
  <div id="panel"></div>
  <div id="empty" style="display:none">这个库还没有入库的关系边。<br>先去「文献管理」跑一遍流水线，再回来看图。</div>
</div>
<script>
const DATA = __PAYLOAD__;
const W = __W__, H = __H__;
const svg = document.getElementById('stage'), vp = document.getElementById('viewport');
const gEdges = document.getElementById('edges'), gLabels = document.getElementById('elabels');
const gNodes = document.getElementById('nodes'), panel = document.getElementById('panel');
const gZones = document.getElementById('zones');
const NS = 'http://www.w3.org/2000/svg';
let scale = 1, tx = 0, ty = 0, savedView = null;
const nodes = {}, nodeEls = {}, adj = {};
DATA.nodes.forEach(n => { nodes[n.id] = n; adj[n.id] = []; n._x0 = n.x; n._y0 = n.y; });
DATA.edges.forEach(e => {
  (adj[e.s] = adj[e.s] || []).push(e); (adj[e.o] = adj[e.o] || []).push(e);
});
function el(tag, attrs, parent) {
  const x = document.createElementNS(NS, tag);
  for (const k in attrs) x.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(x);
  return x;
}
let lblOn = DATA.edges.length <= 8;
// 同心环：一层一圈，从里到外分开；类型名写在各自那段弧的中间
const ZN = DATA.zones || {};
(ZN.rings || []).forEach(rg => {
  el('ellipse', {cx:ZN.cx, cy:ZN.cy, rx:rg.rx, ry:rg.ry, class:'ring', stroke:rg.color}, gZones);
});
(ZN.labels || []).forEach(lb => {
  const t = el('text', {x:lb.x, y:lb.y, class:'ringlabel', 'text-anchor':'middle',
                        fill:lb.color}, gZones);
  t.textContent = lb.text + '　' + lb.n;
});
DATA.edges.forEach((e, i) => {
  const a = nodes[e.s], b = nodes[e.o];
  if (!a || !b) return;
  const cls = e.pending ? 'edge pending' : ('edge' + (e.dashed ? ' dashed' : ' strong'));
  const p = el('line', {x1:a.x, y1:a.y, x2:b.x, y2:b.y, class:cls}, gEdges);
  p.style.strokeWidth = (0.9 + Math.min(e.claims, 4) * 0.55).toFixed(1);
  // 边标签沿法线偏 9px，免得跟节点名字叠在一起
  const mx = (a.x+b.x)/2, my = (a.y+b.y)/2;
  const len = Math.hypot(b.x-a.x, b.y-a.y) || 1;
  const ox = -(b.y-a.y)/len*9, oy = (b.x-a.x)/len*9;
  const t = el('text', {x:mx + ox, y:my + oy - 2, class:'elabel'}, gLabels);
  t.textContent = e.rel_label;
  if (lblOn) t.classList.add('show');
  e._el = p; e._t = t;
});
const dense = DATA.nodes.length > 160;
const ZC = DATA.zones || {};
DATA.nodes.forEach(n => {
  const cls = 'node' + (dense && n.deg < __CUT__ ? ' hidelbl' : '') + (n.label.length > 8 ? ' small' : '');
  const g = el('g', {class:cls, 'data-id':n.id}, gNodes);
  const c = el('circle', {r:n.r, fill:n.color}, g);
  const t = el('text', {y:n.r + 13}, g);
  t.textContent = n.label.length > 11 ? n.label.slice(0, 10) + '…' : n.label;
  el('title', {}, g).textContent = n.label;
  t.style.fontSize = (n.fs || 12) + 'px';
  nodeEls[n.id] = g;
  g.setAttribute('transform', `translate(${n.x} ${n.y})`);
  g.addEventListener('click', ev => { ev.stopPropagation(); focusNode(n.id); });
  g.addEventListener('mouseenter', () => {
    (adj[n.id] || []).forEach(e => e._t.classList.add('show'));
    c.setAttribute('r', n.r + 2);
  });
  g.addEventListener('mouseleave', () => {
    (adj[n.id] || []).forEach(e => { if (!lblOn) e._t.classList.remove('show'); });
    c.setAttribute('r', n.r);
  });
});
function apply() { vp.setAttribute('transform', `translate(${tx} ${ty}) scale(${scale})`); }
function zoomAt(cx, cy, factor) {
  const ns = Math.min(4.0, Math.max(0.3, scale * factor));
  tx = cx - (cx - tx) * (ns / scale); ty = cy - (cy - ty) * (ns / scale);
  scale = ns; apply();
}
svg.addEventListener('wheel', e => {
  e.preventDefault();
  const r = svg.getBoundingClientRect();
  zoomAt((e.clientX - r.left) / r.width * W, (e.clientY - r.top) / r.height * H,
         e.deltaY < 0 ? 1.12 : 0.89);
}, {passive:false});
document.getElementById('zin').onclick = () => zoomAt(W/2, H/2, 1.2);
document.getElementById('zout').onclick = () => zoomAt(W/2, H/2, 0.83);
document.getElementById('zreset').onclick = () => { clearFocus(); savedView = null; scale = 1; tx = 0; ty = 0; apply(); };
document.getElementById('ztxt').onclick = () => {
  lblOn = !lblOn;
  document.getElementById('ztxt').classList.toggle('on', lblOn);
  DATA.edges.forEach(e => e._t.classList.toggle('show', lblOn));
};
// 一键复原：把拖乱的节点放回原位、缩放平移归零、关系名回到默认
function resetAll() {
  DATA.nodes.forEach(n => {
    n.x = n._x0; n.y = n._y0;
    const g = nodeEls[n.id];
    if (g) g.setAttribute('transform', `translate(${n.x} ${n.y})`);
  });
  DATA.edges.forEach(ed => { if (ed._el) redraw(ed); });
  if (typeof clearFocus === 'function') clearFocus();
  savedView = null;
  scale = 1; tx = 0; ty = 0; apply();
  lblOn = DATA.edges.length <= 8;
  document.getElementById('ztxt').classList.toggle('on', lblOn);
  DATA.edges.forEach(e => e._t.classList.toggle('show', lblOn));
}
document.getElementById('zundo').onclick = () => resetAll();

let drag = null;
svg.addEventListener('mousedown', e => {
  const r = svg.getBoundingClientRect();
  const gx = (e.clientX - r.left) / r.width * W, gy = (e.clientY - r.top) / r.height * H;
  const t = e.target.closest ? e.target.closest('.node') : null;
  if (t && t.dataset.id) {
    drag = {mode:'node', id:t.dataset.id, ox:gx, oy:gy, nx:nodes[t.dataset.id].x, ny:nodes[t.dataset.id].y};
  } else {
    drag = {mode:'pan', ox:gx, oy:gy, tx:tx, ty:ty};
    svg.classList.add('dragging');
  }
});
window.addEventListener('mousemove', e => {
  if (!drag) return;
  const r = svg.getBoundingClientRect();
  const gx = (e.clientX - r.left) / r.width * W, gy = (e.clientY - r.top) / r.height * H;
  if (drag.mode === 'pan') { tx = drag.tx + (gx - drag.ox); ty = drag.ty + (gy - drag.oy); apply(); return; }
  const n = nodes[drag.id];
  n.x = drag.nx + (gx - drag.ox); n.y = drag.ny + (gy - drag.oy);
  nodeEls[n.id].setAttribute('transform', `translate(${n.x} ${n.y})`);
  DATA.edges.forEach(ed => { if (ed.s === n.id || ed.o === n.id) redraw(ed); });
});
window.addEventListener('mouseup', () => { drag = null; svg.classList.remove('dragging'); });
function redraw(ed) {
  const a = nodes[ed.s], b = nodes[ed.o];
  ed._el.setAttribute('x1', a.x); ed._el.setAttribute('y1', a.y);
  ed._el.setAttribute('x2', b.x); ed._el.setAttribute('y2', b.y);
  const mx = (a.x+b.x)/2, my = (a.y+b.y)/2;
  const len = Math.hypot(b.x-a.x, b.y-a.y) || 1;
  ed._t.setAttribute('x', mx - (b.y-a.y)/len*9);
  ed._t.setAttribute('y', my + (b.x-a.x)/len*9 - 2);
}
function clearFocus() {
  DATA.nodes.forEach(n => nodeEls[n.id].classList.remove('dim','hot','hit'));
  DATA.edges.forEach(e => { e._el.classList.remove('hot','off'); e._t.classList.remove('off'); e._t.classList.toggle('show', lblOn); });
  panel.style.display = 'none';
  panel.style.top = '56px';
  curAdj = [];
  restoreView();
}
let curAdj = [];
// 点节点时右侧要弹面板，先把图往左缩一点让出地方，关掉再还原
function saveView() { if (!savedView) savedView = {scale: scale, tx: tx, ty: ty}; }
function restoreView() {
  if (!savedView) return;
  scale = savedView.scale; tx = savedView.tx; ty = savedView.ty;
  savedView = null; apply();
}
function esc(s) { return String(s == null ? '' : s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function evHtml(ev) {
  const t = (DATA.chunks || {})[ev.cid] || '';
  const c = (DATA.cites || {})[ev.did] || {};
  const q = ev.q || '';
  let body;
  if (!t) {
    body = '<i>这篇没存原文，只能看抽出来的这句：</i><br>' + esc(q);
  } else {
    let a = ev.a, b = ev.b, ok = (a >= 0 && b > a && b <= t.length && t.slice(a, b).trim() === q.trim());
    if (!ok && q) { const k = t.indexOf(q); if (k >= 0) { a = k; b = k + q.length; ok = true; } }
    body = ok ? esc(t.slice(0, a)) + '<mark>' + esc(t.slice(a, b)) + '</mark>' + esc(t.slice(b)) : esc(t);
  }
  const who = [c.authors, c.venue ? '《' + c.venue + '》' : '', c.year ? String(c.year) : ''].filter(Boolean);
  let head = '<div class="evmeta">' + esc(ev.doc || '未知文献') +
    (ev.page ? '　第 ' + ev.page + ' 页' : '') +
    (ev.lv ? '　<span class="tag">' + esc(ev.lv) + '</span>' : '') + '</div>';
  if (who.length) head += '<div class="evsrc">' + esc(who.join('　·　')) + '</div>';
  if (c.doi) head += '<div class="evsrc">原文：<a href="https://doi.org/' + esc(c.doi) +
    '" target="_blank" rel="noopener">doi.org/' + esc(c.doi) + '</a></div>';
  return '<div class="ev1">' + head + '<div class="evtext">' + body + '</div></div>';
}
function toggleEv(i) {
  const e = curAdj[i]; if (!e) return;
  const box = document.getElementById('evw_' + i); if (!box) return;
  if (box.dataset.on === '1') { box.style.display = 'none'; box.dataset.on = '0'; return; }
  if (box.dataset.built !== '1') { box.innerHTML = (e.ev || []).map(evHtml).join(''); box.dataset.built = '1'; }
  box.style.display = 'block'; box.dataset.on = '1';
}
function focusNode(id) {
  clearFocus();
  nodeEls[id].classList.add('hot');
  const neigh = new Set([id]);
  DATA.edges.forEach(e => {
    if (e.s === id || e.o === id) { e._el.classList.add('hot'); e._t.classList.add('show'); neigh.add(e.s); neigh.add(e.o); }
    else { e._el.classList.add('off'); e._t.classList.add('off'); }
  });
  // 跟它没关系的点、线、关系名全部收起来，只留这一块
  DATA.nodes.forEach(n => { if (!neigh.has(n.id)) nodeEls[n.id].classList.add('dim'); });
  const n = nodes[id];
  curAdj = adj[id] || [];
  const rows = curAdj.map((e, i) => {
    const other = e.s === id ? e.o : e.s;
    const arrow = e.s === id ? '→' : '←';
    const hasEv = e.ev && e.ev.length;
    return `<div class="rel"><b>${arrow} ${e.rel_label} ${other}</b>
      <span class="tag">置信度 ${e.conf}</span><span class="tag">${e.claims} 条证据</span>
      ${e.docs ? `<span class="tag">${e.docs} 篇文献</span>` : ''}
      ${e.pending ? '<span class="tag" style="background:#fdf3e6;color:#b8721f">待审，未采信</span>' : ''}
      ${e.dashed && !e.pending ? '<span class="tag">证据偏弱</span>' : ''}
      ${e.quote ? `<div class="q">「${e.quote}」</div>` : ''}
      ${hasEv ? `<div class="evbtn" onclick="event.stopPropagation();toggleEv(${i})">看原文（${e.ev.length} 条证据）▾</div>
      <div id="evw_${i}" style="display:none"></div>` : ''}</div>`;
  }).join('');
  panel.innerHTML = `<span class="close" onclick="clearFocus()">✕</span>
    <h3>${n.label}<span class="tag" style="background:${n.color}22;color:${n.color}">${n.tlabel}</span></h3>
    ${rows ? `图谱里与它有 ${adj[id].length} 条关系` : '孤立节点：还没有采信的关系连到它'}
    <div class="allbtn" onclick="clearFocus()">↩ 看完整张图</div>
    ${rows}`;
  panel.style.display = 'block';
  // 面板从右边出来，把图缩一点、往左挪，别压在图上面
  saveView();
  const cw = (svg.getBoundingClientRect().width) || W;
  const pu = Math.min(0.44, 320 / cw) * W;
  // 只按这一小块自身的范围来摆，剩几个点就放大到正好塞满左边
  let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
  neigh.forEach(k => {
    const m = nodes[k]; if (!m) return;
    x0 = Math.min(x0, m.x); x1 = Math.max(x1, m.x);
    y0 = Math.min(y0, m.y); y1 = Math.max(y1, m.y);
  });
  const bw = Math.max(60, (x1 - x0) + 120), bh = Math.max(60, (y1 - y0) + 100);
  const availW = Math.max(200, W - pu - 20), availH = Math.max(200, H - 20);
  const s2 = Math.max(0.4, Math.min(1.25, Math.min(availW / bw, availH / bh)));
  const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
  scale = s2;
  tx = availW / 2 + 10 - mx * s2;
  ty = H / 2 - my * s2;
  apply();
  // 面板高度跟着点的那个节点走，滚到图中间点也不会看不见它
  const wr = document.getElementById('wrap').getBoundingClientRect();
  const nr = nodeEls[id].getBoundingClientRect();
  let top = Math.round(nr.top - wr.top - 46);
  const wrapH = wr.height || H;
  top = Math.max(56, Math.min(top, Math.max(56, wrapH - 330)));
  panel.style.top = top + 'px';
}
// 搜索：列出所有包含关键字的实体，点一条就跳过去
const q = document.getElementById('q'), hits = document.getElementById('hits');
function search(kw) {
  kw = (kw || '').trim();
  hits.innerHTML = ''; hits.style.display = 'none';
  if (!kw) return;
  const exact = DATA.nodes.filter(n => n.label === kw);
  const part = DATA.nodes.filter(n => n.label !== kw && n.label.includes(kw));
  const list = exact.concat(part).slice(0, 10);
  if (!list.length) { hits.innerHTML = '<div style="color:#8a97a5">没有叫「' + kw + '」的实体</div>'; hits.style.display = 'block'; return; }
  list.forEach(n => {
    const d = document.createElement('div');
    d.innerHTML = `<i style="background:${n.color}"></i>${n.label}` +
      `<span style="float:right;color:#9aa7b4">${n.tlabel}·${n.deg}条</span>`;
    d.onclick = () => { jump(n.id); hits.style.display = 'none'; };
    hits.appendChild(d);
  });
  hits.style.display = 'block';
  if (list.length === 1) jump(list[0].id);
}
function jump(id) {
  const hit = nodes[id];
  scale = Math.min(2.4, Math.max(scale, 1.5));
  tx = W/2 - hit.x * scale; ty = H/2 - hit.y * scale; apply();
  focusNode(id);
  nodeEls[id].classList.remove('hit');
  void nodeEls[id].offsetWidth;
  nodeEls[id].classList.add('hit');
  q.value = id;
}
q.addEventListener('input', () => search(q.value));
q.addEventListener('keydown', ev => {
  if (ev.key === 'Enter') { ev.preventDefault(); search(q.value); }
  if (ev.key === 'Escape') { hits.style.display = 'none'; }
});
svg.addEventListener('click', () => { clearFocus(); hits.style.display = 'none'; });
if (!DATA.nodes.length) { document.getElementById('empty').style.display = 'flex'; }
</script></body></html>"""


def render_html(payload: dict, height: int = 780) -> str:
    legend = "".join(
        f'<span><i style="background:{x["color"]}"></i>{x["label"]}</span>' for x in payload["legend"])
    legend += ('<span><i style="background:#93a4b7"></i>实线＝硬证据</span>'
               '<span><i style="background:#b9c3cf;border-radius:0;height:2px"></i>虚线＝证据偏弱</span>')
    s = payload.get("stats", {})
    meta = f'{s.get("nodes", 0)} 实体 / {s.get("edges", 0)} 关系'
    if s.get("pending"):
        meta += f'（其中 {s["pending"]} 条待审未采信）'
    if payload.get("truncated"):
        meta += f'　还有 {payload["truncated"]} 个低连接实体未画'
    if s.get("pending"):
        legend += ('<span><i style="background:#ccd6e0;border-radius:0;height:2px"></i>'
                   '灰虚线＝待审未采信</span>')
    degs = sorted([n["deg"] for n in payload["nodes"]], reverse=True)
    cut = degs[int(len(degs) * 0.55)] if degs else 0
    box = payload.get("box") or {"w": 1080, "h": 760}
    return (_HTML
            .replace("__HEIGHT__", str(height))
            .replace("__W__", str(box["w"])).replace("__H__", str(box["h"]))
            .replace("__CUT__", str(cut))
            .replace("__LEGEND__", legend)
            .replace("__META__", meta)
            .replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False)))
