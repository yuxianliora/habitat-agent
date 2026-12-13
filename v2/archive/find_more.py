r"""精确补检 + 给旧库 6 篇补 DOI。只输出元数据。

跑法：python v2\find_more.py
"""
from __future__ import annotations

import difflib
import json
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "habitat-v2/2.0 (research; local)"}
OLD_TITLES = [
    "Recovery of Logged Tropical Montane Rainforests as Potential Habitats for Hainan Gibbon",
    "Habitat restoration is the greatest challenge for population recovery of Hainan gibbons (Nomascus hainanus)",
    "Food plant diversity in different-altitude habitats of Hainan gibbons (Nomascus hainanus): Implications for conservation",
    "Multi-scale habitat drivers of Hainan gibbon distribution: Integrating macro-environmental and fine-scale ecological factors for targeted conservation",
    "Effects of ecological factors on the spatial distribution of food plants in the habitat of Hainan gibbons (Nomascus hainanus): Insights for conservation and habitat restoration",
    "Spatial Distribution of Food Plants and Influencing Factors in Altitudinally Varied Habitats of the Hainan Gibbon (Nomascus hainanus): Conservation and Habitat Restoration Insights",
]
QUERIES = [
    ("食源补植", "Hainan gibbon food plant restoration planting"),
    ("生境恢复", "Hainan gibbon habitat restoration"),
    ("补植方法", "enrichment planting degraded tropical forest restoration"),
    ("择伐恢复", "selective logging recovery tropical rainforest canopy"),
    ("树冠桥", "canopy bridge gibbon primate"),
    ("种群监测", "Hainan gibbon population monitoring recovery"),
]


def get(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() * 100


def oa_search(q: str, n: int = 5):
    url = ("https://api.openalex.org/works?search=" + urllib.parse.quote(q)
           + f"&per-page={n}&filter=type:article")
    data = get(url)
    out = []
    for w in data.get("results", []):
        src = ((w.get("primary_location") or {}).get("source") or {})
        out.append({
            "title": (w.get("title") or "").strip(),
            "year": w.get("publication_year"),
            "journal": src.get("display_name") or "",
            "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
            "authors": [a.get("author", {}).get("display_name", "") for a in w.get("authorships", [])][:3],
            "cited": w.get("cited_by_count"),
            "oa": (w.get("open_access") or {}).get("is_oa"),
            "oa_url": (w.get("open_access") or {}).get("oa_url") or "",
            "score": w.get("relevance_score"),
        })
    return out


def crossref_by_title(title: str):
    url = ("https://api.crossref.org/works?query.bibliographic=" + urllib.parse.quote(title)
           + "&rows=3&select=DOI,title,container-title,issued,author")
    data = get(url)
    best, best_s = None, 0
    for w in data.get("message", {}).get("items", []):
        t = (w.get("title") or [""])[0]
        s = sim(title, t)
        if s > best_s:
            best_s, best = s, w
    if not best:
        return None
    year = None
    if best.get("issued", {}).get("date-parts"):
        year = best["issued"]["date-parts"][0][0]
    return {
        "title": (best.get("title") or [""])[0],
        "year": year,
        "journal": (best.get("container-title") or [""])[0],
        "doi": best.get("DOI", ""),
        "match": round(best_s, 1),
        "authors": [f"{a.get('given','')} {a.get('family','')}".strip()
                    for a in (best.get("author") or [])][:3],
    }


def main() -> None:
    print("=" * 70)
    print("【一】旧库 6 篇补 DOI")
    for t in OLD_TITLES:
        try:
            r = crossref_by_title(t)
        except Exception as e:
            print(f"- 查询失败：{e}")
            continue
        time.sleep(0.4)
        if r and r["match"] >= 85:
            print(f"\n✓ 匹配 {r['match']}%")
            print(f"  {r['title'][:90]}")
            print(f"  {r['year']} | {r['journal']} | DOI {r['doi']}")
            print(f"  作者：{', '.join(r['authors'])}")
        else:
            print(f"\n? 未可靠匹配（最高 {r['match'] if r else 0}%）：{t[:70]}")

    print("\n" + "=" * 70)
    print("【二】精确补检（按相关性，不按引用）")
    seen = set()
    for label, q in QUERIES:
        print(f"\n--- {label}：{q}")
        try:
            rows = oa_search(q, 5)
        except Exception as e:
            print(f"  查询失败：{e}")
            continue
        time.sleep(0.4)
        for r in rows:
            key = (r["doi"] or r["title"]).lower()
            if not r["title"] or key in seen:
                continue
            seen.add(key)
            print(f"\n  相关度 {r['score']} | {r['year']} | {r['journal']} | 引用 {r['cited']} | OA={r['oa']}")
            print(f"  {r['title']}")
            print(f"  作者：{', '.join(r['authors'])}")
            print(f"  DOI：{r['doi'] or '无'} | {r['oa_url']}")


if __name__ == "__main__":
    main()
