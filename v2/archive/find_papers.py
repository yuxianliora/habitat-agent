r"""按主题查权威题录（Crossref + OpenAlex），只输出元数据，不下载全文。

跑法：python v2\find_papers.py
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "habitat-v2/2.0 (research; contact: local)"}


def get(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def openalex(query: str, n: int = 6):
    url = ("https://api.openalex.org/works?search=" + urllib.parse.quote(query)
           + f"&per-page={n}&sort=cited_by_count:desc"
           + "&select=id,doi,title,publication_year,authorships,primary_location,"
             "cited_by_count,open_access,type")
    data = get(url)
    out = []
    for w in data.get("results", []):
        auth = [a.get("author", {}).get("display_name", "") for a in w.get("authorships", [])][:3]
        src = ((w.get("primary_location") or {}).get("source") or {})
        out.append({
            "title": (w.get("title") or "").strip(),
            "year": w.get("publication_year"),
            "journal": src.get("display_name") or "",
            "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
            "url": w.get("doi") or w.get("id") or "",
            "authors": auth,
            "cited": w.get("cited_by_count"),
            "oa": (w.get("open_access") or {}).get("is_oa"),
            "oa_url": (w.get("open_access") or {}).get("oa_url") or "",
            "type": w.get("type"),
        })
    return out


def crossref(query: str, n: int = 6):
    url = ("https://api.crossref.org/works?query.bibliographic=" + urllib.parse.quote(query)
           + f"&rows={n}&select=DOI,title,author,container-title,issued,is-referenced-by-count,type")
    data = get(url)
    out = []
    for w in data.get("message", {}).get("items", []):
        auth = [f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in (w.get("author") or [])][:3]
        year = None
        if w.get("issued", {}).get("date-parts"):
            year = w["issued"]["date-parts"][0][0]
        out.append({
            "title": (w.get("title") or [""])[0],
            "year": year,
            "journal": (w.get("container-title") or [""])[0],
            "doi": w.get("DOI", ""),
            "url": "https://doi.org/" + w.get("DOI", ""),
            "authors": auth,
            "cited": w.get("is-referenced-by-count"),
            "oa": None,
            "oa_url": "",
            "type": w.get("type"),
        })
    return out


QUERIES = [
    ("绳索廊道/树冠桥", "Hainan gibbon canopy bridge rope corridor effectiveness"),
    ("食源补植/恢复", "Hainan gibbon food plant restoration planting experiment"),
    ("择伐/林分改造", "selective logging tropical montane rainforest restoration canopy structure"),
    ("封育/自然恢复", "natural regeneration enclosure tropical forest restoration long-term"),
    ("廊道通用证据", "arboreal mammal canopy bridge effectiveness fragmentation"),
    ("海南长臂猿生境恢复", "Nomascus hainanus habitat restoration conservation"),
]


def main() -> None:
    seen = set()
    for label, q in QUERIES:
        print(f"\n{'=' * 70}\n【{label}】{q}")
        rows = []
        for fn in (openalex, crossref):
            try:
                rows += fn(q)
            except Exception as e:
                print(f"  [warn] {fn.__name__} 失败：{e}")
            time.sleep(0.4)
        shown = 0
        for r in rows:
            doi = (r.get("doi") or "").lower()
            key = doi or r["title"].lower()[:60]
            if not r["title"] or key in seen:
                continue
            seen.add(key)
            shown += 1
            if shown > 6:
                break
            au = ", ".join(r["authors"]) or "作者未返回"
            print(f"\n[{shown}] {r['year']} | {r['journal'] or '期刊未返回'} | "
                  f"引用 {r['cited']} | OA={r['oa']}")
            print(f"    {r['title']}")
            print(f"    作者：{au}")
            print(f"    DOI：{r['doi'] or '无'}")
            print(f"    链接：{r['url']}")
            if r.get("oa_url"):
                print(f"    OA 全文：{r['oa_url']}")


if __name__ == "__main__":
    main()
