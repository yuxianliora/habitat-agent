"""图谱问答：用大白话提问，先从图谱里捞出相关那块子图，再让模型只按这块子图回答。

两条路：
1. 接了模型（LLM_MODE=openai）：检索 → 拼事实清单 → 1 次调用 → 结构化回答（结论 + 引用编号 + 缺口）。
2. 没接模型（mock）：只做检索，把命中的关系逐条列出来，并明说"现在是规则模式，没调模型"。

为什么要先检索再问：图谱里可能有上千条边，全塞进 prompt 既贵又容易让模型串台。
这里按"问题里提到的实体 + 关系意图"捞 1~2 跳的邻域，通常 10~40 条边，够回答问题，也便宜。
"""
from __future__ import annotations

import re

import cite
import graph_view
import llm as llm_mod
import ontology


EXAMPLES = [
    "霸王岭这块林子的生境到底被什么威胁得最厉害？",
    "食源不够的时候，图谱里有哪些修复措施？依据是什么？",
    "廊道建设能缓解什么问题？哪篇文献支持？",
    "海南长臂猿分布在哪些地方？",
]

# 问题里出现这些词，就往对应关系上靠
REL_HINTS = [
    (("吃", "食源", "食物", "果实", "吃什么"), {"FEEDS_ON"}),
    (("分布", "在哪", "哪里", "栖息于", "产地"), {"DISTRIBUTED_IN"}),
    (("威胁", "危险", "退化", "减少", "干扰", "破坏"), {"THREATENS"}),
    (("措施", "修复", "怎么救", "怎么办", "治理", "缓解", "改善"),
     {"MITIGATES", "RESTORES", "REQUIRES"}),
    (("指标", "监测", "怎么判断", "标准"), {"INDICATES"}),
]

_SYSTEM = """你是海南长臂猿生境修复课题组的图谱问答助手。

铁律：
1. 只能使用下面给出的图谱事实（编号 E1、E2…）回答，不许用你自己的常识补充。
2. 每条结论后面用 [E1] 这样的编号标出处，一条结论可以挂多个编号。
3. 图谱里没有的，直接说"图谱里没有这条"，不要编。
4. 不要编造文献名、作者、年份、数字。
5. 用中文回答，结论先行，2 到 6 句话，能分点就分点。

输出 JSON：
{"answer": "回答正文", "used": ["E1", "E3"], "gaps": "图谱里缺什么信息（没有就填空字符串）", "confidence": "高/中/低"}"""


# ---------------------------------------------------------------- 检索

def _grams(text: str, n: int = 2) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text or "")
    return {clean[i:i + n] for i in range(max(0, len(clean) - n + 1))}


def _rel_intents(question: str) -> set[str]:
    hits: set[str] = set()
    for words, rels in REL_HINTS:
        if any(w in question for w in words):
            hits |= rels
    return hits


def _edges_all(store) -> list[dict]:
    """已采信的边 + 待审/冲突的三元组，统一成一种结构。图谱问答要连"待审知识"一起用。"""
    out: list[dict] = []
    seen: set[tuple] = set()
    for e in store.list_edges():
        key = (e["s_name"], e["rel"], e["o_name"])
        seen.add(key)
        out.append({"s": e["s_name"], "rel": e["rel"], "o": e["o_name"],
                    "conf": float(e.get("confidence") or 0),
                    "ids": e.get("claim_ids") or [], "status": "accepted"})
    for c in store.list_claims():
        if c.get("review_status") not in ("pending", "conflict"):
            continue
        key = (c["s_name"], c["rel"], c["o_name"])
        if key in seen:
            continue
        seen.add(key)
        out.append({"s": c["s_name"], "rel": c["rel"], "o": c["o_name"],
                    "conf": float(c.get("confidence") or 0),
                    "ids": [c["claim_id"]], "status": "pending"})
    return out


