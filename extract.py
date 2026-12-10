"""文献分块与三元组抽取。

分块的目的：让每条证据都能定位到具体段落，引用时能说清"出自第几段、第几个字符"。
一份 PDF 拆成上百段，某一段出问题只回退那一段，不用重跑整篇。
"""
from __future__ import annotations

import re

import config
import ontology
import verify


def split_into_chunks(doc_id: str, text: str) -> list[dict]:
    """一段一块。超长段落再按句号切，保证每块都不超过 MAX_CHUNK_CHARS。

    文本文件没有真实页码，page 就用段落序号，引用时如实写成"第 N 段"。
    """
    text = re.sub(r"\r\n?", "\n", text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[dict] = []
    seq = 1

    def emit(body: str, idx: int) -> None:
        body = body.strip()
        if not body:
            return
        chunks.append({
            "chunk_id": f"{doc_id}_c{idx:03d}",
            "doc_id": doc_id,
            "page": idx,
            "seq": idx,
            "section": verify.detect_section(body),
            "text": body,
        })

    for para in paragraphs:
        if len(para) <= config.MAX_CHUNK_CHARS:
            emit(para, seq)
            seq += 1
            continue
        buf = ""
        for sent in re.split(r"(?<=[。！？.!?])", para):
            if len(buf) + len(sent) > config.MAX_CHUNK_CHARS:
                emit(buf, seq)
                seq += 1
                buf = ""
            buf += sent
        emit(buf, seq)
        seq += 1
    return chunks


def extract_from_chunk(chunk: dict, llm, run_id: str) -> list[dict]:
    """从一块文本里抽候选三元组。这里只做抽取和原文一致性初筛，打不打分交给下一步。"""
    raw = llm.extract_triples(chunk["text"], context=chunk.get("section", "body"))
    out: list[dict] = []
    for t in raw:
        quote = (t.get("quote") or "").strip()
        base = {"chunk_id": chunk["chunk_id"], "page": chunk["page"],
                "section": chunk.get("section", "body"),
                "doc_id": chunk["doc_id"], "run_id": run_id}
        # 硬校验一：引文必须能在这一块原文里逐字找到
        ok, start, end = verify.check_quote_in_chunk(quote, chunk["text"])
        if not ok:
            out.append({**t, **base, "char_start": -1, "char_end": -1,
                        "confidence": 0.0, "evidence_level": "reject",
                        "review_status": "expert_rejected",
                        "reject_reason": "引文无法在原文中定位，疑似模型改写"})
            continue
        # 硬校验二：实体类型必须能落到本体上
        s_type, s_name = ontology.canonical_of(t["s_name"])
        o_type, o_name = ontology.canonical_of(t["o_name"])
        out.append({"s_name": s_name, "s_type": s_type, "rel": t["rel"],
                    "o_name": o_name, "o_type": o_type, "quote": quote,
                    **base, "char_start": start, "char_end": end})
    return out
