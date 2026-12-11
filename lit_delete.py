"""删文献这件事单独放一个文件。

为什么不让网页直接调 graph.py 里的删除方法？因为线上那个进程是老代码起的，
旧的图数据库模块里还没有这个方法，网页拿到手是空的，就只能显示"删不了"。
这里不依赖那边：用同一个库文件自己连上去删，删完再让存储层把整库备份回云端。
"""
from __future__ import annotations

import pathlib
import sqlite3

import config


def _conn(store):
    """优先用存储层自己的连接函数，连不上就自己开一个。"""
    inner = getattr(store, "_inner", store)
    maker = getattr(inner, "_conn", None)
    if callable(maker):
        try:
            return maker()
        except Exception:  # noqa: BLE001
            pass
    return sqlite3.connect(str(config.SQLITE_PATH), timeout=15)


def delete(store, doc_id: str, remove_file: bool = False) -> dict:
    with _conn(store) as c:
        c.row_factory = sqlite3.Row
        row = c.execute("SELECT * FROM literature WHERE doc_id = ?", (doc_id,)).fetchone()
        if row is None:
            return {"ok": False, "msg": "库里没有这一篇"}
        n_claim = c.execute("SELECT COUNT(*) FROM claim WHERE doc_id = ?", (doc_id,)).fetchone()[0]
        n_chunk = c.execute("SELECT COUNT(*) FROM chunk WHERE doc_id = ?", (doc_id,)).fetchone()[0]
        for sql in ("DELETE FROM claim WHERE doc_id = ?",
                    "DELETE FROM chunk WHERE doc_id = ?",
                    "DELETE FROM literature_title_zh WHERE doc_id = ?"):
            try:
                c.execute(sql, (doc_id,))
            except sqlite3.OperationalError:
                pass                      # 老库没这张表就跳过，不影响删文献本身
        c.execute("DELETE FROM literature WHERE doc_id = ?", (doc_id,))
        c.commit()

    title = (row["title"] or "") if "title" in row.keys() else ""
    doc_path = (row["path"] or "") if "path" in row.keys() else ""
    removed = False
    if remove_file and doc_path:
        p = pathlib.Path(doc_path)
        try:
            if p.is_file() and p.parent.resolve() == pathlib.Path(config.DOC_DIR).resolve():
                p.unlink()
                removed = True
        except OSError:
            pass
    return {"ok": True, "title": title, "claims": n_claim, "chunks": n_chunk,
            "file_removed": removed}
