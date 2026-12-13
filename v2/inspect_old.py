r"""盘点旧库：到底几篇文献、几篇有正文。

跑法：python v2\inspect_old.py
"""
from __future__ import annotations

import pathlib
import sqlite3

DB = pathlib.Path(r"E:\海南长臂猿生境修复智能体\data\db\habitat.db")
DOCS = DB.parent.parent / "docs"

c = sqlite3.connect(str(DB))
c.row_factory = sqlite3.Row

print("== 表 ==")
print([r[0] for r in c.execute("select name from sqlite_master where type='table'")])

print("\n== 文献 ==")
lits = [dict(r) for r in c.execute("select * from literature")]
print(f"共 {len(lits)} 条")
for r in lits:
    cid = r.get("doc_id")
    ch = c.execute("select count(*) n, coalesce(sum(length(text)),0) chars from chunk where doc_id=?",
                   (cid,)).fetchone()
    cl = c.execute("select count(*) n from claim where doc_id=?", (cid,)).fetchone()
    print(f"- {cid}｜{r.get('title')}｜{r.get('year')}｜{r.get('verify_status')}"
          f"｜正文块 {ch['n']} 个 / {ch['chars']} 字｜claim {cl['n']} 条｜{r.get('path')}")

print("\n== docs 目录 ==")
for p in sorted(DOCS.glob("*")):
    print(f"- {p.name}｜{p.stat().st_size} 字节")

print("\n== 按文档汇总 ==")
for r in c.execute("""select doc_id, count(*) n, sum(length(text)) chars
                      from chunk group by doc_id order by chars desc"""):
    print(dict(r))
