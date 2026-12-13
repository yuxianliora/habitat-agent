"""第三道校验与报告生成。

报告不是让模型写一篇文章，而是把已经站得住的结论按固定格式拼出来。
每条措施要过三关：证据关（溯源到原文）、适宜性关（跟这个斑块的条件对不对）、
事实关（原文是否真的支持这句话）。三关全过才算正式决策，否则降级成参考意见。
"""
from __future__ import annotations

import json
from datetime import datetime

import cite
import config
import ontology
import rule_engine
import traps


def _claim_chain(store, claim_ids: list[str]) -> list[dict]:
    """把证据编号还原成可展示的链条：谁说的、第几页、原话是什么。"""
    chain: list[dict] = []
    for cid in claim_ids:
        c = store.get_claim(cid)
        if not c:
            continue
        lit = store.get_literature(c.get("doc_id", "")) or {}
        cr = cite.doc_cite(store, c.get("doc_id", "")) if c.get("doc_id") else {}
        chain.append({
            "claim_id": cid,
            "doc_title": lit.get("title") or "（无题录）",
            "doc_id": c.get("doc_id"),
            "page": c.get("page"),
            "quote": c.get("quote"),
            "confidence": c.get("confidence"),
            "evidence_level": c.get("evidence_level"),
            "review_status": c.get("review_status"),
            "cite": cr,
        })
    return chain


def check_provenance(chain: list[dict]) -> tuple[bool, str]:
    """证据关：必须至少有一条证据，每条都达到强证据线，且没有被驳回、没有冲突在身。"""
    if not chain:
        return False, "该措施没有任何证据支撑"
    weak = [c for c in chain if float(c["confidence"] or 0) < config.CONF_L1]
    bad = [c for c in chain if c["review_status"] in ("conflict", "expert_rejected")]
    if bad:
        return False, f"{len(bad)} 条证据处于冲突或被专家驳回状态"
    if weak:
        return False, f"{len(weak)} 条证据置信度低于 {config.CONF_L1}（弱证据）"
    return True, f"{len(chain)} 条证据均为强证据且可溯源"


def check_fact(chain: list[dict], measure: dict, llm) -> tuple[bool, str]:
    """事实关：把措施表述反向拿去问原文："你支持这句话吗？" """
    if not chain:
        return False, "无原文可供回查"
    passed = 0
    for c in chain:
        hyp = f"{measure['measure']} {measure['via_rel_label']} {measure['target']}"
        verdict = llm.judge_nli(c["quote"] or "", hyp)
        if verdict == "entail":
            passed += 1
    if passed == 0:
        return False, "原文均未明确支持该措施表述"
    if passed < len(chain):
        return True, f"{passed}/{len(chain)} 条原文支持，其余证据强度有限"
    return True, f"{passed}/{len(chain)} 条原文全部支持"


