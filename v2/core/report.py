"""报告：从“建议”改成“有条件的证据结论”。

每条结论固定九项：结论、PECO、适用条件、效果量、见效时间、成本、风险、把握度、反证。
语气不写“必须、应当”，写“在……条件下，X 证据支持……；在……情况下可能无效”。
"""
from __future__ import annotations

import datetime as dt
import json
import re

from . import config, decide


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def _short(text: str, n: int = 60) -> str:
    t = (text or "").replace("\n", " ").strip()
    return t if len(t) <= n else t[:n] + "…"


def _judge_word(value, op, threshold) -> str:
    return "不达标" if decide._hit(value, op, threshold) else "达标"


def _reasons(card: dict) -> str:
    """兼容 Neo4j 读回来的 JSON 字符串和内存里的 list。"""
    raw = (card or {}).get("grade_reasons")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return raw
    if isinstance(raw, list):
        return "；".join(str(x) for x in raw)
    return ""


def _evidence_line(i: int, c: dict) -> str:
    return (f"{i}. “{c.get('quote', '')}”"
            f"（{c.get('title', '未标题')}，{c.get('year', '')}，{c.get('locator') or '位置未标'}；"
            f"来源类型 {c.get('source_type', '')}；置信 {c.get('confidence_label', '')}）")


def _peco(c: dict | None, fallback_measure: str, problem: str) -> str:
    if not c:
        return f"P=海南长臂猿；E={fallback_measure}；C=未报告；O={problem}"
    return (f"P={c.get('subject') or '未填'}；E={c.get('measure') or fallback_measure}；"
            f"C={c.get('comparator') or '未报告'}；O={c.get('outcome') or '未报告'}")


def _counter_text(cards: list[dict]) -> str:
    if not cards:
        return "未做反证检索（本条目还没有证据，先补证据）"
    for c in cards:
        cs = c.get("counter_search")
        if isinstance(cs, str):
            try:
                cs = json.loads(cs)
            except Exception:
                cs = {}
        if cs:
            dbs = "、".join(cs.get("databases") or []) or "未记"
            kws = "、".join(cs.get("keywords") or []) or "未记"
            hits = cs.get("hits")
            if hits is None:
                return f"搜了 {dbs}，关键词“{kws}”，命中数未回填（不能写成“没有反证”）"
            if int(hits) == 0:
                return f"搜了 {dbs}，关键词“{kws}”，0 条命中（是“没查到”，不等于“没有反证”）"
            return f"搜了 {dbs}，关键词“{kws}”，{hits} 条命中；需逐条比对"
    return "证据卡未记录反证检索，按“未检索”处理"


