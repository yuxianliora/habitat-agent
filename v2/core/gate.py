"""三道关。

第一关 资料关：这篇文献是不是真的存在。
第二关 证据关：原话在不在、是不是这个意思。
第三关 适用关：PECO 对不对得上、离本地多远、反证搜没搜、把握度几档。

铁律：网络失败、模型没配、判不出来，一律返回“未完成/待人工”，
绝不把“没查成”写成“假”，也不把“没查到反证”写成“没有反证”。
"""
from __future__ import annotations

import difflib
import json
import urllib.error
import urllib.parse
import urllib.request

from . import config
from .schema import EvidenceCard, compute_grade, migration_level, quote_in_text

UA = {"User-Agent": "habitat-v2/2.0 (research use)"}


def _get_json(url: str, timeout: int = 12) -> tuple[int, dict | None]:
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return -1, None   # -1 = 网络不可达，不是 404


def _title_sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, (a or "").lower().strip(),
                                   (b or "").lower().strip()).ratio() * 100


def _clean_doi(doi: str) -> str:
    d = (doi or "").strip().lower()
    for p in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(p):
            d = d[len(p):]
    return d.strip()


def gate1_identity(doi: str = "", title: str = "", source_type: str = "journal",
                   year: int = 0) -> dict:
    """返回 identity_status（verified/pending）和理由。"""
    doi = _clean_doi(doi)
    if doi:
        code, data = _get_json(f"https://api.crossref.org/works/{urllib.parse.quote(doi)}")
        if code == 200 and data:
            return {"identity_status": "verified", "reason": "Crossref 命中 DOI", "title_sim": 100}
        if code == 404:
            code2, data2 = _get_json(f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi)}")
            if code2 == 200 and data2:
                return {"identity_status": "verified", "reason": "OpenAlex 命中 DOI", "title_sim": 100}
            if code2 == -1:
                return {"identity_status": "pending", "reason": "Crossref 未命中，OpenAlex 网络不可达，待人工核验", "title_sim": 0}
            return {"identity_status": "pending", "reason": "两个库都未命中 DOI，待人工核验", "title_sim": 0}
        if code == -1:
            return {"identity_status": "pending", "reason": "网络不可达，未完成核验", "title_sim": 0}
        return {"identity_status": "pending", "reason": f"Crossref 返回 {code}，未完成核验", "title_sim": 0}

    # 中文、学位论文、报告：不因为不在 Crossref 就判假，但必须有题名和年份
    if source_type in ("thesis", "report", "policy", "news") or any("\u4e00" <= c <= "\u9fff" for c in (title or "")):
        if title and year:
            return {"identity_status": "pending",
                    "reason": "中文/灰文献：题录齐全，待人工签字确认", "title_sim": 0}
        return {"identity_status": "pending",
                "reason": "中文/灰文献：缺题名或年份，无法核验", "title_sim": 0}

    if not title:
        return {"identity_status": "pending", "reason": "没有题名，无法核验", "title_sim": 0}
    q = urllib.parse.quote(title)
    code, data = _get_json(
        f"https://api.crossref.org/works?query.bibliographic={q}&rows=5&select=title,DOI")
    if code == -1 or data is None:
        return {"identity_status": "pending", "reason": "网络不可达，未完成核验", "title_sim": 0}
    best = 0.0
    for it in (data.get("message", {}).get("items") or []):
        for t in (it.get("title") or []):
            best = max(best, _title_sim(title, t))
    threshold = getattr(config, "TITLE_MATCH_VERIFY", 90)
    if best >= threshold:
        return {"identity_status": "verified", "reason": f"Crossref 题名相似度 {best:.0f}", "title_sim": best}
    return {"identity_status": "pending",
            "reason": f"Crossref 最高相似度 {best:.0f}，未达 90，待人工核验", "title_sim": best}