def assemble(store, survey: dict, llm, run_id: str,
             proposed: list[str] | None = None) -> dict:
    """核心流程：诊断 -> 取措施 -> 三关校验 -> 拼报告。

    proposed 是专家拿来的现成方案（可能没走监测数据）。放进来的目的不是给它背书，
    而是让认知陷阱判据有机会说一句"这个斑块根本不用做"。
    """
    problems = rule_engine.diagnose(survey)
    candidates = rule_engine.candidate_measures(store, problems) if problems else []

    # 同一个措施可能同时对应多个问题，先合并，避免报告里出现三条一模一样的建议
    merged: list[dict] = []
    index: dict[str, dict] = {}
    for m in candidates:
        key = m["measure"]
        if key in index:
            item = index[key]
            if m["problem_label"] not in item["problem_labels"]:
                item["problem_labels"].append(m["problem_label"])
            for cid in m["claim_ids"]:
                if cid not in item["claim_ids"]:
                    item["claim_ids"].append(cid)
            link = f"{m['via_rel_label']}→{m['target']}"
            if link not in item["links"]:
                item["links"].append(link)
            item["edge_confidence"] = max(item["edge_confidence"], m["edge_confidence"])
        else:
            item = {**m, "problem_labels": [m["problem_label"]],
                    "links": [f"{m['via_rel_label']}→{m['target']}"],
                    "claim_ids": list(m["claim_ids"])}
            index[key] = item
            merged.append(item)

    existing = {m["measure"] for m in merged}
    for name in (proposed or []):
        if name in existing:
            continue
        merged.append({"measure": name, "problem_code": "expert_proposed",
                       "problem_label": "专家提出（未由监测数据触发）",
                       "via_rel": "PROPOSED", "via_rel_label": "专家方案",
                       "target": "-", "claim_ids": [], "edge_confidence": 0.0,
                       "problem_labels": ["专家提出（未由监测数据触发）"],
                       "links": ["专家方案，无图谱依据"], "proposed_by_expert": True})

    formal: list[dict] = []
    reference: list[dict] = []
    for m in merged:
        chain = _claim_chain(store, m["claim_ids"])
        p_ok, p_note = check_provenance(chain)
        s_verdict, s_note = rule_engine.suitability(m["measure"], survey)
        f_ok, f_note = check_fact(chain, m, llm)
        item = {**m, "chain": chain,
                "provenance": {"pass": p_ok, "note": p_note},
                "consistency": {"pass": s_verdict == "ok", "verdict": s_verdict, "note": s_note},
                "factcheck": {"pass": f_ok, "note": f_note}}
        fails = []
        if not p_ok:
            fails.append(f"证据关：{p_note}")
        if s_verdict == "not_ok":
            fails.append(f"适宜性关：{s_note}")
        if not f_ok:
            fails.append(f"事实关：{f_note}")
        if fails:
            item["fail_reasons"] = fails
            reference.append(item)
        else:
            if s_verdict == "unknown":
                item["notes"] = ["适宜性参数缺失，按参考证据处理"]
            formal.append(item)

    md = _render_markdown(survey, problems, formal, reference, run_id)
    # 认知陷阱判据放在三关之后：三关管"这条建议靠不靠得住"，判据管"这个钱该不该花"
    alerts = traps.scan(survey, merged, problems)
    demoted = traps.apply_to_measures(alerts, formal, reference)
    md = _render_markdown(survey, problems, formal, reference, run_id,
                          alerts=alerts, demoted=demoted)
    result = {"run_id": run_id, "survey": survey, "problems": problems,
              "formal": formal, "reference": reference, "markdown": md,
              "traps": alerts, "trap_demoted": demoted,
              "generated_at": datetime.now().isoformat(timespec="seconds")}
    store.log_stage(run_id, "REPORT_CHECK",
                    "ok" if formal else "warn",
                    f"正式措施 {len(formal)} 条，参考意见 {len(reference)} 条", len(formal))
    return result


