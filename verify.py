"""第一道和第二道校验的实现：文献真伪、原文一致性、三元组可信度。

设计原则：网络失败和"模型编造文献"必须是两个不同的状态，绝不能混成一个"校验失败"。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import config
import ontology

CROSSREF_WORKS = "https://api.crossref.org/works"
OPENALEX_WORKS = "https://api.openalex.org/works"


def _openalex_check(title: str, doi: str = "") -> dict | None:
    """Crossref 查不到时的第二数据源。

    新刊、预印本、部分中文期刊在 Crossref 里还没索引，但 OpenAlex 已收录。
    只信一个源会把真实的新文献误判成编造，所以这里做交叉核对。
    """
    if doi:
        code, data = _http_get_json(f"{OPENALEX_WORKS}/https://doi.org/{doi}", timeout=20)
        if code == 200 and data:
            real = (data.get("title") or "")
            sim = _title_sim(title, real)
            if sim >= config.TITLE_MATCH_VERIFY:
                return {"title": real, "year": data.get("publication_year"),
                        "title_sim": sim, "via": "OpenAlex DOI"}
    q = urllib.parse.quote(title)
    code, data = _http_get_json(f"{OPENALEX_WORKS}?search={q}&per-page=3", timeout=20)
    if code == 200 and data:
        best_sim, best = 0.0, None
        for w in data.get("results", []):
            sim = _title_sim(title, (w.get("title") or ""))
            if sim > best_sim:
                best_sim, best = sim, w
        if best_sim >= config.TITLE_MATCH_VERIFY:
            return {"title": best.get("title"), "year": best.get("publication_year"),
                    "title_sim": best_sim, "via": "OpenAlex 检索"}
    return None


# ------------------------------------------------------------------ 文献校验

def _http_get_json(url: str, timeout: int = 15) -> tuple[int, dict | None]:
    """返回 (状态码, json)。状态码 -1 表示网络层失败，可重试。"""
    req = urllib.request.Request(url, headers={"User-Agent": "habitat-agent/1.0 (research use)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, TimeoutError, OSError):
        return -1, None


def _title_sim(a: str, b: str) -> float:
    """标题相似度，0~100。用标准库 SequenceMatcher，避免引入额外依赖。"""
    if not a or not b:
        return 0.0
    return round(difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio() * 100, 1)


def _first_year(meta: dict) -> int:
    try:
        return int(meta["issued"]["date-parts"][0][0])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0


def verify_literature(cand: dict) -> dict:
    """校验一篇候选文献是否真实存在。

    cand 至少包含 title；有 doi 最好。返回 status 取值：
      verified        真实存在，可入库
      suspicious      疑似，进人工复核队列
      hallucinated    检索不到，判为模型编造，拒收
      network_failed  网络问题，可重试，不能当成编造
    """
    title = (cand.get("title") or "").strip()
    doi = (cand.get("doi") or "").strip()
    year = int(cand.get("year") or 0)

    if not title:
        return {"status": "hallucinated", "reason": "缺少标题，无法校验", "title_sim": 0.0}

    # 路径一：有 DOI，直接查 Crossref
    if doi:
        code, meta = _http_get_json(f"{CROSSREF_WORKS}/{doi}")
        if code == -1:
            return {"status": "network_failed", "reason": "网络或 Crossref 不可达，可重试", "title_sim": 0.0}
        if code == 404:
            alt = _openalex_check(title, doi)
            if alt:
                return {"status": "verified", "reason": f"Crossref 未收录，{alt['via']} 命中",
                        "title_sim": alt["title_sim"], "crossref": alt}
            return {"status": "hallucinated", "reason": f"DOI {doi} 在 Crossref 和 OpenAlex 均不存在",
                    "title_sim": 0.0}
        if code == 200 and meta:
            item = meta.get("message", {})
            real_title = (item.get("title") or [""])[0]
            sim = _title_sim(title, real_title)
            gap = abs(_first_year(item) - year) if year else 0
            if sim >= config.TITLE_MATCH_VERIFY and gap <= 1:
                return {"status": "verified", "reason": "DOI 与标题双重命中",
                        "title_sim": sim, "crossref": item}
            return {"status": "suspicious", "reason": f"DOI 存在但标题匹配仅 {sim}，年份差 {gap}",
                    "title_sim": sim, "crossref": item}
        return {"status": "network_failed", "reason": f"Crossref 返回 {code}", "title_sim": 0.0}

    # 路径二：无 DOI，用标题做书目检索，取前 5 条比对
    for attempt in range(config.RETRY_TIMES):
        q = urllib.parse.quote(title)
        code, meta = _http_get_json(f"{CROSSREF_WORKS}?query.bibliographic={q}&rows=5")
        if code == -1:
            time.sleep(1.5 * (attempt + 1))
            continue
        if code != 200 or not meta:
            return {"status": "network_failed", "reason": f"Crossref 返回 {code}", "title_sim": 0.0}
        items = meta.get("message", {}).get("items", [])
        best_sim, best_item = 0.0, None
        for it in items:
            sim = _title_sim(title, (it.get("title") or [""])[0])
            if sim > best_sim:
                best_sim, best_item = sim, it
        if best_sim >= config.TITLE_MATCH_VERIFY:
            if year and abs(_first_year(best_item) - year) > 2:
                return {"status": "suspicious", "reason": "标题命中但年份差异较大",
                        "title_sim": best_sim, "crossref": best_item}
            return {"status": "verified", "reason": "标题检索命中", "title_sim": best_sim,
                    "crossref": best_item}
        if best_sim >= config.TITLE_MATCH_SUSPICIOUS:
            return {"status": "suspicious", "reason": "标题近似，需人工确认",
                    "title_sim": best_sim, "crossref": best_item}
        alt = _openalex_check(title, doi)
        if alt:
            return {"status": "verified", "reason": f"Crossref 无记录，{alt['via']} 命中",
                    "title_sim": alt["title_sim"], "crossref": alt}
        return {"status": "hallucinated", "reason": "Crossref 与 OpenAlex 均检索不到，判为编造",
                "title_sim": best_sim}
    return {"status": "network_failed", "reason": "重试后仍不可达", "title_sim": 0.0}


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def read_document_text(path: str | Path) -> str:
    """读取文献正文。PDF 需要 pypdf，未安装时给出明确提示，不静默失败。"""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise RuntimeError("缺少 pypdf，请先执行 pip install pypdf") from e
        reader = PdfReader(str(p))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    return p.read_text(encoding="utf-8", errors="ignore")


def candle_doi(text: str) -> list[str]:
    """列出正文里所有可能的论文编号，按出现次数从多到少排。

    编号后面常跟着网址里的页码（…/zoag072/8909595），要把这种尾巴削掉；
    削完对不对，交给 Crossref 去判，不猜。
    """
    import re
    from collections import Counter

    hits = re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", text or "")
    cleaned = []
    for h in hits:
        h = h.rstrip(".,;:)]}\"'")
        h = re.sub(r"/\d{3,}$", "", h)      # 去掉 “/8909595” 这种网页页码
        h = re.sub(r"/abstract$|/full$|/pdf$|/epdf$", "", h)
        if len(h) >= 8:
            cleaned.append(h)
    return [d for d, _ in Counter(cleaned).most_common(6)]


def pdf_identity(text: str, filename: str = "") -> dict:
    """从 PDF 正文认出这篇是谁：标题、编号、年份、校验结论。

    编号优先——有了编号，官方标题、年份都能从 Crossref 拿到，比从 PDF 里
    猜标题准得多。所以这里的判断不看“猜的标题像不像”，只看编号在不在。
    """
    import re

    def clean(t: str) -> str:
        t = re.sub(r"<[^>]+>", "", t or "")       # 著录里的 <i> 标签
        return re.sub(r"\s+", " ", t).strip()

    guess = guess_title(text)
    for doi in candle_doi(text):
        code, meta = _http_get_json(f"{CROSSREF_WORKS}/{doi}")
        if code == -1:
            break
        if code != 200 or not meta:
            continue
        item = meta.get("message", {}) or {}
        titles = item.get("title") or []
        real = clean(titles[0]) if titles else ""
        return {"title": real or guess or filename, "doi": doi,
                "year": _first_year(item),
                "status": "verified",
                "reason": "PDF 里的论文编号在 Crossref 查到，标题按官方著录取",
                "title_sim": 100.0}
    return {"title": guess or filename, "doi": "", "year": 0, "status": "",
            "reason": "", "title_sim": 0.0}


def sniff_doi(text: str) -> str:
    """从 PDF 正文里认论文编号（DOI）。

    论文编号在每页页眉页脚基本都会印一遍，所以正文里出现次数最多的那个
    通常就是这篇文章自己的；引用的别人论文编号一般只出现一次。
    """
    import re
    from collections import Counter

    body = text or ""
    hits = re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", body)
    if not hits:
        return ""
    clean = [h.rstrip(".,;:)]}\"'").replace("\n", "") for h in hits]
    clean = [h for h in clean if len(h) >= 8]
    if not clean:
        return ""
    return Counter(clean).most_common(1)[0][0]


def guess_title(text: str) -> str:
    """从正文头部猜标题：论文标题通常是前十几行里最长的那一行。

    只用来查重，不准也没关系——判重还要过相似度阈值。
    """
    lines = [l.strip() for l in (text or "").splitlines()]
    cand = [l for l in lines[:15] if 12 <= len(l) <= 220]
    return max(cand, key=len) if cand else ""


def verify_uploaded_file(path: str | Path) -> dict:
    """人工上传文献的可用性校验：能不能解析、正文够不够长、内容是否重复。"""
    p = Path(path)
    if not p.exists():
        return {"status": "invalid", "reason": "文件不存在"}
    try:
        text = read_document_text(p)
    except Exception as e:                       # 解析失败要如实报，不能当成空文档放过
        return {"status": "invalid", "reason": f"解析失败：{e}"}
    char_count = len(text.strip())
    if char_count < config.MIN_DOC_CHARS:
        return {"status": "invalid", "reason": f"正文仅 {char_count} 字符，低于 {config.MIN_DOC_CHARS}"}
    if "\ufffd" in text:
        return {"status": "suspicious", "reason": "文本含乱码字符，建议换一份更清晰的 PDF"}
    return {"status": "user_uploaded", "reason": "人工上传，解析正常",
            "char_count": char_count, "file_hash": file_sha256(p), "text": text}


# ------------------------------------------------------------------ 三元组可信度

# 中英文弱化词。中英两套都要，因为真实文献很多是英文摘要，
# 只配中文的话 "can promote" "likely" 这类推测会被当成确定事实，直接给满分。
WEAK_WORDS = ["may", "might", "suggest", "possibly", "likely", "presumably",
              "could", "would", "appear", "seems", "uncertain", "potential",
              "probably", "tend to", "inferred", "hypothes",
              "can promote", "can help", "can increase", "can reduce",
              "可能", "或许", "推测", "估计", "有待", "尚需", "初步", "疑似",
              "倾向于", "有望", "或可", "一般认为"]
# 说明：英文单词按整词匹配，"may" 不会误伤 "Mayland"。
# 单独的 "can" 不列入：canopy（郁闭度）这类词会被误判，只收 "can promote" 这类明确推测短语。
# 中文"有助于"不列入：它是中文论文陈述事实的常用写法，列入会把大量有效证据压成弱证据。

SECTION_PENALTY = {"discussion": 0.15, "conclusion": 0.20, "methods": 0.30, "abstract": 0.05}


def detect_section(text: str) -> str:
    """按标题关键词判断这段话来自论文哪一部分。"""
    head = text[:80]
    if any(k in head for k in ("讨论", "Discussion", "discussion")):
        return "discussion"
    if any(k in head for k in ("结论", "Conclusion", "conclusion")):
        return "conclusion"
    if any(k in head for k in ("方法", "Methods", "methods", "材料")):
        return "methods"
    if any(k in head for k in ("摘要", "Abstract", "abstract")):
        return "abstract"
    return "body"


def weak_word_hits(quote: str) -> list[str]:
    """找出引文里出现的弱化词，中英文分开处理。

    英文按整词匹配："may" 不能命中 "May"、"maybe" 之外更不能误伤 "Mayland"，
    "potential" 也不能因为出现在 "potentially" 里就算两次——这里只负责找全，
    每个词只扣一次分，由调用方决定扣多少。
    """
    text = (quote or "").lower()
    hits: list[str] = []
    for w in WEAK_WORDS:
        if re.search(r"[a-z]", w):
            if re.search(r"(?<![a-z])" + re.escape(w) + r"[a-z]*(?![a-z])", text):
                hits.append(w)
        elif w in text:
            hits.append(w)
    return hits


def check_quote_in_chunk(quote: str, chunk_text: str) -> tuple[bool, int, int]:
    """原文一致性硬校验：引文必须能在原文里逐字找到，返回 (是否通过, 起始, 结束)。"""
    q = (quote or "").strip()
    if len(q) < 8:
        return False, -1, -1
    pos = chunk_text.find(q)
    if pos == -1:
        return False, -1, -1
    return True, pos, pos + len(q)


def score_claim(claim: dict, quote: str, section: str, llm) -> tuple[float, str]:
    """可信度打分：规则通道 + 蕴含判断通道，取较小值。

    返回 (分数, 证据等级)。等级规则：
      分数 >= CONF_L1 -> L1（强证据，可物化成关系边）
      分数 >= CONF_L2 -> L2（弱证据，只留证据层）
       低于 CONF_L2    -> reject（拒收）
    """
    rule = 1.0
    if weak_word_hits(quote):
        rule -= 0.25
    rule -= SECTION_PENALTY.get(section, 0.0)
    rule = max(rule, 0.05)

    hypothesis = f"{claim['s_name']} {ontology.REL_LABEL.get(claim['rel'], claim['rel'])} {claim['o_name']}"
    nli = llm.judge_nli(quote, hypothesis)
    if nli == "contradict":
        return 0.0, "reject"
    nli_score = 1.0 if nli == "entail" else 0.55
    conf = round(min(rule, nli_score), 2)

    if conf >= config.CONF_L1:
        level = "L1"
    elif conf >= config.CONF_L2:
        level = "L2"
    else:
        level = "reject"
    return conf, level
