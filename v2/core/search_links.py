"""跳转检索器：只生成检索链接，不抓取、不下载。

为什么这么做：
- 知网/万方/维普没有稳定合法的公开 API；
- 爬虫会封、会变、有版权风险；
- 你要的是“点一下跳到搜索页，我自己下”，这个方案合法且长期可用。

注意：各库 URL 参数会变，全部做成模板，改配置不改代码。
下面的模板标注“待实测”，第一次用请点一遍确认能打开。
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import urllib.parse

from . import config

LOG_PATH = config.DATA_DIR / "search_log.jsonl"

# 只留中文付费库 + 百度学术兜底。
# 按用户要求：OpenAlex、Crossref、Google Scholar 不再作为检索入口。
# 说明：Crossref/OpenAlex 仍保留在 gate.py 里做 DOI 真假核验，但不产出检索结果。
DATABASES: list[dict] = [
    {
        "name": "知网",
        "template": "https://kns.cnki.net/kns8s/defaultresult/index?kw={q}",
        "paid": True,
        "note": "需机构账号；参数待实测",
    },
    {
        "name": "万方",
        "template": "https://s.wanfangdata.com.cn/paper?q={q}",
        "paid": True,
        "note": "需机构账号；参数待实测",
    },
    {
        "name": "维普",
        "template": "http://qikan.cqvip.com/Qikan/Search/Index?key={q}",
        "paid": True,
        "note": "需机构账号；参数待实测",
    },
    {
        "name": "百度学术",
        "template": "https://xueshu.baidu.com/s?wd={q}",
        "paid": False,
        "note": "免费索引；中文刊覆盖比英文库好，全文常需跳转",
    },
]


def build_query(keywords: list[str], year_from: int | None = None) -> str:
    q = " ".join(k.strip() for k in keywords if k.strip())
    if year_from:
        q += f" {year_from}-"
    return q


def build_links(query: str) -> list[dict]:
    q = urllib.parse.quote(query)
    return [
        {"name": d["name"], "url": d["template"].format(q=q),
         "paid": d["paid"], "note": d["note"]}
        for d in DATABASES
    ]


def log_search(query: str, databases: list[str], hits: int | None = None,
               note: str = "") -> dict:
    """记一笔检索。反证完整性、审计都靠这个账本。"""
    row = {
        "ts": dt.datetime.now().isoformat(timespec="seconds"),
        "query": query,
        "databases": databases,
        "hits": hits,          # None = 还没人工回填
        "note": note,
    }
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def read_log(limit: int = 200) -> list[dict]:
    if not LOG_PATH.exists():
        return []
    rows = []
    for line in LOG_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except Exception:
                continue
    return rows[-limit:]