def gate2_evidence(quote: str, chunk_text: str, judge=None) -> dict:
    """quote 逐字查；judge 是两个独立模型各判一次的函数。"""
    ok, pos = quote_in_text(quote, chunk_text)
    if not ok:
        return {"passed": False, "quote_ok": False,
                "verdicts": [], "reasons": ["原话在原文中找不到，直接退回"]}
    if judge is None:
        return {"passed": None, "quote_ok": True, "verdicts": [],
                "reasons": ["逐字命中；语义关未跑（未配置模型），待人工确认"]}
    v1 = judge(quote, chunk_text)
    v2 = judge(quote, chunk_text)
    verdicts = [v1, v2]
    if v1 == v2 == "支持":
        return {"passed": True, "quote_ok": True, "verdicts": verdicts,
                "reasons": ["逐字命中；两个模型都判支持"]}
    if "不支持" in verdicts:
        return {"passed": False, "quote_ok": True, "verdicts": verdicts,
                "reasons": ["逐字命中，但至少一个模型判不支持，退回"]}
    return {"passed": None, "quote_ok": True, "verdicts": verdicts,
            "reasons": ["逐字命中；两个模型不一致或判不出，待人工"]}


def gate3_applicability(card: EvidenceCard, patch: dict,
                        counter_search: dict | None = None) -> dict:
    reasons: list[str] = []

    # 1) PECO 匹配
    subj = (card.subject or "").strip()
    peco_subject_ok = ("海南长臂猿" in subj) or ("hainanus" in subj.lower()) or ("hainan gibbon" in subj.lower())
    measure_names = {m["name"] for m in config.MEASURES}
    peco_measure_ok = card.measure in measure_names
    # 现状/问题证据不挂具体措施，重点是把问题钉死，不要求措施字段
    if card.evidence_role == "problem":
        peco_measure_ok = True
    # 现状类指标：不直接对应措施，但必须能入图并被报告引用
    outcome_names = {p["target_indicator"] for p in config.PROBLEM_RULES} | {
        "适宜栖息地面积", "食源群系面积", "种群规模", "遗传多样性"}
    peco_outcome_ok = card.outcome in outcome_names

    if not peco_subject_ok:
        reasons.append(f"对象不是海南长臂猿（{subj or '未填'}），属于其他物种证据")
    if not peco_measure_ok:
        reasons.append(f"措施“{card.measure}”不在第一版生境修复清单内")
    if not peco_outcome_ok:
        reasons.append(f"结果指标“{card.outcome}”不在监测指标清单内")

    # 2) 迁移距离
    level = migration_level(card.site, card.subject, patch)
    card.migration_level = level
    if level == 0:
        reasons.append("同斑块证据，迁移距离 0")
    elif level == 1:
        reasons.append("同林型、不同斑块，迁移距离 1")
    elif level == 2:
        reasons.append("同物种、不同地点，迁移距离 2")
    else:
        reasons.append("其他物种或无法归位，迁移距离 3")

    # 3) 反证检索完整性
    cs = counter_search if counter_search is not None else (card.counter_search or {})
    counter_complete = bool(cs.get("databases")) and bool(cs.get("keywords")) and ("hits" in cs)
    if not counter_complete:
        reasons.append("反证检索记录不完整：缺库、缺关键词或缺命中数")
    elif int(cs.get("hits") or 0) == 0:
        reasons.append(f"反证检索：{len(cs.get('databases', []))} 个库、0 条命中（是‘没查到’，不是‘没有’）")
    else:
        reasons.append(f"反证检索：{len(cs.get('databases', []))} 个库、{cs.get('hits')} 条命中")

    # 4) 把握度
    grade, grade_reasons = compute_grade(card)
    card.grade = grade
    card.grade_reasons = reasons + grade_reasons

    return {
        "peco_subject_ok": peco_subject_ok,
        "peco_measure_ok": peco_measure_ok,
        "peco_outcome_ok": peco_outcome_ok,
        "migration_level": level,
        "counter_complete": counter_complete,
        "grade": grade,
        "reasons": card.grade_reasons,
        "usable": peco_subject_ok and peco_measure_ok and peco_outcome_ok and level <= 2,
    }


def run_all_gates(card: EvidenceCard, chunk_text: str, patch: dict,
                  judge=None, counter_search: dict | None = None) -> dict:
    g1 = {"identity_status": card.identity_status, "reason": card.identity_reason}
    if card.title:
        g1 = gate1_identity(doi="", title=card.title, source_type=card.source_type,
                            year=card.year)
        card.identity_status = g1["identity_status"]
        card.identity_reason = g1["reason"]
    g2 = gate2_evidence(card.quote, chunk_text, judge=judge)
    g3 = gate3_applicability(card, patch, counter_search=counter_search)
    return {"gate1": g1, "gate2": g2, "gate3": g3,
            "passed": bool(g2.get("passed")) and g3["usable"] and card.identity_status in ("verified", "pending")}
