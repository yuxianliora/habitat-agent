"""专家干预：改值留痕 + 数值型冲突的辅助判断。

两件事在大模型自动建图里最容易出事：
  1. 模型把关系抽错了，专家想改，但系统只能"采纳/驳回"，改不动；
  2. 两篇文献给出不同的数值区间（比如适宜海拔 800–1200 m 和 900–1500 m），
     机器只会标"冲突"，不会算它们到底是重叠、包含还是真矛盾。
这里把这两件事做成可执行的小工具，判断结果交给专家，不替专家拍板。
"""
from __future__ import annotations

import json
import re

import ontology

NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:[-–—~至到]\s*(\d+(?:\.\d+)?))?")


def parse_range(text: str) -> tuple[float, float] | None:
    """从"800-1200 m""约 900 米""1500 以上"这类写法里取一个区间。

    取不到就返回 None —— 认不出来比猜错好，认不出来的不参与数值比较。
    """
    if not text:
        return None
    m = NUM_RE.search(str(text).replace("，", ",").replace(" ", ""))
    if not m:
        return None
    lo = float(m.group(1))
    hi = float(m.group(2)) if m.group(2) else lo
    if lo > hi:
        lo, hi = hi, lo
    return lo, hi


def compare_ranges(a: str, b: str) -> dict:
    """比较两段数值描述：返回 overlapping / contained / disjoint / unknown。"""
    ra, rb = parse_range(a), parse_range(b)
    if not ra or not rb:
        return {"verdict": "unknown", "note": "至少一侧不是数值，按文本冲突处理"}
    a_lo, a_hi = ra
    b_lo, b_hi = rb
    if max(a_lo, b_lo) <= min(a_hi, b_hi):
        if a_lo == b_lo and a_hi == b_hi:
            verdict = "identical"
            note = "取值相同，属于重复证据"
        elif a_lo <= b_lo and a_hi >= b_hi:
            verdict = "contained"
            note = f"{a} 覆盖 {b}，可只保留前者"
        elif b_lo <= a_lo and b_hi >= a_hi:
            verdict = "contained"
            note = f"{b} 覆盖 {a}，可只保留后者"
        else:
            verdict = "overlapping"
            note = "区间部分重叠，建议取并集或按专家经验裁剪"
        return {"verdict": verdict, "note": note, "range_a": ra, "range_b": rb}
    gap = min(abs(a_lo - b_hi), abs(b_lo - a_hi))
    return {"verdict": "disjoint", "note": f"两个区间不相交，最小间隔 {gap:g}，属于真矛盾",
            "range_a": ra, "range_b": rb}


def conflict_notes(claims: list[dict]) -> list[dict]:
    """给一批冲突证据生成可读的数值分析，供界面和报告引用。"""
    groups: dict[tuple, list[dict]] = {}
    for c in claims:
        if ontology.is_single_valued(c["rel"]):
            groups.setdefault((c["s_name"], c["rel"]), []).append(c)
    out: list[dict] = []
    for (s, rel), items in groups.items():
        vals = {c["o_name"] for c in items}
        if len(vals) < 2:
            continue
        pairs = []
        names = list(vals)
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                cmp = compare_ranges(names[i], names[j])
                pairs.append({"a": names[i], "b": names[j], **cmp})
        out.append({"subject": s, "rel": rel,
                    "rel_label": ontology.REL_LABEL.get(rel, rel),
                    "claims": [{"claim_id": c["claim_id"], "object": c["o_name"],
                                "confidence": c.get("confidence"),
                                "doc_id": c.get("doc_id")} for c in items],
                    "pairs": pairs})
    return out


def override_claim(store, claim_id: str, subject: str = "", rel: str = "",
                   obj: str = "", reason: str = "",
                   reviewer: str = "课题组成员") -> dict:
    """专家直接改三元组：改完自动采纳，并把旧值新值都写进留痕表。

    这是旧图谱被删掉之后补的第一件事——专家得能动手改，而不是只能整条否掉。
    """
    claim = store.get_claim(claim_id)
    if not claim:
        raise ValueError(f"找不到证据 {claim_id}")
    if not reason.strip():
        raise ValueError("改值必须写理由，否则留痕没有意义")

    fields: dict = {}
    old = {"s_name": claim["s_name"], "rel": claim["rel"], "o_name": claim["o_name"]}

    if subject.strip():
        etype, name = ontology.canonical_of(subject.strip())
        if etype == "Unknown":
            raise ValueError(f"主语不属于本体的任何实体类型：{subject}")
        fields.update(s_name=name, s_type=etype)
    if obj.strip():
        etype, name = ontology.canonical_of(obj.strip())
        if etype == "Unknown":
            raise ValueError(f"宾语不属于本体的任何实体类型：{obj}")
        fields.update(o_name=name, o_type=etype)
    if rel.strip():
        if rel.strip() not in ontology.RELATIONS:
            raise ValueError(f"关系不在白名单里：{rel}")
        fields.update(rel=rel.strip())

    new = {k: fields.get(k, old.get(k)) for k in ("s_name", "rel", "o_name")}
    if new == old:
        raise ValueError("三元组没有变化，不需要改")

    # 改完的关系读者得知道是谁改的，所以降一档置信度、仍算强证据由专家背书
    fields.update(review_status="expert_approved", confidence=min(float(claim.get("confidence") or 0), 0.8))
    store.update_claim(claim_id, **fields)
    store.add_expert_edit({
        "claim_id": claim_id, "action": "override", "reviewer": reviewer,
        "old_value": json.dumps(old, ensure_ascii=False),
        "new_value": json.dumps(new, ensure_ascii=False),
        "reason": reason.strip(),
    })
    # 改完的证据要立刻反映到知识层，否则图谱里还是旧的那条边
    try:
        import pipeline
        pipeline.rebuild_edges(store)
    except Exception:  # 重建失败不影响证据层已落库的改动，界面会重新读一次
        pass
    return {"claim_id": claim_id, "old": old, "new": new}
