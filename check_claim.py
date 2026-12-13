"""两个检验，只读，不改图谱数据。

检验一（验一句话）：原句在不在、意思改没改、强度够不够、名字是不是同一个、
是不是这块地的、有没有相反文献。
检验二（验整张图）：独木支撑、说法相反、拿别处证据、话比证据满、接不上。

所有结论都能顺回「第几页、第几个字」，页面上一键看原文。
"""
from __future__ import annotations

import difflib
import re

import ontology
import verify

LOCAL_WORDS = ("霸王岭", "东崩岭", "斧头岭", "雅加大岭", "海南热带雨林国家公园", "白沙", "昌江")
# 明确说了"别的地方"，这才是真的外推
OTHER_WORDS = ("云南", "广西", "贵州", "四川", "西藏", "广东", "福建", "台湾",
               "泰国", "老挝", "越南", "缅甸", "柬埔寨", "印度", "孟加拉",
               "马来西亚", "印度尼西亚", "苏门答腊", "婆罗洲",
               "五指山", "尖峰岭", "吊罗山", "黎母山", "鹦哥岭", "三亚", "陵水",
               "乐东", "琼中", "保亭", "万宁", "儋州", "文昌", "澄迈", "定安")
# 效果类动词：没提地点又说"提高了/降低了"，搬不搬得动要人判断
PROCESS = ("恢复", "提高", "增加", "降低", "减少", "改善", "促进", "效果", "显著",
           "curb", "increase", "decrease", "improve", "reduce", "restore", "recover", "effect")
GIBBON_WORDS = ("海南长臂猿", "长臂猿", "Nomascus", "hainanus", "gibbon")

# 原文里表示"只是提议/不确定"的词
WEAK = ("建议", "可考虑", "可以考虑", "应当", "宜", "可能", "或许", "大概", "似乎",
        "推测", "有望", "may", "might", "should", "recommend", "suggest", "could")
# 原文里表示"做过并有效果"的词
STRONG = ("导致", "使", "显著", "提高", "增加", "降低", "减少", "促进", "改善",
          "cause", "lead to", "increase", "decrease", "improve", "reduce", "significantly")


def _chunk_text(store, claim: dict) -> tuple[str, str]:
    ch = store.get_chunk(claim.get("chunk_id") or "") or {}
    text = ch.get("text") or ""
    if text:
        return text, "本条所在分段"
    doc_id = claim.get("doc_id") or ""
    if not doc_id:
        return "", ""
    chunks = store.list_chunks(doc_id) or []
    page = claim.get("page")
    if page is not None:
        hit = "\n".join(c.get("text") or "" for c in chunks if c.get("page") == page)
        if hit.strip():
            return hit, f"第 {page} 页全页"
    allt = "\n".join(c.get("text") or "" for c in chunks)
    return (allt, "全文") if allt.strip() else ("", "")


def _span(store, claim: dict) -> dict:
    """原句在原文里的位置。优先用库里存的字符区间，没有就现场找。"""
    text, where = _chunk_text(store, claim)
    quote = (claim.get("quote") or "").strip()
    if not text:
        return {"ok": None, "text": "", "where": "", "start": -1, "end": -1,
                "note": "库里没存这篇的原文，无法核对"}
    ok, s, e = verify.check_quote_in_chunk(quote, text)
    if ok:
        return {"ok": True, "text": text, "where": where, "start": s, "end": e,
                "note": f"逐字一致（{where}）"}
    return {"ok": False, "text": text, "where": where, "start": -1, "end": -1,
            "note": f"原文里找不到这句（{where}）"}


def _strength(quote: str, level: str) -> dict:
    q = (quote or "").lower()
    weak = [w for w in WEAK if w in q]
    strong = [w for w in STRONG if w in q]
    if weak and not strong:
        orig, note = 1, f"原文是提议/推测（出现“{weak[0]}”）"
    elif strong:
        orig, note = 3, f"原文是效果陈述（出现“{strong[0]}”）"
    else:
        orig, note = 2, "原文是中性陈述"
    bad = bool(weak) and level == "L1"
    return {"orig": orig, "note": note, "weak": weak, "strong": strong,
            "ok": not bad,
            "flag": "原文只是推测，却被标成强证据" if bad else ""}


