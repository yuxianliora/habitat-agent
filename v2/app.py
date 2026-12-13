r"""一屏界面：问一块地出报告，传一篇 PDF 建库。

跑法（在项目根）：
    $env:PYTHONPATH='E:\pylibs'
    streamlit run v2\app.py

Key 只在内存里用：页面上填，刷新即失，不写文件、不进仓库。
"""
from __future__ import annotations

import datetime as dt
import pathlib
import sys

import streamlit as st

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import config, decide, extract_llm, report, search_links  # noqa: E402
from core.store import get_store                                    # noqa: E402

st.set_page_config(page_title="海南长臂猿生境修复", page_icon="🌿", layout="wide")


@st.cache_resource
def _store():
    return get_store()


def _doc_stats(store) -> dict:
    return store.doc_stats()


def _badge(status: str) -> str:
    return {"正式建议": "🟢 正式建议", "参考": "🟡 参考", "无证据": "⚪ 无证据"}.get(status, status)


def _grade_icon(g: str) -> str:
    return {"高": "🟢", "中": "🟡", "低": "🟠", "极低": "🔴"}.get(g, "⚪")


def _key_box() -> None:
    """模型钥匙：填了就用，不落盘。"""
    with st.sidebar:
        st.subheader("模型钥匙")
        k = st.text_input(
            "DeepSeek API Key", type="password", key="ui_key",
            help="只在本次会话内存里用，不写文件、不进仓库。换设备或刷新页面要重新输入。",
        )
        if k.strip():
            config.LLM_API_KEY = k.strip()
            config.LLM_MODE = "openai"
            st.success("已接入：抽卡用这把 key")
        elif config.LLM_API_KEY:
            st.info("已从服务端配置读到 key，可以直接抽卡")
        else:
            st.warning("没填 key：能看已有库、能出报告，不能抽新文献")
        st.divider()
        st.caption(config.describe())


def run_one(store, patch_name: str, rows: list[dict]) -> dict:
    patch = next(p for p in config.PATCHES if p["name"] == patch_name)
    row = next((r for r in rows if r.get("patch_id") == patch["uid"].split(":")[-1]), None)
    if row is None:
        return {"error": f"监测表里没有 {patch_name} 这一行"}
    problems = decide.diagnose(row)
    items = decide.build_items(store, store.get_patch(patch["uid"]), problems)
    coverage = store.coverage()
    gaps = decide.gaps_of(items)
    run_id = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    md = report.render(store.get_patch(patch["uid"]), row, problems, items,
                       coverage, gaps, run_id, doc_stats=_doc_stats(store))
    return {"patch": patch, "row": row, "problems": problems, "items": items,
            "coverage": coverage, "gaps": gaps, "markdown": md, "run_id": run_id}


def render_coverage(cov: dict, docs: dict, counter: dict) -> None:
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("本地证据", cov.get("local", 0))
    c2.metric("同林型", cov.get("same_forest", 0))
    c3.metric("外推", cov.get("external", 0))
    c4.metric("已驳回", cov.get("rejected", 0))
    c5.metric("反证回填", f"{int(counter.get('rate', 0) * 100)}%")
    st.caption(f"真实文献 {docs.get('total', 0)} 篇（全文 {docs.get('fulltext', 0)} / "
               f"摘要 {docs.get('abstract', 0)} / 题录 {docs.get('record', 0)}）"
               f"｜演示 {docs.get('demo', 0)} 篇"
               f"｜检索 {counter.get('searches', 0)} 次，回填 {counter.get('filled', 0)} 次")


