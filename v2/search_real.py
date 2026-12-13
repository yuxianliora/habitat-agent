r"""按生境修复措施检索真实文献，生成“下载清单”。

只查开放库（OpenAlex），不抓全文、不绕付费墙。
中文库没有公开接口，只生成检索页链接，题录由你点开看。

跑法：python v2\search_real.py
输出：v2\data\candidates.csv、v2\data\下载清单.md
"""
from __future__ import annotations

import csv
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import search_links   # noqa: E402

OUT_CSV = ROOT / "data" / "candidates.csv"
OUT_MD = ROOT / "data" / "下载清单.md"

TOPICS = [
    ("廊道", ["Hainan gibbon canopy bridge", "Hainan gibbon artificial corridor",
              "arboreal bridge primate conservation"]),
    ("补植", ["Hainan gibbon food plant restoration", "food plant planting gibbon habitat",
              "Ficus restoration gibbon food"]),
    ("择伐与改造", ["selective logging tropical montane rainforest Hainan",
                    "logged forest recovery Hainan gibbon"]),
    ("封育与更新", ["natural regeneration tropical forest Hainan",
                    "enclosure forest regeneration Hainan"]),
    ("种群与监测", ["Nomascus hainanus population home range",
                    "Hainan gibbon monitoring survey"]),
]

KEY = re.compile(r"gibbon|Nomascus|Hainan|rainforest|tropical forest|restoration|"
                 r"corridor|canopy bridge|food plant|Ficus|reforestation", re.I)


def fetch(query: str, per_page: int = 8) -> list[dict]:
    q = urllib.parse.quote(query)
    url = (f"https://api.openalex.org/works?search={q}&per-page={per_page}"
           f"&mailto=research@example.org")
    try:
        with urllib.request.urlopen(url, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data.get("results") or []
    except Exception as e:
        print(f"[warn] {query} 检索失败：{e}")
        return []


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


def authors(w: dict) -> str:
    names = [a.get("author", {}).get("display_name", "") for a in (w.get("authorships") or [])]
    names = [n for n in names if n]
    return ", ".join(names[:3]) + (" 等" if len(names) > 3 else "")


def oa_url(w: dict) -> str:
    best = w.get("best_oa_location") or {}
    return best.get("pdf_url") or best.get("landing_page_url") or (w.get("open_access") or {}).get("oa_url") or ""


def main() -> None:
    seen: dict[str, dict] = {}
    for topic, queries in TOPICS:
        print(f"\n== {topic} ==")
        for q in queries:
            for w in fetch(q):
                title = (w.get("title") or "").strip()
                if not title or not KEY.search(title):
                    continue
                doi = (w.get("doi") or "").replace("https://doi.org/", "").strip()
                key = doi.lower() if doi else norm_title(title)
                if key in seen:
                    continue
                seen[key] = {
                    "主题": topic,
                    "标题": title,
                    "年份": w.get("publication_year") or "",
                    "期刊": ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or "",
                    "作者": authors(w),
                    "DOI": doi,
                    "OA全文": oa_url(w),
                    "OpenAlex": w.get("id") or "",
                    "被引": w.get("cited_by_count") or 0,
                }
                print(f"  + {w.get('publication_year')}｜{title[:80]}")
            time.sleep(0.2)

    rows = sorted(seen.values(), key=lambda r: (r["主题"], -(r["年份"] or 0)))
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["标题"])
        writer.writeheader()
        writer.writerows(rows)

    lines = ["# 海南长臂猿生境修复 · 文献下载清单", "",
             f"共 {len(rows)} 条，按措施分组。英文条目可直接点 DOI 或 OA 全文；中文条目在每节末尾的检索页里自己看题录。",
             "", "> 说明：清单只证明“这些文献存在且题录可查”，不等于“已经读过、够格当证据”。下载后还要过三道关。", ""]
    for topic, _ in TOPICS:
        group = [r for r in rows if r["主题"] == topic]
        if not group:
            continue
        lines += [f"## {topic}", ""]
        for i, r in enumerate(group, 1):
            lines.append(f"### {i}. {r['标题']}")
            lines.append("")
            lines.append(f"- 作者：{r['作者'] or '未列'}")
            lines.append(f"- 年份 / 期刊：{r['年份']} / {r['期刊'] or '未列'}")
            if r["DOI"]:
                lines.append(f"- DOI：https://doi.org/{r['DOI']}")
            else:
                lines.append("- DOI：未收录（按题名去中文库或出版社找）")
            if r["OA全文"]:
                lines.append(f"- 开放全文：{r['OA全文']}")
            links = [f"[DOI 页](https://doi.org/{r['DOI']})"] if r["DOI"] else []
            links.append(f"[OpenAlex]({r['OpenAlex']})")
            links.append("[Google Scholar](https://scholar.google.com/scholar?q="
                         + urllib.parse.quote(r['标题']) + ")")
            lines.append("- 入口：" + "｜".join(links))
            lines.append("")
        # 中文库检索页
        kw = f"{topic} 海南长臂猿"
        lines.append(f"**中文库检索（题录自己看）**")
        for l in search_links.build_links(kw):
            lines.append(f"- [{l['name']}]({l['url']})")
        lines.append("")

    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n写出：{OUT_CSV}")
    print(f"写出：{OUT_MD}")
    print(f"共 {len(rows)} 条")


if __name__ == "__main__":
    main()
