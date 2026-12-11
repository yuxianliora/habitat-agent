"""关系溯源：图上每一条线，都能点回它的原句、原文章、原文位置。

为什么单独做一页：图只能看形状，评委真正会问的是"这条关系你凭什么说"。
一条关系必须有证据（claim），一条证据必须记着：哪篇文献、第几页第几段、
在正文里第几个字到第几个字、以及抄下来的那句原话。这里把这几样东西摊开摆。

分组规则：按（起点 —关系→ 终点）归组。同一句话可能被两篇文献说过，
两篇就并排出现，谁强谁弱一眼能看出来。
"""
from __future__ import annotations

import streamlit as st

import ontology

STATUS_ZH = {
    "expert_approved": ("已确认", "✅"),
    "pending": ("待确认", "⏳"),
    "conflict": ("说法打架", "⚠️"),
    "expert_rejected": ("已作废", "❌"),
}


def _rel_label(rel: str) -> str:
    return ontology.REL_LABEL.get(rel, rel)


def _where(claim: dict, chunk: dict) -> str:
    """这条证据在原文的哪个位置，能说多细说多细。"""
    bits: list[str] = []
    if claim.get("page"):
        bits.append(f"第 {claim['page']} 页")
    if chunk.get("seq"):
        bits.append(f"正文第 {chunk['seq']} 段")
    if claim.get("section"):
        bits.append(f"小节：{claim['section']}")
    if claim.get("char_start") is not None and claim.get("char_end") is not None:
        bits.append(f"本段第 {claim['char_start']}–{claim['char_end']} 字")
    return "　·　".join(bits) if bits else "位置没记下来（老数据）"


def render(store) -> None:
    claims = store.list_claims()
    edges = store.list_edges()
    if not claims:
        st.caption("库里还没有证据。先去「文献管理」跑一次流水线，再回来看。")

    in_graph = {cid for e in edges for cid in (e.get("claim_ids") or [])}

    groups: dict[tuple, list[dict]] = {}
    for c in claims:
        groups.setdefault((c.get("s_name") or "", c.get("rel") or "",
                           c.get("o_name") or ""), []).append(c)

    entered = sum(1 for items in groups.values()
                  if any(c["claim_id"] in in_graph for c in items))
    st.caption(f"一共 {len(groups)} 条关系、{len(claims)} 条证据；其中 {entered} 条关系已经进图。"
               "点开任意一条，能看到支撑它的每一条证据：原句、哪篇文章、在第几段、第几个字。")

    c1, c2 = st.columns([2, 3])
    kw = c1.text_input("搜实体或关系（留空看全部）", value="", key="ev_kw")
    only = c2.radio("只看", ["全部", "已进图", "还没进图"], horizontal=True, key="ev_only")

    rows: list[tuple[tuple, list[dict], bool]] = []
    for key, items in groups.items():
        has_edge = any(c["claim_id"] in in_graph for c in items)
        if only == "已进图" and not has_edge:
            continue
        if only == "还没进图" and has_edge:
            continue
        if kw.strip():
            k = kw.strip().lower()
            text = " ".join([key[0], key[1], _rel_label(key[1]), key[2]]).lower()
            if k not in text:
                continue
        rows.append((key, items, has_edge))
    rows.sort(key=lambda r: (not r[2], -len(r[1])))

    if not rows:
        st.info("按这个条件一条都没筛到。")
        return

    for idx, (key, items, has_edge) in enumerate(rows):
        s, rel, o = key
        strongest = max((float(c.get("confidence") or 0) for c in items), default=0.0)
        head = (f"{'✅ 已进图' if has_edge else '⏳ 还没进图'}　"
                f"{s} —{_rel_label(rel)}→ {o}　（{len(items)} 条证据，最高置信度 {strongest:.2f}）")
        with st.expander(head):
            for c in items:
                lit = store.get_literature(c.get("doc_id") or "") or {}
                title = (lit.get("title_zh") or lit.get("title")
                         or "（这篇文献已不在库里）")
                doi = (lit.get("doi") or "").strip()
                chunk = store.get_chunk(c.get("chunk_id") or "") or {}
                status, icon = STATUS_ZH.get(c.get("review_status") or "", ("状态未知", "•"))
                level = c.get("evidence_level") or "?"
                level_zh = "强证据" if level == "L1" else ("弱证据" if level == "L2" else level)

                st.markdown(f"**{title}**")
                meta = [f"证据级别：{level_zh}", f"审核：{icon} {status}",
                        f"置信度：{float(c.get('confidence') or 0):.2f}"]
                if c["claim_id"] in in_graph:
                    meta.append("这条证据已进图")
                st.caption("　·　".join(meta))
                st.caption(f"出处：{_where(c, chunk)}")
                quote = (c.get("quote") or "").strip()
                st.markdown(f"> {quote}" if quote else "> （这条没存原句，无法核对）")
                b1, b2 = st.columns([1, 2])
                if doi:
                    b1.link_button("打开这篇论文 ↗", "https://doi.org/" + doi,
                                   key=f"ev_open_{idx}_{c['claim_id']}")
                elif title:
                    b2.caption("这篇没有论文编号，按题目去百度学术搜。")
                if chunk.get("text"):
                    with b2.expander("看这句话在原文里的位置（原句用【】框出来）"):
                        body = chunk["text"]
                        if quote and quote in body:
                            body = body.replace(quote, "【" + quote + "】", 1)
                        st.markdown(body[:1600])
                st.divider()