def pick_seeds(store, question: str, limit: int = 6) -> list[str]:
    """从问题里认实体：先认本体别名，再认图谱里出现过的名字，最后按字面重合兜底。"""
    names = {e["name"] for e in store.list_entities()}
    edges = _edges_all(store)
    names |= {e["s"] for e in edges} | {e["o"] for e in edges}

    seeds: list[str] = []
    low = (question or "").lower()
    # 1) 本体别名（"长臂猿"→"海南长臂猿"、"果子"→食源之类）
    try:
        for alias, (_etype, canon) in ontology.ALIAS_INDEX.items():
            if len(alias) >= 2 and alias in low and canon in names:
                if canon not in seeds:
                    seeds.append(canon)
    except Exception:
        pass
    # 2) 名字直接出现在问题里，长的优先（避免"雨林"抢了"低地雨林"）
    for nm in sorted(names, key=len, reverse=True):
        if nm and nm in question and nm not in seeds:
            seeds.append(nm)
    if len(seeds) >= limit:
        return seeds[:limit]

    # 3) 字面重合兜底：问"霸王岭保护区"能对上"霸王岭"
    qg = _grams(question)
    scored = []
    for nm in names:
        if nm in seeds:
            continue
        ng = _grams(nm)
        if not ng:
            continue
        overlap = len(qg & ng) / len(ng)
        if overlap >= 0.5:
            scored.append((overlap, len(nm), nm))
    scored.sort(reverse=True)
    for _ov, _ln, nm in scored:
        if nm not in seeds:
            seeds.append(nm)
        if len(seeds) >= limit:
            break
    return seeds[:limit]


def retrieve(store, question: str, hops: int = 1, max_facts: int = 28) -> dict:
    """捞子图 + 拼成给模型看的事实清单。"""
    seeds = pick_seeds(store, question)
    intents = _rel_intents(question)
    all_edges = _edges_all(store)
    claims = {c["claim_id"]: c for c in store.list_claims()}

    # 以 seed 为中心扩 hops 跳
    keep = set(seeds)
    for _ in range(max(1, hops)):
        grow = set(keep)
        for e in all_edges:
            if e["s"] in keep or e["o"] in keep:
                grow.add(e["s"]); grow.add(e["o"])
        keep = grow

    cand = [e for e in all_edges if e["s"] in keep and e["o"] in keep]
    seen = {(e["s"], e["rel"], e["o"]) for e in cand}

    # 意图补边：问"有哪些威胁"时，光靠 seed 邻域可能只有一条"分布于"，
    # 这里把该关系类型的边也捞进来（有 seed 参与，或者压根没认出实体时才全捞）。
    if intents:
        extra = [e for e in all_edges if e["rel"] in intents]
        extra.sort(key=lambda e: -e["conf"])
        for e in extra:
            key = (e["s"], e["rel"], e["o"])
            if key in seen:
                continue
            if seeds and not (e["s"] in keep or e["o"] in keep):
                continue
            cand.append(e)
            seen.add(key)
            if len(cand) >= max_facts:
                break

    # 认出了实体或关系意图、但邻域里没边：整个库按置信度给前几条，别让用户看到"什么都没有"
    if not cand and all_edges and (seeds or intents):
        cand = sorted(all_edges, key=lambda e: (-e["conf"], e["s"]))[:max_facts]

    # 排序：先按关系意图吻合，再按"有 seed 参与"，最后按置信度
    def score(e: dict) -> tuple:
        rel_hit = 1 if (intents and e["rel"] in intents) else 0
        seed_hit = 1 if (e["s"] in seeds or e["o"] in seeds) else 0
        return (rel_hit, seed_hit, e["conf"], 1 if e["status"] == "accepted" else 0)

    cand.sort(key=score, reverse=True)
    picked = cand[:max_facts]

    facts = []
    for i, e in enumerate(picked, start=1):
        quote, doc, level = "", "", ""
        chunk_id, c_start, c_end = "", None, None
        for cid in e["ids"]:
            c = claims.get(cid) or {}
            if not quote and c.get("quote"):
                quote = c["quote"]
                doc = c.get("doc_id") or ""
                level = c.get("evidence_level") or ""
                chunk_id = c.get("chunk_id") or ""
                c_start = c.get("char_start")
                c_end = c.get("char_end")
        lit = store.get_literature(doc) if doc else None
        facts.append({
            "no": f"E{i}", "s": e["s"],
            "rel": e["rel"], "rel_label": ontology.REL_LABEL.get(e["rel"], e["rel"]),
            "o": e["o"], "conf": round(e["conf"], 2), "level": level,
            "status": e["status"], "quote": quote,
            "doc_title": (lit or {}).get("title") or "",
            "doc_id": doc,
            "cite": cite.doc_cite(store, doc) if doc else {},
            "passage": (cite.passage(store, chunk_id, c_start, c_end, quote)
                        if chunk_id else {}),
        })

    # 小图只画这次回答真正用到的实体，跟事实清单严丝合缝
    fact_names = []
    for f in facts:
        for nm in (f["s"], f["o"]):
            if nm not in fact_names:
                fact_names.append(nm)
    sub = (graph_view.build_payload(store, seeds=fact_names, hops=0, max_nodes=120,
                                   box_w=1080, box_h=540)
           if fact_names else {"nodes": [], "edges": [], "legend": [], "stats": {}, "truncated": 0})
    return {"seeds": seeds, "intents": sorted(intents), "facts": facts, "sub": sub,
            "total_edges": len(all_edges)}