def render_table(items: list[dict]) -> None:
    rows = []
    for it in items:
        rows.append({
            "问题": it["problem"],
            "措施": it["measure"],
            "状态": it["status"],
            "把握度": it["grade"],
            "迁移距离": it.get("migration_level"),
            "效果量": it["effect"],
            "证据数": len(it["evidence"]),
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)


def render_cards(store, items: list[dict]) -> None:
    for i, it in enumerate(items, 1):
        with st.container(border=True):
            st.subheader(f"{i}. {it['problem']} → {it['measure']}")
            if it["status"] == "无证据":
                st.markdown(f"**状态：{_badge(it['status'])}**")
                st.warning(f"当前图谱没有可用证据。建议先搜：{it.get('search_hint', '')}")
                st.markdown(f"**结论**：关于“{it['measure']}能否解决{it['problem']}”，当前图谱没有可用证据，"
                            f"不能给出建议。")
            else:
                st.markdown(f"**状态：{_badge(it['status'])}　{_grade_icon(it['grade'])} 把握度 {it['grade']}**")
                st.markdown(f"**结论**：在{it['condition']}条件下，{it['grade']}把握度证据支持"
                            f"“{it['measure']}”用于应对“{it['problem']}”；超出该条件时可能无效。")
            pe = it.get("problem_evidence") or []
            if pe:
                with st.expander(f"问题侧证据（{len(pe)} 条）：证明问题存在，不等于措施有效"):
                    for c in pe:
                        st.markdown(f"> {(c.get('quote') or '')[:300]}")
                        st.caption(f"{c.get('title', '')}（{c.get('year', '')}，"
                                   f"{c.get('locator') or '位置未标'}）")
            st.markdown(f"**效果量**：{it['effect']}　|　**见效**：{it['time_to_effect']}　|　"
                        f"**成本**：{it['cost']}　|　**风险**：{it['risk']}")
            if it["evidence"]:
                with st.expander(f"证据链（{len(it['evidence'])} 条）与批注"):
                    for c in it["evidence"][:5]:
                        st.markdown(f"> {c.get('quote', '')}")
                        st.caption(f"{c.get('title', '')}（{c.get('year', '')}，"
                                   f"{c.get('locator') or '位置未标'}）｜来源 {c.get('source_type', '')}"
                                   f"｜可得性 {c.get('availability', '')}｜置信 {c.get('confidence_label', '')}")
                        reasons = c.get("grade_reasons")
                        if isinstance(reasons, str):
                            st.caption(f"把握度理由：{reasons}")
                        key = c["evidence_id"]
                        note = st.text_input("驳回理由（一句就够）", key=f"note_{key}")
                        if st.button("驳回这条", key=f"rej_{key}"):
                            if not note.strip():
                                st.error("驳回必须写理由，否则系统记不住为什么。")
                            else:
                                store.annotate(key, "rejected", "我", note.strip())
                                st.success("已驳回，下次回答会避开。")
                                st.rerun()


def render_gaps(gaps: list[dict]) -> None:
    if not gaps:
        st.success("本次没有发现缺口。")
        return
    for g in gaps:
        st.markdown(f"- **{g['kind']}**｜{g['problem']}：{g['detail']}")


def render_search(patch_name: str) -> None:
    with st.expander("找不到证据？去知网/万方/维普搜，自己下，系统只记账"):
        kw = st.text_input("检索词", value=f"{patch_name} 生境修复", key="search_kw")
        links = search_links.build_links(kw)
        cols = st.columns(2)
        for i, l in enumerate(links):
            with cols[i % 2]:
                st.link_button(f"{l['name']}｜{'付费' if l['paid'] else '免费'}", l["url"])
                st.caption(l["note"])
        if st.button("记一笔本次检索", key="log_search"):
            search_links.log_search(kw, [l["name"] for l in links], hits=None,
                                    note="手工跳转检索，命中数待回填")
            st.success("已记入检索账本。命中数回填后，反证完整率才会算数。")


def page_ask(store) -> None:
    rows = decide.load_survey()
    names = [p["name"] for p in config.PATCHES]

    c1, c2, c3, c4 = st.columns([1, 3, 1, 1])
    patch_name = c1.selectbox("斑块", names)
    c2.text_input("你要问什么", value="这块地现在该修什么？")
    run = c3.button("生成修复方案", type="primary", use_container_width=True)
    gap_only = c4.button("只看缺口", use_container_width=True)

    if run or gap_only:
        st.session_state["result"] = run_one(store, patch_name, rows)
        st.session_state["gap_only"] = bool(gap_only and not run)

    res = st.session_state.get("result")
    if not res:
        st.info("选一个斑块，点“生成修复方案”。")
        render_search(patch_name)
        return
    if res.get("error"):
        st.error(res["error"])
        return

    counter = decide.counter_summary()
    render_coverage(res["coverage"], _doc_stats(store), counter)
    st.divider()

    if st.session_state.get("gap_only"):
        st.header("缺口清单")
        render_gaps(res["gaps"])
        render_search(patch_name)
        return

    st.header("结论")
    if st.toggle("表格视图", value=False):
        render_table(res["items"])
    else:
        render_cards(store, res["items"])

    st.divider()
    st.header("缺口清单")
    render_gaps(res["gaps"])

    with st.expander("导出与运行卡"):
        st.download_button("下载 Markdown 报告", res["markdown"],
                           file_name=f"report_{res['run_id']}.md", mime="text/markdown")
        cards = [c for it in res["items"] for c in it["evidence"]]
        st.download_button("下载 BibTeX", report.bibtex(cards),
                           file_name=f"evidence_{res['run_id']}.bib", mime="text/plain")
        st.code(f"运行号 {res['run_id']}\n{config.describe()}", language="text")

    render_search(patch_name)


def page_upload(store) -> None:
    st.caption("一篇 PDF 进来：抽文本 → 模型按 PECO 抽卡 → 程序逐字校验原句 → 入图待审。"
               "点“采纳”之后才会进报告。")

    up = st.file_uploader("把 PDF 拖进来", type=["pdf"])
    c1, c2, c3 = st.columns([3, 1, 2])
    title = c1.text_input("题名（照 PDF 首页抄）", key="up_title")
    year = c2.number_input("年份", min_value=1900, max_value=2100, value=2025, step=1, key="up_year")
    doi = c3.text_input("DOI（没有就空着）", key="up_doi")

    if up is not None and st.button("开始抽卡", type="primary"):
        data = up.getvalue()
        bar = st.progress(0.0, text="解析 PDF…")
        try:
            pages = extract_llm.pdf_pages(data)
        except Exception as e:
            bar.empty()
            st.error(f"PDF 打不开：{e}")
            return

        def prog(i: int, n: int, label: str) -> None:
            bar.progress(min(i / max(n, 1), 1.0), text=f"抽第 {i}/{n} 段（{label}）")

        res = extract_llm.extract(
            pages, store,
            {"title": title or pathlib.Path(up.name).stem, "year": int(year), "doi": doi,
             "source_type": "journal", "file": up.name, "raw": data},
            config.LLM_API_KEY, progress=prog,
        )
        bar.empty()
        st.session_state["up_res"] = res
        if not res.get("error"):
            st.session_state["result"] = None  # 库变了，旧报告作废

    res = st.session_state.get("up_res")
    if res:
        if res.get("error"):
            st.error(res["error"])
        else:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("页数", res["pages"])
            m2.metric("文字", f"{res['chars']:,}")
            m3.metric("抽到并通过校验", len(res["kept"]))
            m4.metric("丢弃", len(res["dropped"]))
            if res["kept"]:
                st.success(f"已入库 {len(res['kept'])} 条，状态“待审”。在下面逐条采纳后才会进报告。")
            else:
                st.warning("一条都没过校验。多半是这份 PDF 没有可抽的措施/指标句，换一篇或换问法。")
            if res["dropped"]:
                with st.expander(f"丢弃明细（{len(res['dropped'])} 条）"):
                    for reason, snippet in res["dropped"][:40]:
                        st.markdown(f"- **{reason}**｜{snippet or '—'}")

    st.divider()
    pend = store.list_pending(limit=120) if hasattr(store, "list_pending") else []
    st.subheader(f"待审证据（{len(pend)} 条）")
    if not pend:
        st.caption("没有待审证据。上传并抽卡后会出现在这里。")
        return
    for c in pend:
        with st.container(border=True):
            st.markdown(f"> {(c.get('quote') or '')[:300]}")
            st.caption(f"{c.get('title', '')}（{c.get('year', '')}，{c.get('locator') or '位置未标'}）"
                       f"｜{c.get('measure') or '—'} → {c.get('outcome') or '—'}"
                       f"｜角色 {c.get('evidence_role', '')}｜效果量 {c.get('effect_value') or '未报告'}")
            b1, b2, b3 = st.columns([1, 1, 3])
            eid = c["evidence_id"]
            if b1.button("采纳", key=f"ok_{eid}", type="primary"):
                store.annotate(eid, "approved", "我", "")
                st.rerun()
            note = b3.text_input("驳回理由", key=f"rn_{eid}", label_visibility="collapsed",
                                 placeholder="驳回要写一句理由")
            if b2.button("驳回", key=f"no_{eid}"):
                if not note.strip():
                    st.error("驳回必须写理由，否则系统记不住为什么。")
                else:
                    store.annotate(eid, "rejected", "我", note.strip())
                    st.rerun()


def main() -> None:
    try:
        store = _store()
    except Exception as e:
        st.error(f"连不上库：{e}")
        st.stop()

    st.title("🌿 海南长臂猿生境修复 · 证据决策")
    st.caption("每条结论带 PECO、效果量、迁移距离、把握度和反证；没有证据就写没有证据。")
    _key_box()

    tab_ask, tab_up = st.tabs(["问这块地（出报告）", "传文献（建库）"])
    with tab_ask:
        page_ask(store)
    with tab_up:
        page_upload(store)


if __name__ == "__main__":
    main()
