"""自动质检（不用人工标注）：三条互不依赖的线，各自能查出一类问题。

为什么这么拆——这是学界和工业界成熟评测框架的通行做法：
1) RAGAS 的 faithfulness（arXiv 2309.15217）：把回答拆成若干断言，逐条看能不能被“检索到的原文”推出，
   算“被支持的比例”。它把“可核查”拆到最小单位来问，而不是让人给一个总体印象分。
2) ARES（NAACL 2024，arXiv 2311.09476）：用合成数据训出小裁判 + PPI（prediction-powered inference），
   在只有极少人工标注时也能给出带置信区间的分数。关键在于：分数必须带区间和样本量，不能裸报一个数。
3) LLM-as-a-judge 综述（arXiv 2412.05579）：裁判有位置偏差、长度偏差、自我偏好（自己给自己打分偏高）。
   所以裁判必须不是被测模型，问题必须窄（“这句原文支不支持这条”），而且裁判本身要先被校准。

对应到本项目，就是三层：
  A. 硬指标（0 成本、全覆盖、100% 可复现）：引用是否逐字出现在原文、类型是否合本体、分级是否自洽。
     这一层不看模型脸色，机器说了算。
  B. 抽样复检（花小钱、给区间）：抽若干块让第二个模型独立再抽，算精确率/召回率/F1，附 Wilson 95% 区间。
  C. 裁判校准 + 判卷：先用“程序故意改错”的假条目考裁判（它必须判“不支持”），
     抓得住才允许它去判真条目；每条判两次取多数，减少单次抖动。
"""
from __future__ import annotations

import random
import re

import ontology


# ---------------------------------------------------------------- 统计工具

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """二项比例的 Wilson 95% 区间。n 很小时它会自动变宽，不会给出虚假的高精度。"""
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return (max(0.0, (c - m) / d), min(1.0, (c + m) / d))


