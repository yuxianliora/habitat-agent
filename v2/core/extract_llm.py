"""页面上的“上传即抽卡”：PDF → 页文本 → 模型按 PECO 抽卡 → 逐字校验 → 入图（待审）。

和命令行 llm_extract.py 的规则一致，区别只有两点：
1. API Key 由页面传入，不写进任何文件；
2. 返回逐段进度和丢弃原因，供界面显示。

模型只负责“候选”；原句是否逐字存在、措施/指标是否在清单里，由程序判。
"""
from __future__ import annotations

import hashlib
import re

from . import config, gate, llm_client
from .schema import EvidenceCard, quote_in_text

MAX_CHARS = 3200

MEASURES = [m["name"] for m in config.MEASURES]
OUTCOMES = sorted({p["target_indicator"] for p in config.PROBLEM_RULES} | {
    "适宜栖息地面积", "食源群系面积", "种群规模", "遗传多样性"})

SYSTEM = f"""你是科研证据抽取员。只从给定文本里抽证据，不补充任何外部知识。

硬规则：
1. quote 必须是原文的逐字复制，一个标点都不能改，不能跨句拼接，不能翻译。
2. measure 只能从这些里选；不是就直接填空字符串：
{MEASURES}
3. outcome 只能从这些里选；不是就填空字符串：
{OUTCOMES}
4. role 三选一：
   problem = 描述现状/问题，没有做措施
   recommendation = 作者提出的建议，没有实施效果数据
   effect = 真的实施了措施，并报告了效果
5. effect 只抄原文里的数字或比较结论；原文没写就填空字符串。禁止推算。
6. page 用文本里标注的页码。
7. 一段最多抽 5 张，宁少不滥。抽不出就返回空数组。

只输出 JSON：{{"cards":[{{"page":1,"quote":"...","measure":"","outcome":"","role":"problem","effect":"","site":"","years":null,"sample_size":null,"has_control":null,"note":"为什么这句算证据"}}]}}"""


def pdf_pages(data: bytes) -> list[dict]:
    """PDF 字节 → [{page, text}]。扫描件没有文字层，返回的 text 是空串。"""
    import fitz  # PyMuPDF

    doc = fitz.open(stream=data, filetype="pdf")
    try:
        return [{"page": i, "text": (p.get_text("text") or "")} for i, p in enumerate(doc, 1)]
    finally:
        doc.close()


def chunks(pages: list[dict], max_chars: int = MAX_CHARS) -> list[tuple[str, str]]:
    """把页文本拼成段，每段带页码标记，返回 (页码说明, 文本)。"""
    blocks, buf, size, span = [], [], 0, []

    def flush():
        nonlocal buf, size, span
        if buf:
            blocks.append((f"第 {span[0]}-{span[-1]} 页", "".join(buf)))
        buf, size, span = [], 0, []

    for p in pages:
        mark = f"\n【第 {p['page']} 页】\n"
        text = p.get("text") or ""
        if size + len(text) > max_chars and buf:
            flush()
        buf.append(mark + text)
        size += len(text) + len(mark)
        span.append(p["page"])
    flush()
    return blocks


def _doc_uid(data: bytes, title: str) -> str:
    h = hashlib.sha1(data).hexdigest()[:10] if data else hashlib.sha1(
        title.encode("utf-8")).hexdigest()[:10]
    stem = re.sub(r"\W+", "_", title)[:24]
    return f"doc:up_{stem}_{h}"


def extract(pages: list[dict], store, meta: dict, api_key: str = "",
            progress=None) -> dict:
    """抽卡并入库。返回 {kept, dropped, pages, chars, segments, error}。"""
    if api_key:
        config.LLM_API_KEY = api_key
        config.LLM_MODE = "openai"
    if not llm_client.available():
        return {"error": "模型未配置：请在左侧填入 DeepSeek API Key"}

    text_pages = [p for p in pages if (p.get("text") or "").strip()]
    if not text_pages:
        return {"error": "这份 PDF 没有可抽取的文字层（可能是扫描件）。先 OCR 再传。"}

    full = "\n".join(p["text"] for p in text_pages)
    blocks = chunks(text_pages)
    kept: list[dict] = []
    dropped: list[tuple[str, str]] = []

    for i, (label, text) in enumerate(blocks, 1):
        if progress:
            progress(i, len(blocks), label)
        data = llm_client.chat_json(SYSTEM, text, max_tokens=2600)
        if not data:
            dropped.append((f"{label} 模型无返回", ""))
            continue
        for c in data.get("cards") or []:
            q = (c.get("quote") or "").strip()
            ok, _ = quote_in_text(q, full)
            if not ok:
                dropped.append(("原句不在原文", q[:60]))
                continue
            if c.get("measure") and c["measure"] not in MEASURES:
                dropped.append(("措施不在清单", str(c["measure"])))
                continue
            if c.get("outcome") and c["outcome"] not in OUTCOMES:
                dropped.append(("指标不在清单", str(c["outcome"])))
                continue
            if not c.get("measure") and not c.get("outcome"):
                dropped.append(("既无措施也无指标", q[:60]))
                continue
            kept.append(c)

    title = (meta.get("title") or "").strip() or "未命名文献"
    doc_uid = _doc_uid(meta.get("raw") or b"", title)
    if kept:
        store.upsert_document({
            "uid": doc_uid, "title": title, "year": int(meta.get("year") or 0),
            "doi": meta.get("doi") or "", "source_type": meta.get("source_type") or "journal",
            "identity_status": "pending", "availability": "fulltext",
            "file": meta.get("file") or "",
        })

    patch = store.get_patch("patch:BWL-01")
    stored: list[dict] = []
    for c in kept:
        card = EvidenceCard(
            doc_id=doc_uid, quote=c["quote"], page=int(c.get("page") or 0),
            locator=f"第 {c.get('page')} 页",
            subject="海南长臂猿", measure=c.get("measure", ""),
            comparator="未报告", outcome=c.get("outcome", ""),
            evidence_role=c.get("role", "problem"),
            effect_value=c.get("effect", ""), effect_metric=c.get("outcome", ""),
            site=c.get("site") or "待核",
            years=c.get("years"), sample_size=c.get("sample_size"),
            has_control=c.get("has_control"),
            study_type="模型抽取（待人工确认）",
            source_type=meta.get("source_type") or "journal", title=title,
            year=int(meta.get("year") or 0),
            plot_id="", data_window="",
            confidence_label="合理推测",
            identity_status="pending", identity_reason="模型抽取，题录待核",
            availability="fulltext", status="pending", reviewer="",
            review_note=c.get("note", ""),
        )
        g3 = gate.gate3_applicability(card, patch) if patch else {"usable": True}
        if not g3.get("usable"):
            dropped.append(("适用关未过", c["quote"][:60]))
            continue
        eid = store.upsert_evidence(card)
        stored.append({
            "evidence_id": eid, "quote": c["quote"], "page": card.page,
            "measure": card.measure, "outcome": card.outcome,
            "role": card.evidence_role, "effect": card.effect_value,
            "note": card.review_note,
        })

    return {
        "pages": len(pages), "chars": len(full), "segments": len(blocks),
        "kept": stored, "dropped": dropped, "doc_uid": doc_uid, "title": title,
    }
