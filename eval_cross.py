"""两个模型互相检验（自动判卷，不需要人一条条看原文）。

为什么这么做：一个模型自己抽、自己判，永远“自我感觉良好”。所以这里做两件事——
  1) 让第二个模型把同一批原文独立再抽一遍；
  2) 由裁判（默认用主模型，另开一个只判“站不站得住”的活）拿着原文逐条核：
     这条三元组到底有没有原文支持。两个模型都说有，但原文其实没说，也算错。

输出给人看的只有三句话：主模型抽的几条里，几条站得住、几条站不住、几条看不出；
以及第二个模型发现了主模型漏掉的哪几条。要花第二个模型和裁判的钱，只在人工点时跑。
"""
from __future__ import annotations

import eval_extraction
import ontology

# 一次最多判几条，防止一篇文章几十条把预算烧穿
JUDGE_LIMIT = 12


def _key(s: str, rel: str, o: str) -> tuple[str, str, str]:
    """比较用的三元组：同一实体的学名/俗名/中英文算同一个词，其余照原样。"""
    return (ontology.same_key(s or ""), (rel or "").strip().upper(), ontology.same_key(o or ""))


def _pick_chunks(store, doc_ids: list[str], max_chunks: int) -> list[dict]:
    """自动挑要检验的块：优先挑主模型已经抽过的（否则没得比），并在这批里均匀取样。"""
    picked: list[dict] = []
    for d in doc_ids:
        chs = sorted(store.list_chunks(d) or [], key=lambda x: (x.get("seq") or 0))
        if not chs:
            continue
        claimed = {c.get("chunk_id") for c in store.list_claims(doc_id=d)}
        pool = [c for c in chs if c.get("chunk_id") in claimed]
        if not pool:
            pool = chs[max(1, len(chs) // 5):]      # 没抽过就跳开标题摘要，从正文里取
        if len(pool) > max_chunks:
            step = len(pool) / max_chunks
            pool = [pool[int(i * step)] for i in range(max_chunks)]
        picked.extend(pool)
    return picked


def cross_check(store, doc_ids: list[str], llm_cross, llm_judge=None,
                max_chunks: int = 8, judge_limit: int = JUDGE_LIMIT,
                start: int | None = None) -> dict:
    """跑一次自动检验。

    start 只在前端指定了起点时才用；不给就自动挑块。
    返回里带 stat：主模型这次抽的 N 条里，支持/不支持/看不出各几条，以及漏了几条。
    """
    if start is None:
        chunks = _pick_chunks(store, doc_ids, max_chunks)
    else:
        chunks = []
        for d in doc_ids:
            chs = sorted(store.list_chunks(d) or [], key=lambda x: (x.get("seq") or 0))
            chunks.extend(chs[start:start + max_chunks])

    chunk_ids = {c["chunk_id"] for c in chunks}
    text_of = {c["chunk_id"]: (c.get("text") or "") for c in chunks}

    main: dict[tuple[str, str, str], dict] = {}
    for d in doc_ids:
        for c in store.list_claims(doc_id=d):
            if c.get("chunk_id") in chunk_ids:
                k = _key(c["s_name"], c["rel"], c["o_name"])
                main.setdefault(k, {"s": c["s_name"], "rel": c["rel"], "o": c["o_name"],
                                    "claim_id": c.get("claim_id"),
                                    "chunk_id": c.get("chunk_id")})

    second: dict[tuple[str, str, str], dict] = {}
    errs: list[str] = []
    empties: list[dict] = []
    for ch in chunks:
        try:
            got = llm_cross.extract_triples(ch.get("text") or "")
            if not got:
                empties.append({"seq": ch.get("seq"),
                                "raw": (getattr(llm_cross, "last_raw", "") or "")[:400],
                                "len": len(ch.get("text") or "")})
            for t in got:
                if t.get("s_name") and t.get("o_name") and t.get("rel"):
                    k = _key(t["s_name"], t["rel"], t["o_name"])
                    second.setdefault(k, {"s": t["s_name"], "rel": t["rel"], "o": t["o_name"],
                                          "chunk_id": ch["chunk_id"]})
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{type(exc).__name__}: {exc}")
            break

    both = [k for k in main if k in second]
    only_main = [k for k in main if k not in second]
    only_second = [k for k in second if k not in main]

    # ---- 裁判环节：主模型抽的每条都要核；主模型漏的也核（漏的也可能是主模型该抽到的）
    judged: list[dict] = []
    quota = judge_limit
    order = ([(k, "主模型抽的") for k in only_main]
             + [(k, "两边都抽到") for k in both]
             + [(k, "主模型没抽到") for k in only_second])
    for k, side in order:
        if quota <= 0 or llm_judge is None:
            break
        item = second.get(k) if side == "主模型没抽到" else main[k]
        txt = text_of.get(item.get("chunk_id") or "", "")
        if not txt:
            # 第二个模型独有的条目也可能落在别块，退一步用整篇能拿到的块文本
            txt = max((text_of.values() or [""]), key=len)
        try:
            v = llm_judge.judge_claim(txt, item["s"], item["rel"], item["o"])
        except Exception as exc:  # noqa: BLE001
            errs.append(f"裁判出错 {type(exc).__name__}: {exc}")
            break
        quota -= 1
        judged.append({"side": side, "s": item["s"], "rel": item["rel"], "o": item["o"],
                       "verdict": v.get("verdict", "看不出"),
                       "quote": v.get("quote", ""),
                       "chunk_id": item.get("chunk_id"),
                       "claim_id": item.get("claim_id") if side != "主模型没抽到" else None,
                       "key": k})

    # ---- 汇总：主模型这次抽的，几条站得住
    stat = {"main_n": len(main), "second_n": len(second),
            "支持": 0, "不支持": 0, "看不出": 0,
            "漏了_支持": 0, "漏了_不算": 0}
    for j in judged:
        if j["side"] in ("主模型抽的", "两边都抽到"):
            stat[j["verdict"]] = stat.get(j["verdict"], 0) + 1
        else:
            if j["verdict"] == "支持":
                stat["漏了_支持"] += 1
            else:
                stat["漏了_不算"] += 1
    checked = stat["支持"] + stat["不支持"] + stat["看不出"]
    stat["checked"] = checked
    stat["站得住率"] = (stat["支持"] / checked) if checked else 0.0

    # 顺手对一下人工标准答案（只用来提示，不参与上面判卷）
    gold = eval_extraction.load_gold_store(store) or {}
    lit = {d["doc_id"]: d for d in store.list_literature()}
    gold_neg = []
    for d in doc_ids:
        doi = ((lit.get(d) or {}).get("doi") or "").strip()
        for t in (gold.get(doi) or {}).get("neg") or ():
            if _key(*t) in main or _key(*t) in second:
                gold_neg.append(tuple(t))

    def _rows(keys, where):
        return [{"s": where[k]["s"], "rel": where[k]["rel"], "o": where[k]["o"]} for k in keys]

    return {
        "n_chunks": len(chunks),
        "chunk_seqs": [c.get("seq") for c in chunks],
        "n_chunk_total": sum(len(store.list_chunks(d) or []) for d in doc_ids),
        "main": _rows(both + only_main, main),
        "second": _rows(both + only_second, second),
        "both": [{"s": main[k]["s"], "rel": main[k]["rel"], "o": main[k]["o"]} for k in both],
        "only_main": _rows(only_main, main),
        "only_second": _rows(only_second, second),
        "agree_rate": len(both) / len(main | second) if (main or second) else 0.0,
        "judged": judged,
        "stat": stat,
        "gold_neg": gold_neg,
        "errs": errs,
        "empties": empties,
    }