# ---------------------------------------------------------------- 回答

def _facts_text(facts: list[dict]) -> str:
    lines = []
    for f in facts:
        line = f"[{f['no']}] {f['s']} —{f['rel_label']}→ {f['o']}｜置信度 {f['conf']}"
        if f["status"] == "pending":
            line += "｜待审未采信"
        if f["doc_title"]:
            line += f"｜来源：{f['doc_title'][:40]}"
        if f["quote"]:
            line += f"｜原文：「{f['quote'][:110]}」"
        lines.append(line)
    return "\n".join(lines)


def _rule_answer(ret: dict) -> str:
    if not ret["facts"]:
        return ("图谱里没检索到和这个问题相关的关系。可以换个说法，"
                "或者先把相关文献跑一遍流水线。")
    head = f"图谱里和这个问题相关的关系有 {len(ret['facts'])} 条：\n"
    body = "\n".join(
        f"{i}. {f['s']} —{f['rel_label']}→ {f['o']}"
        f"（置信度 {f['conf']}{'，待审' if f['status'] == 'pending' else ''}）"
        f"{'　原文：「' + f['quote'][:70] + '」' if f['quote'] else ''}"
        for i, f in enumerate(ret["facts"][:10], start=1))
    return head + body + "\n\n（当前是规则模式，没有接大模型，所以只做检索罗列、不做归纳。）"


def answer(store, question: str, llm=None, hops: int = 1, max_facts: int = 28) -> dict:
    """返回 {ok, mode, answer, facts, used, gaps, confidence, sub, seeds}。"""
    question = (question or "").strip()
    ret = retrieve(store, question, hops=hops, max_facts=max_facts)
    base = {"ok": True, "facts": ret["facts"], "sub": ret["sub"], "seeds": ret["seeds"],
            "total_edges": ret["total_edges"], "used": [], "gaps": "", "confidence": ""}

    if not ret["facts"]:
        base.update({"mode": "empty", "answer": _rule_answer(ret)})
        return base

    client = llm or llm_mod.get_llm()
    if client.mode != "openai":
        base.update({"mode": "rule", "answer": _rule_answer(ret)})
        return base

    user = (f"课题组成员的问题：{question}\n\n"
            f"图谱里检索到的事实（共 {len(ret['facts'])} 条，只能依据这些回答）：\n"
            f"{_facts_text(ret['facts'])}\n\n"
            "请按要求输出 JSON。")
    try:
        data = llm_mod.json_chat(_SYSTEM, user, max_tokens=900)
    except Exception as exc:  # noqa: BLE001
        base.update({"mode": "rule", "answer": _rule_answer(ret) + f"\n\n（模型调用失败：{exc}，已退回检索罗列。）"})
        return base

    text = (data or {}).get("answer") or ""
    if not text.strip():
        base.update({"mode": "rule", "answer": _rule_answer(ret) + "\n\n（模型没给出可用回答，已退回检索罗列。）"})
        return base

    base.update({
        "mode": "llm",
        "answer": str(text).strip(),
        "used": [str(x) for x in (data.get("used") or [])],
        "gaps": str(data.get("gaps") or "").strip(),
        "confidence": str(data.get("confidence") or "").strip(),
    })
    return base