def render(patch: dict, row: dict, problems: list[dict], items: list[dict],
           coverage: dict, gaps: list[dict], run_id: str, doc_stats: dict | None = None,
           counter: dict | None = None) -> str:
    doc_stats = doc_stats or {}
    counter = counter or decide.counter_summary()

    lines: list[str] = []
    lines.append(f"# {patch.get('name', patch.get('uid'))} 生境修复方案")
    lines.append("")
    lines.append(f"> 生成时间：{_now()}　运行号：`{run_id}`　证据契约版本：{config.CARD_SCHEMA_VERSION}")
    lines.append("> 本报告只写“在什么条件下、几成把握、支持做什么”。不写“必须、应当”。")
    lines.append("")

    # ---- 覆盖条
    lines.append("## 证据覆盖条")
    lines.append("")
    lines.append(f"- 本地证据 **{coverage.get('local', 0)}** 条｜同林型 **{coverage.get('same_forest', 0)}** 条｜"
                 f"外推 **{coverage.get('external', 0)}** 条｜已驳回 **{coverage.get('rejected', 0)}** 条")
    lines.append(f"- 文献：真实 {doc_stats.get('total', 0)} 篇（全文 {doc_stats.get('fulltext', 0)} / "
                 f"摘要 {doc_stats.get('abstract', 0)} / 题录 {doc_stats.get('record', 0)}）"
                 f"｜演示 {doc_stats.get('demo', 0)} 篇")
    card_total = sum(len(it.get("evidence", [])) for it in items)
    card_done = 0
    for it in items:
        for c in it.get("evidence", []):
            cs = c.get("counter_search")
            if isinstance(cs, str):
                try:
                    cs = json.loads(cs)
                except Exception:
                    cs = {}
            if cs:
                card_done += 1
    lines.append(f"- 反证检索：检索账本 {counter.get('searches', 0)} 次（含历史跳转，"
                 f"不等于本报告做过反证）；证据卡级反证 **{card_done}/{card_total}** 张卡有记录")
    lines.append("")

    # ---- 监测现状
    lines.append("## 一、监测现状")
    lines.append("")
    lines.append("| 指标 | 数值 | 红线 | 判断 |")
    lines.append("|---|---|---|---|")
    for rule in config.PROBLEM_RULES:
        v = row.get(rule["indicator"])
        if v in (None, ""):
            continue
        lines.append(f"| {rule['indicator']} | {v}{rule['unit']} | "
                     f"{rule['op']} {rule['threshold']}{rule['unit']} | "
                     f"{_judge_word(v, rule['op'], rule['threshold'])} |")
    lines.append("")
    if problems:
        names = "、".join(p["name"] for p in problems)
        lines.append(f"本次判出 **{len(problems)}** 个问题：" + names)
    else:
        lines.append("本次没有指标越线。")
    lines.append("")

    # ---- 结论
    lines.append("## 二、结论（每条九项）")
    lines.append("")
    for idx, it in enumerate(items, 1):
        badge = {"正式建议": "🟢 正式建议", "参考": "🟡 参考", "无证据": "⚪ 无证据"}.get(it["status"], it["status"])
        lines.append(f"### {idx}. {it['problem']} → {it['measure']}")
        lines.append("")
        lines.append(f"**状态：{badge}**")
        lines.append("")
        ev0 = it["evidence"][0] if it["evidence"] else None
        if it["status"] == "无证据":
            lines.append(f"- **结论**：关于“{it['measure']}能否解决{it['problem']}”，当前图谱里没有可用证据，"
                         f"不能给出建议。")
        else:
            lines.append(f"- **结论**：在{it['condition']}条件下，{it['grade']}把握度证据支持"
                         f"“{it['measure']}”用于应对“{it['problem']}”；"
                         f"超出该条件时可能无效。")
        lines.append(f"- **PECO**：{_peco(ev0, it['measure'], it['problem'])}")
        lines.append(f"- **适用条件**：{it['condition']}")
        lines.append(f"- **效果量**：{it['effect']}" + ("（原文未报告，不补算）" if it["effect"] in ("未报告", "") else ""))
        lines.append(f"- **见效时间**：{it['time_to_effect']}")
        lines.append(f"- **成本**：{it['cost']}")
        lines.append(f"- **风险**：{it['risk']}")
        grade_note = _reasons(ev0 or {})
        lines.append(f"- **把握度**：{it['grade']}" + (f"（{grade_note}）" if grade_note else ""))
        pe = it.get("problem_evidence") or []
        if pe:
            lines.append(f"- **问题侧证据**：{len(pe)} 条支持“{it['problem']}”存在"
                         f"（{pe[0].get('title', '')}），仅用于诊断，不代表措施有效")
        lines.append(f"- **反证**：{_counter_text(it['evidence'])}")
        if it["evidence"]:
            lines.append("- **证据链**：")
            for i, c in enumerate(it["evidence"][:5], 1):
                lines.append("  " + _evidence_line(i, c))
        lines.append("")

    # ---- 缺口
    lines.append("## 三、缺口清单")
    lines.append("")
    if not gaps:
        lines.append("本次没有发现缺口。")
    else:
        for g in gaps:
            lines.append(f"- **{g['kind']}**｜{g['problem']}：{g['detail']}")
    lines.append("")

    # ---- 运行卡
    lines.append("## 四、运行卡")
    lines.append("")
    lines.append(f"- 规则版本：{config.CARD_SCHEMA_VERSION}")
    lines.append(f"- 问题规则：{len(config.PROBLEM_RULES)} 条；措施清单：{len(config.MEASURES)} 条")
    lines.append(f"- 监测行：{row.get('patch_id', '')} / {row.get('survey_date', '')}")
    lines.append(f"- 证据快照：本地 {coverage.get('local', 0)}、同林型 {coverage.get('same_forest', 0)}、"
                 f"外推 {coverage.get('external', 0)}")
    lines.append(f"- {config.describe()}")
    lines.append(f"- 模型：{config.LLM_MODE}")
    lines.append("")
    return "\n".join(lines)


def save(markdown: str, run_id: str, patch_id: str) -> str:
    p = config.REPORT_DIR / f"report_{run_id}_{patch_id}.md"
    p.write_text(markdown, encoding="utf-8")
    return str(p)


def bibtex(cards: list[dict]) -> str:
    """只导有题名和年份的，缺字段就留空，不编造作者和期刊。"""
    seen, out = set(), []
    for c in cards:
        key = (c.get("title"), c.get("year"), c.get("doc_id"))
        if key in seen:
            continue
        seen.add(key)
        title = c.get("title") or "untitled"
        year = c.get("year") or ""
        slug = re.sub(r"[^A-Za-z0-9]+", "", str(c.get("doc_id") or title))[:12] or "doc"
        out.append(
            "@misc{" + f"{slug}{year},\n"
            f"  title = {{{title}}},\n"
            f"  year = {{{year}}},\n"
            f"  note = {{来源类型：{c.get('source_type', '')}；可得性：{c.get('availability', '')}；证据号：{c.get('evidence_id', '')}}}\n"
            "}"
        )
    return "\n\n".join(out)