def _names(store, claim: dict) -> list[dict]:
    """本库里和主语/宾语写法相近的其他名字。"""
    pool: dict[str, int] = {}
    for c in store.list_claims():
        for k in ("s_name", "o_name"):
            n = (c.get(k) or "").strip()
            if n:
                pool[n] = pool.get(n, 0) + 1
    out = []
    for target in (claim.get("s_name"), claim.get("o_name")):
        t = (target or "").strip()
        if not t:
            continue
        for name, cnt in pool.items():
            if name == t:
                continue
            r = difflib.SequenceMatcher(None, t, name).ratio()
            if 0.55 <= r < 1.0:
                out.append({"target": t, "name": name, "score": round(r, 2), "count": cnt})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:4]


def _place(store, claim: dict) -> dict:
    """这条结论能不能用在霸王岭。四档，别把「没提地点」当成「别的地方」。"""
    lit = store.get_literature(claim.get("doc_id") or "") or {}
    blob = f"{claim.get('s_name')} {claim.get('o_name')} {claim.get('quote')} {lit.get('title')}"
    low = blob.lower()
    gibbon = any(w.lower() in low for w in GIBBON_WORDS)
    local = any(w in blob for w in LOCAL_WORDS)
    other = [w for w in OTHER_WORDS if w in blob]
    proc = any(w in low for w in PROCESS)

    if not gibbon:
        return {"level": 3, "ok": False, "kind": "other_obj",
                "note": "对象不是海南长臂猿，这条未必能用到长臂猿身上"}
    if local:
        tail = f"（文中也提到{'、'.join(other[:2])}）" if other else ""
        return {"level": 0, "ok": True, "kind": "local",
                "note": f"海南长臂猿，霸王岭/同林型{tail}"}
    if other:
        return {"level": 2, "ok": False, "kind": "elsewhere",
                "note": f"说的是{'、'.join(other[:2])}，搬到霸王岭算外推"}
    if proc:
        return {"level": 1, "ok": False, "kind": "noplace_effect",
                "note": "没提地点，而且是效果类说法，能不能搬到霸王岭要你判断"}
    return {"level": 1, "ok": True, "kind": "noplace_general",
            "note": "没提地点，属于物种通性描述，霸王岭也适用"}


def _conflicts(store, claim: dict) -> list[dict]:
    out = []
    for c in store.list_claims():
        if c.get("claim_id") == claim.get("claim_id"):
            continue
        if (c.get("s_name") == claim.get("s_name") and c.get("rel") == claim.get("rel")
                and c.get("o_name") != claim.get("o_name")):
            out.append({"o": c.get("o_name"), "quote": c.get("quote"),
                        "doc_id": c.get("doc_id"), "status": c.get("review_status")})
    return out[:4]


def check_claim(store, claim: dict, llm=None, cache: dict | None = None) -> dict:
    span = _span(store, claim)
    level = claim.get("evidence_level") or ""
    strength = _strength(claim.get("quote") or "", level)
    names = _names(store, claim)
    place = _place(store, claim)
    conflicts = _conflicts(store, claim)

    nli = None
    nli_note = ""
    if llm is not None and span["ok"]:
        hyp = (f"{claim.get('s_name')} "
               f"{ontology.REL_LABEL.get(claim.get('rel'), claim.get('rel'))} "
               f"{claim.get('o_name')}")
        key = claim.get("claim_id") or ""
        if cache is not None and key in cache:
            nli = cache[key]
        else:
            try:
                nli = llm.judge_nli(claim.get("quote") or "", hyp)
            except Exception:
                nli = None
            if cache is not None and key:
                cache[key] = nli
        nli_note = {"entail": "原文支持这个断言",
                    "contradict": "原文说的相反",
                    "neutral": "原文既没说支持，也没说相反"}.get(nli or "", "")

    reasons, verdict = [], "可入库"
    if span["ok"] is False:
        verdict = "打回"
        reasons.append(span["note"])
    if nli == "contradict":
        verdict = "打回"
        reasons.append("模型判断：原文与断言相反")
    if place["level"] == 2 or (place["level"] == 1 and not place["ok"]):
        # 真的说了别处 → 外推；没提地点但属于效果类说法 → 也降一档
        verdict = "参考" if verdict == "可入库" else verdict
        reasons.append(place["note"])
    if strength["flag"]:
        verdict = "参考" if verdict == "可入库" else verdict
        reasons.append(strength["flag"])
    if nli == "neutral" and verdict == "可入库":
        verdict = "待人工"
        reasons.append("原文没有明确支持，也没有明确反对，需你自己读一遍")
    if span["ok"] is None:
        verdict = "待人工"
        reasons.append("没存原文，无法核对")

    return {
        "span": span, "strength": strength, "names": names, "place": place,
        "conflicts": conflicts, "nli": nli, "nli_note": nli_note,
        "verdict": verdict, "reasons": reasons,
    }