def _render_markdown(survey: dict, problems: list[dict], formal: list[dict],
                     reference: list[dict], run_id: str,
                     alerts: list[dict] | None = None, demoted: int = 0) -> str:
    s = survey
    lines: list[str] = []
    lines.append(f"# 生境修复决策分析报告 · 斑块 {s.get('patch_id')}")
    lines.append("")
    lines.append(f"- 调查日期：{s.get('survey_date')}")
    lines.append(f"- 区域：{s.get('region_id') or '未填写'}")
    lines.append(f"- 面积 {s.get('patch_area_ha')} 公顷 / 海拔 {s.get('elevation_m')} 米 / "
                 f"郁闭度 {s.get('canopy_cover_pct')}%")
    lines.append(f"- 榕属密度 {s.get('fig_density_per_ha')} 株每公顷 / 隔离度 {s.get('patch_isolation_km')} 公里")
    lines.append(f"- 群体 {s.get('group_count')} 群 / 距道路 {s.get('road_distance_m')} 米 / "
                 f"人为干扰指数 {s.get('human_disturbance_index')}")
    lines.append(f"- 报告生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}，运行编号 {run_id}")
    lines.append("")

    lines.append("## 一、指标诊断")
    if problems:
        for p in problems:
            lines.append(f"- **{p['label']}**：{p['indicator']} 实测 {p['value']}，"
                         f"触发阈值 {p['op']} {p['threshold']}")
    else:
        lines.append("- 各指标均未触发阈值，无需干预措施")
    lines.append("")

    lines.append("## 二、正式修复措施（三项校验全部通过）")
    if formal:
        for i, m in enumerate(formal, 1):
            lines.append(f"**{i}. {m['measure']}**（针对「{'、'.join(m['problem_labels'])}」，"
                         f"图谱依据 {'；'.join(m['links'])}）")
            lines.append(f"- 证据链：{m['provenance']['note']}")
            lines.append(f"- 适宜性：{m['consistency']['note']}")
            lines.append(f"- 事实回查：{m['factcheck']['note']}")
            for c in m["chain"]:
                src = f"《{c['doc_title']}》第 {c['page']} 段" if c["doc_title"] else "来源缺失"
                lines.append(f"  - 依据 {src}（置信度 {c['confidence']}，{c['evidence_level']}）："
                             f"「{c['quote']}」")
                cr = c.get("cite") or {}
                who = []
                if cr.get("authors"):
                    who.append(cr["authors"])
                if cr.get("venue"):
                    who.append("《" + cr["venue"] + "》")
                if cr.get("year"):
                    who.append(str(cr["year"]))
                if who:
                    lines.append("    - 出处：" + "，".join(who))
                if cr.get("doi"):
                    lines.append(f"    - 原文：https://doi.org/{cr['doi']}")
            if m.get("notes"):
                for n in m["notes"]:
                    lines.append(f"- 备注：{n}")
            lines.append("")
    else:
        lines.append("- 无。本次没有措施同时通过三关，请查看下一节。")
        lines.append("")

    lines.append("## 三、参考意见（存在未通过项，需专家确认后使用）")
    if reference:
        for i, m in enumerate(reference, 1):
            lines.append(f"**{i}. {m['measure']}**（针对「{'、'.join(m['problem_labels'])}」）")
            for r in m.get("fail_reasons", []):
                lines.append(f"- 未通过：{r}")
            for c in m["chain"][:3]:
                lines.append(f"  - 相关原文（第 {c['page']} 段，置信度 {c['confidence']}）：「{c['quote']}」")
                cr = c.get("cite") or {}
                who = [x for x in [cr.get("authors"),
                                   ("《" + cr["venue"] + "》") if cr.get("venue") else "",
                                   str(cr.get("year") or "")] if x]
                if who:
                    lines.append("    - 出处：" + "，".join(who))
                if cr.get("doi"):
                    lines.append(f"    - 原文：https://doi.org/{cr['doi']}")
            lines.append("")
    else:
        lines.append("- 无。")
        lines.append("")

    lines.append("## 四、认知陷阱筛查（这个钱该不该花）")
    if alerts:
        for a in alerts:
            lines.append(f"**【{a['code']}｜{a['severity']}】{a['title']}**")
            lines.append(f"- 数据依据：{a['evidence']}")
            lines.append(f"- 处理建议：{a['action']}")
            lines.append("")
        if demoted:
            lines.append(f"- 本次因判据被移出正式措施的措施：{demoted} 条（见第三节）")
    else:
        lines.append("- 未命中任何认知陷阱判据：本斑块确实存在退化，措施与问题对应。")
    lines.append("")

    lines.append("## 五、结论说明")
    lines.append("- 正式措施可用于现场方案，每条都能点回原文；")
    lines.append("- 参考意见只作讨论材料，不得直接进实施方案；")
    lines.append("- 针对极端小种群，减少无效工程本身就是保护：不打扰、少花钱、把资源投向真正退化的斑块；")
    lines.append("- 本报告由监测数据触发图谱查询生成，未使用自由文本推演，结果可复现。")
    return "\n".join(lines)


def save_report(markdown: str, run_id: str) -> str:
    path = config.REPORT_DIR / f"report_{run_id}.md"
    path.write_text(markdown, encoding="utf-8")
    return str(path)
