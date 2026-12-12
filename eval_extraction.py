"""抽取质量评测：拿人工标注的基准集，算准确率、召回率、F1。

论文"系统测试"章节要的不是"看起来不错"，而是能被别人复核的数字，所以：
  1. 基准集固定成 CSV，标注依据逐条写明原文句子，任何人可以重算；
  2. 只按规范名+关系+宾语三元组完全匹配算命中，不做模糊放过；
  3. 同时报告引文可定位率——这一条是第二道校验的底线，掉了就说明模型在编原文。
"""
from __future__ import annotations

import csv
import pathlib
import sys

import config
import graph
import ontology

GOLD = config.DATA_DIR / "gold_triples.csv"


def _nk(t: tuple) -> tuple[str, str, str]:
    """比较用的键：同一实体的学名/俗名/中英文压成同一个词，关系统一大写。"""
    return (ontology.same_key(t[0] or ""), (t[1] or "").strip().upper(),
            ontology.same_key(t[2] or ""))


def load_gold(path: pathlib.Path = GOLD) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            doi = r["doc_doi"].strip()
            key = _nk((r["s_name"].strip(), r["rel"].strip(), r["o_name"].strip()))
            rows.setdefault(doi, {"pos": set(), "neg": set(), "neutral": set(), "notes": {}})
            bucket = {"1": "pos", "0": "neg"}.get(r["gold"].strip(), "neutral")
            rows[doi][bucket].add(key)
            rows[doi]["notes"][key] = r["note"].strip()
    return rows


def load_gold_store(store) -> dict[str, dict]:
    """从库里读人工标注的标准答案（网页上标的那份），按文献 DOI 归组。
    网页标注比 CSV 优先：谁的库谁说了算；库里一条都没有才退回 CSV。"""
    rows: dict[str, dict] = {}
    lit = {d["doc_id"]: d for d in store.list_literature()}
    if not hasattr(store, "list_gold"):
        return rows
    for g in store.list_gold():
        doi = ((lit.get(g.get("doc_id")) or {}).get("doi") or "").strip()
        if not doi:
            continue
        key = _nk((g["s_name"], g["rel"], g["o_name"]))
        rows.setdefault(doi, {"pos": set(), "neg": set(), "neutral": set(), "notes": {}})
        v = int(g.get("gold") if g.get("gold") is not None else 1)
        bucket = "pos" if v == 1 else ("neutral" if v == 2 else "neg")
        rows[doi][bucket].add(key)
        rows[doi]["notes"][key] = (g.get("note") or "")
    return rows


def evaluate(store=None, run_id: str | None = None, verbose: bool = True) -> dict:
    store = store or graph.get_store()
    gold = load_gold_store(store)
    src = "库里人工标注的基准集"
    if not gold:
        gold = load_gold()
        src = "data/gold_triples.csv"
    docs = {d["doi"]: d for d in store.list_literature() if d.get("doi") in gold}

    # 不指定运行编号时，只评测最近一次抽取，避免同一篇文献的历史结果叠加进来把指标搅乱
    if run_id is None:
        all_runs = [c["run_id"] for c in store.list_claims() if c.get("run_id")]
        run_id = max(all_runs) if all_runs else None

    tp = fp = fn = tn = 0
    quote_ok = quote_bad = 0
    details: list[str] = []

    for doi, g in gold.items():
        lit = docs.get(doi)
        if not lit:
            details.append(f"{doi}：库里没有这篇文献，跳过（请先跑检索或手工上传）")
            continue
        claims = store.list_claims()
        claims = [c for c in claims if c["doc_id"] == lit["doc_id"]
                  and (run_id is None or c["run_id"] == run_id)]
        got = {_nk((c["s_name"], c["rel"], c["o_name"])) for c in claims}

        for c in claims:
            lvl = c.get("evidence_level")
            if lvl in ("L1", "L2"):
                ok = (c.get("char_start") or -1) >= 0
                quote_ok += 1 if ok else 0
                quote_bad += 0 if ok else 1

        for key in g["pos"]:
            if key in got:
                tp += 1
            else:
                fn += 1
                details.append(f"漏抽（应抽未抽）：{doi} {key[0]}-{key[1]}->{key[2]}｜{g['notes'].get(key, '')[:70]}")
        for key in g["neg"]:
            if key in got:
                fp += 1
                details.append(f"错抽（不该抽却抽了）：{doi} {key[0]}-{key[1]}->{key[2]}")
            else:
                tn += 1
        for key in got - g["pos"] - g["neg"] - g["neutral"]:
            fp += 1
            details.append(f"基准外三元组：{doi} {key[0]}-{key[1]}->{key[2]}（可能是合理补充，需人工判定）")
        for key in g["neutral"] & got:
            details.append(f"边界项（不计分）：{doi} {key[0]}-{key[1]}->{key[2]}｜{g['notes'].get(key, '')[:60]}")

    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    qrate = quote_ok / (quote_ok + quote_bad) if quote_ok + quote_bad else 0.0

    if verbose:
        print(f"基准集来源：{src}，覆盖 {len(gold)} 篇文献")
        print(f"命中 {tp} 条，错抽 {fp} 条，漏抽 {fn} 条，反例正确排除 {tn} 条")
        print(f"准确率 {precision:.3f}｜召回率 {recall:.3f}｜F1 {f1:.3f}")
        print(f"引文可定位率 {qrate * 100:.1f}%（{quote_ok} 通过 / {quote_bad} 无法定位）")
        for d in details:
            print("  " + d)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": precision, "recall": recall, "f1": f1, "quote_rate": qrate,
            "source": src, "n_docs": len(gold)}


if __name__ == "__main__":
    run = sys.argv[1] if len(sys.argv) > 1 else None
    evaluate(run_id=run)
