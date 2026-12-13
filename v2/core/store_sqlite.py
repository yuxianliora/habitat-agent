r"""SQLite 后端：接口与 Neo4jStore 保持一致，供 Streamlit 云端使用（云端没有 Neo4j）。

设计取舍：实体整体存 JSON（payload），只把要查的字段单独建列。
好处是加字段不用改表，坏处是不能用 SQL 做复杂图查询——第一版够用。
"""
from __future__ import annotations

import json
import pathlib
import sqlite3

from . import config
from .schema import EvidenceCard

_KINDS = {
    "Patch": "uid", "Group": "uid", "Tree": "uid", "Measure": "uid",
    "Problem": "uid", "Indicator": "uid", "Document": "uid",
}


class SQLiteStore:
    def __init__(self, path: str | pathlib.Path | None = None):
        self.path = str(path or (config.DATA_DIR / "v2.db"))
        pathlib.Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    def _init(self) -> None:
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS kv (
                kind TEXT NOT NULL, uid TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (kind, uid));
            CREATE TABLE IF NOT EXISTS evidence (
                evidence_id TEXT PRIMARY KEY, doc_id TEXT, status TEXT, grade TEXT,
                migration_level INTEGER, source_type TEXT, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_ev_doc ON evidence(doc_id);
            CREATE INDEX IF NOT EXISTS idx_ev_status ON evidence(status);
            CREATE TABLE IF NOT EXISTS decisions (
                measure_uid TEXT NOT NULL, problem_uid TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (measure_uid, problem_uid));
            CREATE TABLE IF NOT EXISTS links (
                evidence_id TEXT NOT NULL, patch_uid TEXT NOT NULL,
                PRIMARY KEY (evidence_id, patch_uid));
            """)

    # ------------------------------------------------------------ 基础实体
    def _put(self, kind: str, uid: str, payload: dict) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO kv(kind,uid,payload) VALUES(?,?,?) "
                      "ON CONFLICT(kind,uid) DO UPDATE SET payload=excluded.payload",
                      (kind, uid, json.dumps(payload, ensure_ascii=False)))

    def upsert_patch(self, p: dict) -> None:
        self._put("Patch", p["uid"], p)

    def upsert_group(self, g: dict) -> None:
        self._put("Group", g["uid"], g)

    def upsert_tree(self, t: dict) -> None:
        self._put("Tree", t["uid"], t)

    def upsert_measure(self, m: dict) -> None:
        self._put("Measure", m["uid"], m)

    def upsert_problem(self, p: dict, indicator_uid: str) -> None:
        self._put("Problem", p["uid"], p)
        self._put("Indicator", indicator_uid, {"uid": indicator_uid,
                                               "name": p.get("target_indicator", "")})

    def upsert_document(self, doc: dict) -> str:
        self._put("Document", doc["uid"], doc)
        return doc["uid"]

    # ------------------------------------------------------------ 证据
    def upsert_evidence(self, card: EvidenceCard) -> str:
        d = card.to_dict()
        with self._conn() as c:
            c.execute(
                "INSERT INTO evidence(evidence_id,doc_id,status,grade,migration_level,source_type,payload) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(evidence_id) DO UPDATE SET "
                "doc_id=excluded.doc_id,status=excluded.status,grade=excluded.grade,"
                "migration_level=excluded.migration_level,source_type=excluded.source_type,"
                "payload=excluded.payload",
                (d["evidence_id"], d.get("doc_id", ""), d.get("status", "pending"),
                 d.get("grade", "极低"), int(d.get("migration_level") or 0),
                 d.get("source_type", "journal"),
                 json.dumps(d, ensure_ascii=False)))
        return d["evidence_id"]

    def link_evidence_patch(self, evidence_id: str, patch_uid: str) -> None:
        with self._conn() as c:
            c.execute("INSERT OR IGNORE INTO links(evidence_id,patch_uid) VALUES(?,?)",
                      (evidence_id, patch_uid))

    def upsert_decision(self, measure_uid: str, problem_uid: str, edge: dict) -> None:
        edge = dict(edge)
        edge.setdefault("problem_uid", problem_uid)
        with self._conn() as c:
            c.execute("INSERT INTO decisions(measure_uid,problem_uid,payload) VALUES(?,?,?) "
                      "ON CONFLICT(measure_uid,problem_uid) DO UPDATE SET payload=excluded.payload",
                      (measure_uid, problem_uid, json.dumps(edge, ensure_ascii=False)))

    # ------------------------------------------------------------ 查询
    def get_patch(self, patch_uid: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT payload FROM kv WHERE kind='Patch' AND uid=?",
                          (patch_uid,)).fetchone()
        return json.loads(r["payload"]) if r else None

    def list_decisions(self, problem_uid: str, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT d.measure_uid, d.payload, m.payload AS mpay FROM decisions d "
                "LEFT JOIN kv m ON m.kind='Measure' AND m.uid=d.measure_uid "
                "WHERE d.problem_uid=? LIMIT ?", (problem_uid, int(limit))).fetchall()
        out = []
        for r in rows:
            edge = json.loads(r["payload"])
            mp = json.loads(r["mpay"]) if r["mpay"] else {}
            out.append({
                "measure_uid": r["measure_uid"], "measure": mp.get("name", ""),
                "measure_cost": mp.get("cost", ""), "measure_risk": mp.get("risk", ""),
                "edge": edge,
            })
        out.sort(key=lambda x: config.GRADE_ORDER.index(x["edge"].get("confidence", "极低"))
                 if x["edge"].get("confidence") in config.GRADE_ORDER else 0, reverse=True)
        return out

    def get_evidence(self, evidence_ids: list[str], limit: int = 50) -> list[dict]:
        if not evidence_ids:
            return []
        ids = evidence_ids[:limit]
        marks = ",".join("?" * len(ids))
        with self._conn() as c:
            rows = c.execute(f"SELECT payload FROM evidence WHERE evidence_id IN ({marks})",
                             ids).fetchall()
        out = []
        for r in rows:
            d = json.loads(r["payload"])
            d["evidence_id"] = d.get("evidence_id", "")
            out.append(d)
        return out

    def coverage(self) -> dict:
        out = {"local": 0, "same_forest": 0, "external": 0, "rejected": 0, "total": 0}
        with self._conn() as c:
            rows = c.execute("SELECT migration_level AS lvl, status, COUNT(*) AS n "
                             "FROM evidence GROUP BY migration_level, status").fetchall()
        for r in rows:
            n = int(r["n"])
            out["total"] += n
            if r["status"] == "rejected":
                out["rejected"] += n
                continue
            lvl = int(r["lvl"]) if r["lvl"] is not None else 3
            out["local" if lvl == 0 else "same_forest" if lvl == 1 else "external"] += n
        return out

    def stats(self) -> dict:
        out = {}
        with self._conn() as c:
            for kind in _KINDS:
                out[kind] = int(c.execute("SELECT COUNT(*) FROM kv WHERE kind=?",
                                          (kind,)).fetchone()[0])
            out["Evidence"] = int(c.execute("SELECT COUNT(*) FROM evidence").fetchone()[0])
        return out

    def delete_evidence_by_doc(self, doc_uid: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM evidence WHERE doc_id=?", (doc_uid,))

    def doc_stats(self) -> dict:
        out = {"total": 0, "fulltext": 0, "abstract": 0, "record": 0, "demo": 0}
        with self._conn() as c:
            rows = c.execute("SELECT payload FROM kv WHERE kind='Document'").fetchall()
        for r in rows:
            d = json.loads(r["payload"])
            if d.get("source_type") == "demo":
                out["demo"] += 1
                continue
            out["total"] += 1
            k = d.get("availability") or "record"
            out[k] = out.get(k, 0) + 1
        return out

    def known_files(self) -> set[str]:
        with self._conn() as c:
            rows = c.execute("SELECT payload FROM kv WHERE kind='Document'").fetchall()
        out = set()
        for r in rows:
            d = json.loads(r["payload"])
            if d.get("file"):
                out.add(d["file"])
        return out

    def approved_evidence(self, limit: int = 800) -> list[dict]:
        with self._conn() as c:
            rs = c.execute("SELECT payload FROM evidence WHERE status='approved' "
                           "ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r["payload"]) for r in rs]

    def list_pending(self, limit: int = 200) -> list[dict]:
        with self._conn() as c:
            rs = c.execute("SELECT payload FROM evidence WHERE status='pending' "
                           "ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r["payload"]) for r in rs]

    def annotate(self, evidence_id: str, status: str, reviewer: str = "",
                 note: str = "") -> None:
        if status not in ("approved", "rejected", "pending", "conflict"):
            raise ValueError(f"非法状态：{status}")
        with self._conn() as c:
            r = c.execute("SELECT payload FROM evidence WHERE evidence_id=?",
                          (evidence_id,)).fetchone()
            if not r:
                return
            d = json.loads(r["payload"])
            d.update({"status": status, "reviewer": reviewer, "review_note": note})
            c.execute("UPDATE evidence SET status=?, payload=? WHERE evidence_id=?",
                      (status, json.dumps(d, ensure_ascii=False), evidence_id))

    def clear_v2(self) -> None:
        with self._conn() as c:
            for t in ("kv", "evidence", "decisions", "links"):
                c.execute(f"DELETE FROM {t}")

    def close(self) -> None:
        pass
