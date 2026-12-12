"""双模型交叉验证：用第二个模型把同一批原文再抽一遍，和主模型的结果逐条对。

为什么要这个：一个模型自己抽、自己判，永远会“自己觉得自己对”。
换一个模型独立抽一遍，两边都抽到的结论才算稳；只有一边抽到的，人工重点看。

注意：这一步要真花钱（第二个模型按块调用），所以只在人点了按钮时跑，不自动跑。
"""
from __future__ import annotations

import eval_extraction
import ontology


def _key(s: str, rel: str, o: str) -> tuple[str, str, str]:
    """比较用的三元组：同一实体的学名/俗名/中英文算同一个词，其余照原样。"""
    return (ontology.same_key(s or ""), (rel or "").strip().upper(), ontology.same_key(o or ""))


def _chunks(store, doc_ids: list[str], max_chunks: int, start: int = 0) -> list[dict]:
    """取第 start+1 块开始往后 max_chunks 块（start 从 0 数）。"""
    out: list[dict] = []
    for d in doc_ids:
        chs = list(store.list_chunks(d) or [])
        chs.sort(key=lambda x: (x.get("seq") or 0))
        out.extend(chs[start:start + max_chunks])
    return out


def cross_check(store, doc_ids: list[str], llm_cross, max_chunks: int = 8,
                start: int = 0) -> dict:
    """跑一次交叉验证。

    返回：
      n_chunks      这次实际重抽了几块
      main          主模型（库里已有证据）在这几块里抽到的三元组
      second        第二个模型新抽到的三元组
      both/only_main/only_second
      agree_rate    两个模型都抽到的 / 两边并集（越高说明越一致）
      gold_pos/gold_neg  这几块涉及的、人工标准答案里判为“该抽到/不该抽”的条数
      errs          第二个模型调用时的报错
    """
    chunks = _chunks(store, doc_ids, max_chunks, start)
    chunk_ids = {c["chunk_id"] for c in chunks}

    main: set[tuple[str, str, str]] = set()
    main_raw: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    for d in doc_ids:
        for c in store.list_claims(doc_id=d):
            if c.get("chunk_id") in chunk_ids:
                k = _key(c["s_name"], c["rel"], c["o_name"])
                main.add(k)
                main_raw.setdefault(k, (c["s_name"], c["rel"], c["o_name"]))

    second: set[tuple[str, str, str]] = set()
    second_raw: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    errs: list[str] = []
    empties: list[dict] = []
    for ch in chunks:
        try:
            got = llm_cross.extract_triples(ch.get("text") or "")
            if not got:
                # 一条都没抽到最容易让人以为“模型很烂”，其实常常是它用了别的键名或回了句废话。
                # 把原始回复留一小段给页面看，别再让人瞎猜。
                raw = getattr(llm_cross, "last_raw", "") or ""
                empties.append({"seq": ch.get("seq"), "raw": raw[:400],
                                "len": len(ch.get("text") or "")})
            for t in got:
                if t.get("s_name") and t.get("o_name") and t.get("rel"):
                    k = _key(t["s_name"], t["rel"], t["o_name"])
                    second.add(k)
                    second_raw.setdefault(k, (t["s_name"], t["rel"], t["o_name"]))
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{type(exc).__name__}: {exc}")
            break

    both = main & second
    only_main = main - second
    only_second = second - main
    union = main | second
    rate = len(both) / len(union) if union else 0.0

    # 顺手和人工标准答案对一下：这批块里，哪些结论是“该抽到”、哪些是“不该抽”
    gold = eval_extraction.load_gold_store(store) or {}
    lit = {d["doc_id"]: d for d in store.list_literature()}
    pos: set[tuple[str, str, str]] = set()
    neg: set[tuple[str, str, str]] = set()
    gold_raw: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    for d in doc_ids:
        doi = ((lit.get(d) or {}).get("doi") or "").strip()
        g = gold.get(doi) or {}
        for t in list(g.get("pos") or ()):
            pos.add(_key(*t))
            gold_raw[_key(*t)] = t
        for t in list(g.get("neg") or ()):
            neg.add(_key(*t))
            gold_raw[_key(*t)] = t

    def _disp(keys, prefer_main=True):
        """对外一律显示原文写法（哪个模型写的就显示哪个），比较用归一键。"""
        out = []
        for k in keys:
            t = (main_raw.get(k) if prefer_main else None) or second_raw.get(k) \
                or main_raw.get(k) or gold_raw.get(k) or k
            out.append(t)
        return sorted(out)

    return {
        "n_chunks": len(chunks),
        "start": start,
        "n_chunk_total": sum(len(store.list_chunks(d) or []) for d in doc_ids),
        "main": _disp(main), "second": _disp(second, False),
        "both": _disp(both), "only_main": _disp(only_main),
        "only_second": _disp(only_second, False),
        "agree_rate": rate,
        "gold_pos": _disp(pos & union), "gold_neg": _disp(neg & union),
        "errs": errs, "empties": empties,
    }