# ------------------------------------------------------------ 检验二：整张图
def check_graph(store) -> dict:
    claims = store.list_claims()
    by_id = {c["claim_id"]: c for c in claims}
    edges = store.list_edges()

    thin, empty_claim, lonely, cross, overclaim = [], [], [], [], []

    for e in edges:
        ids = e.get("claim_ids") or []
        if isinstance(ids, str):
            try:
                import json
                ids = json.loads(ids)
            except Exception:
                ids = []
        if not ids:
            empty_claim.append(e)
        elif len(ids) == 1:
            thin.append(e)
        levels = {(by_id.get(i) or {}).get("evidence_level") for i in ids}
        if levels and "L1" not in levels and float(e.get("confidence") or 0) >= 0.7:
            overclaim.append(e)

    used = set()
    for e in edges:
        ids = e.get("claim_ids") or []
        if isinstance(ids, str):
            try:
                import json
                ids = json.loads(ids)
            except Exception:
                ids = []
        used.update(ids)
    for c in claims:
        if c.get("review_status") in ("expert_approved",) and c["claim_id"] not in used:
            lonely.append(c)

    groups: dict[tuple, list] = {}
    for e in edges:
        groups.setdefault((e.get("s_name"), e.get("rel")), []).append(e)
    for (s, rel), es in groups.items():
        objs = {e.get("o_name") for e in es}
        if len(objs) > 1:
            cross.append({"subject": s, "rel": rel, "objects": sorted(objs)})

    total = len(edges)
    passed = total - len(set(id(x) for x in thin + empty_claim + overclaim))
    return {
        "edges": total, "claims": len(claims),
        "thin": thin[:20], "empty_claim": empty_claim[:20], "lonely": lonely[:20],
        "cross": cross[:10], "overclaim": overclaim[:20],
        "passed": max(passed, 0),
    }


def quote_html(span: dict, height: int = 300) -> str:
    """把原句涂黄、自动滚到眼前的一小段页面。"""
    import html as _h
    text = span.get("text") or ""
    if not text:
        return ""
    s, e = span.get("start", -1), span.get("end", -1)
    if s is None or s < 0 or e is None or e <= s:
        body = _h.escape(text)
        mark = ""
    else:
        body = (_h.escape(text[:s])
                + f'<mark id="hit" style="background:#FFE066;padding:1px 2px">'
                + _h.escape(text[s:e])
                + '</mark>'
                + _h.escape(text[e:]))
        mark = "hit"
    script = (f"<script>var h=document.getElementById('{mark}');"
              f"if(h){{h.scrollIntoView({{block:'center'}});}}</script>") if mark else ""
    return (
        '<div style="font-family:system-ui,Microsoft YaHei,sans-serif;font-size:14px;'
        'line-height:1.9;white-space:pre-wrap;height:100%;overflow:auto;padding:8px 10px;'
        'border:1px solid #E9ECEF;border-radius:8px;background:#FCFCFD">'
        + body + "</div>" + script
    )
