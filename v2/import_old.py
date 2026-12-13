r"""把旧库里的文献元数据导入 v2。

只导元数据，不造正文：
- 旧库有正文块的 -> availability=abstract（目前只有摘要）
- 旧库没有正文的 -> availability=record（只有题录）
- 项目组合成演示文本 -> 跳过，不污染真实证据

跑法：python v2\import_old.py
"""
from __future__ import annotations

import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core.store import get_store   # noqa: E402

DB = ROOT.parent / "data" / "db" / "habitat.db"


def main() -> None:
    c = sqlite3.connect(str(DB))
    c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute("select * from literature")]

    store = get_store()
    imported, skipped = [], []
    for r in rows:
        title = (r.get("title") or "").strip()
        if "演示" in title or "合成" in title:
            skipped.append((r.get("doc_id"), title, "合成演示文本，不导入"))
            continue
        ch = c.execute("select count(*) n from chunk where doc_id=?", (r.get("doc_id"),)).fetchone()
        has_text = int(ch["n"]) > 0
        doc = {
            "uid": f"doc:{r.get('doc_id')}",
            "title": title,
            "year": int(r.get("year") or 0),
            "doi": (r.get("doi") or "").strip(),
            "source_type": "journal",
            "identity_status": "verified" if r.get("verify_status") == "verified" else "pending",
            "availability": "abstract" if has_text else "record",
            "file": r.get("path") or "",
        }
        store.upsert_document(doc)
        imported.append(doc)

    print(f"导入 {len(imported)} 条，跳过 {len(skipped)} 条")
    for d in imported:
        print(f"- {d['uid']}｜{d['availability']}｜{d['year']}｜{d['title'][:70]}")
    for s in skipped:
        print(f"- 跳过 {s[0]}｜{s[1][:50]}｜{s[2]}")
    print("\n图库统计：", store.stats())
    store.close()


if __name__ == "__main__":
    main()
