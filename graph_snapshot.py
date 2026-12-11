"""快照式持久化：SQLite 当工作库，Postgres 当保险柜。

为什么不直接把所有 SQL 改写成 Postgres：那要把建表语句、占位符、UPSERT 全翻一遍，
改动面太大、回归风险高。换个思路——把"整个工作目录"当成一个对象存进云端，
启动先取回、写入后存回，行为完全不变，却真正做到了重启不丢。

存两样东西：data/db/habitat.db（证据层与知识层）、data/docs（上传的原文）。
报告和日志不存，它们能重算。
"""
from __future__ import annotations

import io
import os
import ssl
import time
import zipfile
from urllib.parse import urlparse

import config

SNAP_ID = "habitat"
FLUSH_MIN_INTERVAL = 3.0     # 两次上传最小间隔（秒），防止连续写入把库打爆
_WRITE_PREFIX = ("add_", "upsert_", "update_", "set_", "materialize", "delete_", "seed_", "clear_")


def _dsn() -> str:
    return str(getattr(config, "PERSIST_URL", "") or "")


def enabled() -> bool:
    return bool(_dsn())


def _connect():
    import pg8000.dbapi as pg

    u = urlparse(_dsn())
    ctx = ssl.create_default_context()
    return pg.connect(
        user=u.username,
        password=u.password,
        host=u.hostname,
        port=u.port or 5432,
        database=(u.path or "/postgres").lstrip("/"),
        ssl_context=ctx,
        timeout=15,
    )


def _ensure(conn) -> None:
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS habitat_snapshot (
            id text PRIMARY KEY,
            updated_at timestamptz NOT NULL DEFAULT now(),
            data bytea NOT NULL
        )
    """)
    conn.commit()


def _pack() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        db = config.SQLITE_PATH
        if db.exists():
            z.write(db, "db/habitat.db")
        for p in sorted(config.DOC_DIR.glob("*")):
            if p.is_file():
                z.write(p, f"docs/{p.name}")
    return buf.getvalue()


def pull(force: bool = False) -> tuple[bool, str]:
    """把云端快照取回来。本地已有更新数据时不覆盖，避免把刚跑的东西冲掉。"""
    if not enabled():
        return False, "未配置持久库"
    try:
        conn = _connect()
        _ensure(conn)
        cur = conn.cursor()
        cur.execute("SELECT data FROM habitat_snapshot WHERE id=%s", (SNAP_ID,))
        row = cur.fetchone()
        conn.close()
    except Exception as exc:  # noqa: BLE001
        return False, f"连不上持久库：{exc}"

    if not row:
        return False, "云端还没有快照"

    local_db = config.SQLITE_PATH
    if local_db.exists() and not force:
        return False, "本地已有数据库，跳过还原"

    data = row[0]
    if isinstance(data, memoryview):
        data = data.tobytes()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if name == "db/habitat.db":
                local_db.parent.mkdir(parents=True, exist_ok=True)
                local_db.write_bytes(z.read(name))
            elif name.startswith("docs/"):
                config.DOC_DIR.mkdir(parents=True, exist_ok=True)
                (config.DOC_DIR / name.split("/", 1)[1]).write_bytes(z.read(name))
    _repair_paths(local_db)
    return True, f"已从云端还原（{len(data) / 1024:.0f} KB）"


def _repair_paths(db_path) -> None:
    """容器重建后代码目录可能换了一处，库里的绝对路径要跟着改。

    只按文件名重挂，找不到同名文件的条目保持原样——宁可显示"仅题录"，也不硬编一个路径。
    """
    import sqlite3
    from pathlib import Path

    try:
        con = sqlite3.connect(db_path)
        rows = con.execute(
            "SELECT doc_id, path FROM literature WHERE path IS NOT NULL AND path <> ''").fetchall()
        for doc_id, path in rows:
            if Path(path).exists():
                continue
            cand = config.DOC_DIR / Path(path).name
            if cand.exists():
                con.execute("UPDATE literature SET path=? WHERE doc_id=?", (str(cand), doc_id))
        con.commit()
        con.close()
    except Exception:  # noqa: BLE001
        pass


def push() -> tuple[bool, str]:
    if not enabled():
        return False, "未配置持久库"
    blob = _pack()
    try:
        conn = _connect()
        _ensure(conn)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO habitat_snapshot (id, data) VALUES (%s, %s) "
            "ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data, updated_at=now()",
            (SNAP_ID, blob))
        conn.commit()
        conn.close()
    except Exception as exc:  # noqa: BLE001
        return False, f"上传失败：{exc}"
    return True, f"已存回云端（{len(blob) / 1024:.0f} KB）"


class SnapshotStore:
    """包一层：读操作原样转发，写操作结束后顺手把整库存回云端。"""

    backend = "sqlite+snapshot"

    def __init__(self, inner):
        self._inner = inner
        self._last = 0.0
        self._dirty = False       # 有写入还没传上去
        self.last_error = ""

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr
        if not name.startswith(_WRITE_PREFIX):
            # 读操作之前先把欠着的快照补上。
            # 连续写入会受 3 秒间隔限制，最后一次写入必须靠后续读取带出去，
            # 否则重启拉到的就是中间状态。
            if self._dirty:
                self._flush()
            return attr
        # 读方法（list_/get_）不落盘；写方法调用后同步一次快照
        def wrapped(*args, **kwargs):
            result = attr(*args, **kwargs)
            self._dirty = True
            self._flush()
            return result
        return wrapped

    def _flush(self) -> None:
        now = time.monotonic()
        if now - self._last < FLUSH_MIN_INTERVAL:
            return                # 暂时不上传，_dirty 保持 True，等下一次写或读再补
        self._last = now
        ok, msg = push()
        if ok:
            self._dirty = False
        self.last_error = "" if ok else msg

    def flush_now(self) -> tuple[bool, str]:
        self._last = time.monotonic()
        return push()

    def delete_literature(self, doc_id: str, remove_file: bool = False) -> dict:
        """删文献是写操作，必须显式转出来：删完立刻回存云端，否则重启又回来了。"""
        result = self._inner.delete_literature(doc_id, remove_file=remove_file)
        self._dirty = True
        self.flush_now()
        return result
