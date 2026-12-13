"""每条证据的出处：谁写的、发在哪本刊、哪年、原文哪一大段。

为什么要单独一层：库里只存了标题、DOI、年份，作者和期刊要去 Crossref 现取。
取一次就缓存在 data/meta_cache.json，之后秒开，不反复打外网。
"""
import json
import urllib.parse
import urllib.request

import config

_CACHE_PATH = config.DATA_DIR / "meta_cache.json"
_cache: dict | None = None


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            _cache = {}
    return _cache


def _save() -> None:
    try:
        _CACHE_PATH.write_text(json.dumps(_load(), ensure_ascii=False, indent=1),
                               encoding="utf-8")
    except Exception:
        pass


def crossref(doi: str) -> dict:
    """按 DOI 去 Crossref 问"谁写的、发在哪、哪年"。失败就返回空，不影响正文。"""
    if not doi:
        return {}
    key = doi.strip().lower()
    c = _load()
    if key in c:
        return c[key] or {}
    out: dict = {}
    try:
        u = "https://api.crossref.org/works/" + urllib.parse.quote(doi.strip())
        req = urllib.request.Request(
            u, headers={"User-Agent": "habitat-agent/1.0 (mailto:dev@example.com)"})
        m = json.load(urllib.request.urlopen(req, timeout=12))["message"]
        au = m.get("author") or []
        names = []
        for a in au[:8]:
            nm = " ".join(x for x in [(a.get("family") or ""), (a.get("given") or "")] if x).strip()
            if not nm:
                nm = (a.get("name") or "").strip()
            if nm:
                names.append(nm)
        if len(au) > 8:
            names.append("等 %d 人" % len(au))
        venue = ((m.get("container-title") or [""])[0] or "").strip()
        dp = ((m.get("published-print") or m.get("published-online")
               or m.get("issued") or {}).get("date-parts") or [[None]])[0]
        out = {"authors": "、".join(names), "venue": venue,
               "year": dp[0] if dp else None,
               "url": m.get("URL") or ("https://doi.org/" + doi.strip()),
               "publisher": m.get("publisher") or ""}
    except Exception:
        out = {}
    c[key] = out
    _save()
    return out


def doc_cite(store, doc_id: str) -> dict:
    lit = store.get_literature(doc_id) or {}
    doi = (lit.get("doi") or "").strip()
    extra = crossref(doi) if doi else {}
    title = (lit.get("title") or "").strip()
    title_zh = (lit.get("title_zh") or "").strip()
    return {
        "doc_id": doc_id,
        "title": title,
        "title_zh": title_zh,
        "doi": doi,
        "year": extra.get("year") or lit.get("year"),
        "authors": extra.get("authors") or "",
        "venue": extra.get("venue") or "",
        "url": extra.get("url") or (("https://doi.org/" + doi) if doi else ""),
        "source": lit.get("source") or "",
    }


def passage(store, chunk_id: str, start, end, quote: str, pad: int = 600) -> dict:
    """把引文所在的那一大段原文切出来，分成 前文 / 引文 / 后文 三段。

    前面加 pad 字、后面加 pad 字，读者能看到这句话在文章里前后说了什么，
    而不是孤零零一句。
    """
    ch = store.get_chunk(chunk_id) if chunk_id else None
    text = ((ch or {}).get("text") or "").strip()
    page = (ch or {}).get("page")
    section = (ch or {}).get("section") or ""
    if not text:
        return {"before": "", "hit": quote or "", "after": "",
                "page": page, "section": section, "total": 0}
    st = start if isinstance(start, int) else -1
    en = end if isinstance(end, int) else -1
    if not (0 <= st < en <= len(text)):
        k = text.find(quote) if quote else -1
        if k >= 0:
            st, en = k, k + len(quote)
    if not (0 <= st < en <= len(text)):
        head = text[: min(len(text), pad * 2)]
        return {"before": head, "hit": "", "after": "",
                "page": page, "section": section, "total": len(text)}
    a = max(0, st - pad)
    b = min(len(text), en + pad)
    return {"before": text[a:st], "hit": text[st:en], "after": text[en:b],
            "page": page, "section": section, "total": len(text)}