def _norm(text: str) -> str:
    """只做空白和引号归一，用来判断“这句话是不是真的在原文里”。"""
    t = (text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", t).strip().lower()


def _nums(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?", text or "")


# ---------------------------------------------------------------- A. 硬指标

def hard_audit(store) -> dict:
    """不看模型，纯规则体检全库。返回各项比例 + 具体不合格条目（可直接点名 claim_id）。"""
    docs = {d["doc_id"]: d for d in store.list_literature()}
    tmap: dict[str, str] = {}
    for d in docs:
        for ch in store.list_chunks(d) or []:
            tmap[ch["chunk_id"]] = ch.get("text") or ""

    rows = []
    for d in docs:
        for _c in store.list_claims(doc_id=d):
            # 已经作废的不再计入体检：否则点完「作废」数字一动不动，看着像什么都没改
            if (_c.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            rows.append(_c)

    n = len(rows)
    out = {"n_claim": n, "n_quote_ok": 0, "n_quote_missing": 0, "n_quote_empty": 0,
           "n_num_ok": 0, "n_num_bad": 0, "n_type_ok": 0, "n_type_bad": 0,
           "n_level_ok": 0, "n_level_bad": 0,
           "bad_quote": [], "bad_num": [], "bad_type": [], "bad_level": []}

    for c in rows:
        q = (c.get("quote") or "").strip()
        raw = tmap.get(c.get("chunk_id") or "", "")
        if not q:
            out["n_quote_empty"] += 1
            out["bad_quote"].append({"claim_id": c["claim_id"], "why": "没有引用原句",
                                     "text": f"{c['s_name']} —{c['rel']}→ {c['o_name']}"})
        elif _norm(q) in _norm(raw):
            out["n_quote_ok"] += 1
            # 数字校验：引用里出现的数字，原文里也得有（防止模型顺手改数）
            nums = _nums(q)
            if nums and all(x in raw for x in nums):
                out["n_num_ok"] += 1
            elif nums:
                out["n_num_bad"] += 1
                out["bad_num"].append({"claim_id": c["claim_id"], "why": "引用里的数字原文没有",
                                       "text": f"{c['s_name']} —{c['rel']}→ {c['o_name']}",
                                       "quote": q[:80]})
        else:
            out["n_quote_missing"] += 1
            out["bad_quote"].append({"claim_id": c["claim_id"], "why": "引用在原文里搜不到",
                                     "text": f"{c['s_name']} —{c['rel']}→ {c['o_name']}",
                                     "quote": q[:80]})

        ok_type, why = ontology.validate_claim({"s_name": c["s_name"], "s_type": c.get("s_type"),
                                                "rel": c["rel"], "o_name": c["o_name"],
                                                "o_type": c.get("o_type")})
        if ok_type:
            out["n_type_ok"] += 1
        else:
            out["n_type_bad"] += 1
            out["bad_type"].append({"claim_id": c["claim_id"], "why": why[:60],
                                    "text": f"{c['s_name']} —{c['rel']}→ {c['o_name']}"})

        lv = (c.get("evidence_level") or "").upper()
        if lv in ("L1", "L2", "L3"):
            out["n_level_ok"] += 1
        else:
            out["n_level_bad"] += 1
            out["bad_level"].append({"claim_id": c["claim_id"], "why": f"等级写着 {lv or '空'}",
                                     "text": f"{c['s_name']} —{c['rel']}→ {c['o_name']}"})

    def rate(k, d):
        return (k / d) if d else 0.0

    out["quote_rate"] = rate(out["n_quote_ok"], n)
    out["num_rate"] = rate(out["n_num_ok"], out["n_num_ok"] + out["n_num_bad"])
    out["type_rate"] = rate(out["n_type_ok"], n)
    out["level_rate"] = rate(out["n_level_ok"], n)
    out["quote_ci"] = wilson(out["n_quote_ok"], n)
    out["type_ci"] = wilson(out["n_type_ok"], n)
    return out


# ---------------------------------------------------------------- B. 抽样复检

def _key(s, rel, o):
    return (ontology.same_key(s or ""), (rel or "").strip().upper(), ontology.same_key(o or ""))


def _usable_docs(store, doc_ids: list[str]) -> list[str]:
    """只留有正文块的文献——只登记了题录、没下到全文的，抽不出任何东西。"""
    return [d for d in doc_ids if (store.list_chunks(d) or [])]


def sample_chunks(store, doc_ids: list[str], k: int) -> list[dict]:
    """分层抽样：按每篇“已有证据的块”均匀取样，尽量覆盖不同位置，不是只抽开头。"""
    picked: list[dict] = []
    for d in _usable_docs(store, doc_ids):
        chs = sorted(store.list_chunks(d) or [], key=lambda x: (x.get("seq") or 0))
        claimed = {c.get("chunk_id") for c in store.list_claims(doc_id=d)}
        pool = [c for c in chs if c.get("chunk_id") in claimed] or chs
        if len(pool) <= k:
            picked.extend(pool)
        else:
            step = len(pool) / k
            picked.extend(pool[int(i * step)] for i in range(k))
    return picked


def cross_stats(store, doc_ids: list[str], llm_cross, k: int = 12) -> dict:
    """第二个模型独立重抽抽样块，算精确率/召回率/F1，每个都带 95% 区间。"""
    doc_ids = _usable_docs(store, doc_ids)
    chunks = sample_chunks(store, doc_ids, k)
    ids = {c["chunk_id"] for c in chunks}
    _seq_of = {c["chunk_id"]: c.get("seq") for c in chunks}
    _dl: dict = {}

    def _lab(d):
        if d not in _dl:
            lit = store.get_literature(d) or {}
            t = lit.get("title_zh") or lit.get("title") or d
            _dl[d] = "《" + str(t)[:24] + "》"
        return _dl[d]

    main: set = set()
    main_txt: dict = {}
    for d in doc_ids:
        for c in store.list_claims(doc_id=d):
            if c.get("chunk_id") in ids:
                k = _key(c["s_name"], c["rel"], c["o_name"])
                main.add(k)
                main_txt.setdefault(k, {"line": "%s —%s→ %s" % (
                    c["s_name"], ontology.REL_LABEL.get(c["rel"], c["rel"]), c["o_name"]),
                    "claim_id": c.get("claim_id"),
                    "doc_id": c.get("doc_id"), "doc": _lab(c.get("doc_id")),
                    "chunk_id": c.get("chunk_id"), "seq": _seq_of.get(c.get("chunk_id"))})
    second: set = set()
    second_txt: dict = {}
    errs: list[str] = []
    for ch in chunks:
        try:
            for t in llm_cross.extract_triples(ch.get("text") or ""):
                if t.get("s_name") and t.get("o_name") and t.get("rel"):
                    k = _key(t["s_name"], t["rel"], t["o_name"])
                    second.add(k)
                    second_txt.setdefault(k, {"line": "%s —%s→ %s" % (
                        t["s_name"], ontology.REL_LABEL.get(t["rel"], t["rel"]), t["o_name"]),
                        "doc_id": ch.get("doc_id"), "doc": _lab(ch.get("doc_id")),
                        "chunk_id": ch.get("chunk_id"), "seq": ch.get("seq")})
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{type(exc).__name__}: {exc}")
            break
    both = len(main & second)
    p = both / len(main) if main else 0.0
    r = both / len(second) if second else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) else 0.0
    # 方便页面直接列出"该删哪些、该补哪些"，而不是只给一个百分比
    only_main = [main_txt[k] for k in (main - second) if k in main_txt][:30]
    only_second = [second_txt[k] for k in (second - main) if k in second_txt][:30]
    return {"n_chunks": len(chunks), "seqs": [c.get("seq") for c in chunks],
            "main_n": len(main), "second_n": len(second), "both": both,
            "precision": p, "recall": r, "f1": f1,
            "only_main": only_main, "only_second": only_second,
            "p_ci": wilson(both, len(main)), "r_ci": wilson(both, len(second)),
            "errs": errs}


# ---------------------------------------------------------------- C. 裁判校准

_MUTATE_POOL = ["霸王岭", "海南热带雨林国家公园", "公路建设", "盗猎", "廊道建设", "低地雨林",
                "榕属", "海南长臂猿", "封山育林", "郁闭度"]


def judge_calibration(store, llm_judge, n: int = 4) -> dict:
    """造“程序故意改错”的假条目考裁判：把宾语换成一个明显不相干的实体。

    这些假条目的正确答案我们 100% 知道（原文不可能支持），所以不需要人标注。
    裁判抓不住它们，就说明它的“支持/不支持”是瞎给的，它后面的判卷也别信。
    """
    docs = [d["doc_id"] for d in store.list_literature()]
    cand = []
    tmap: dict[str, str] = {}
    for d in docs:
        for ch in store.list_chunks(d) or []:
            tmap[ch["chunk_id"]] = ch.get("text") or ""
        cand.extend([c for c in store.list_claims(doc_id=d) if (c.get("quote") or "").strip()])
    if not cand:
        return {"n": 0, "caught": 0, "rate": 0.0, "detail": [], "errs": []}
    random.seed(7)
    picks = random.sample(cand, min(n, len(cand)))
    caught, detail, errs = 0, [], []
    for c in picks:
        fake_o = None
        for name in _MUTATE_POOL:
            if ontology.same_key(name) != ontology.same_key(c["o_name"]):
                fake_o = name
                break
        fake_o = fake_o or "台风"
        try:
            v = llm_judge.judge_claim(tmap.get(c.get("chunk_id") or "", ""),
                                      c["s_name"], c["rel"], fake_o)
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{type(exc).__name__}: {exc}")
            break
        ok = v.get("verdict") in ("不支持", "看不出")
        caught += 1 if ok else 0
        detail.append({"text": f"{c['s_name']} —{c['rel']}→ {fake_o}（假的）",
                       "verdict": v.get("verdict"), "caught": ok})
    return {"n": len(detail), "caught": caught,
            "rate": (caught / len(detail)) if detail else 0.0,
            "detail": detail, "errs": errs}


def judge_claim_twice(llm_judge, text: str, s: str, rel: str, o: str) -> dict:
    """同一条判两次取多数：单次调用会抖，两次同答才算稳；两次不一致按“看不出”。"""
    a = llm_judge.judge_claim(text, s, rel, o)
    b = llm_judge.judge_claim(text, s, rel, o)
    va, vb = a.get("verdict"), b.get("verdict")
    verdict = va if va == vb else "看不出"
    return {"verdict": verdict, "stable": va == vb,
            "quote": (a.get("quote") or b.get("quote") or "")[:160]}


def judge_library(store, doc_ids: list[str], llm_judge, limit: int = 10) -> dict:
    """对不重复的抽样条目逐条判卷（每条两次取多数），输出“站得住率 + 区间”。"""
    doc_ids = _usable_docs(store, doc_ids)
    tmap: dict[str, str] = {}
    for d in doc_ids:
        for ch in store.list_chunks(d) or []:
            tmap[ch["chunk_id"]] = ch.get("text") or ""
    seen, rows = set(), []
    for d in doc_ids:
        for c in store.list_claims(doc_id=d):
            key = _key(c["s_name"], c["rel"], c["o_name"])
            if key in seen:
                continue
            seen.add(key)
            rows.append(c)
    rows.sort(key=lambda c: c.get("confidence") or 0)
    rows = rows[:limit]
    judged, errs = [], []
    for c in rows:
        try:
            v = judge_claim_twice(llm_judge, tmap.get(c.get("chunk_id") or ""),
                                  c["s_name"], c["rel"], c["o_name"])
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{type(exc).__name__}: {exc}")
            break
        judged.append({"claim_id": c["claim_id"], "s": c["s_name"], "rel": c["rel"],
                       "o": c["o_name"], "verdict": v["verdict"], "stable": v["stable"],
                       "quote": v["quote"]})
    n = len(judged)
    ok = sum(1 for j in judged if j["verdict"] == "支持")
    bad = sum(1 for j in judged if j["verdict"] == "不支持")
    stable = sum(1 for j in judged if j["stable"])
    return {"judged": judged, "n": n, "ok": ok, "bad": bad,
            "meh": n - ok - bad, "rate": (ok / n) if n else 0.0,
            "ci": wilson(ok, n), "stable_rate": (stable / n) if n else 0.0, "errs": errs}
