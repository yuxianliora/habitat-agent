"""存储层（SQLite 后端）与工厂函数。

证据层（claim 表）和知识层（edge 表）分开存：
一条三元组被采信之前只是"候选断言"，必须带原文、页码、置信度、审核状态。
直接写成边，事后既讲不清它凭什么存在，也没法撤回。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime

import config
import ontology


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash(*parts: str) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _norm(prefix: str, *parts: str) -> str:
    return f"{prefix}_{_hash(*parts)}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS literature(
  doc_id TEXT PRIMARY KEY, title TEXT, doi TEXT, year INTEGER, source TEXT,
  verify_status TEXT, verify_reason TEXT, path TEXT, file_hash TEXT,
  title_sim REAL, created_at TEXT);
CREATE TABLE IF NOT EXISTS literature_title_zh(
  doc_id TEXT PRIMARY KEY, title_zh TEXT);
CREATE TABLE IF NOT EXISTS chunk(
  chunk_id TEXT PRIMARY KEY, doc_id TEXT, page INTEGER, seq INTEGER, section TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS claim(
  claim_id TEXT PRIMARY KEY, run_id TEXT, doc_id TEXT, chunk_id TEXT, page INTEGER,
  section TEXT, char_start INTEGER, char_end INTEGER,
  s_name TEXT, s_type TEXT, rel TEXT, o_name TEXT, o_type TEXT, quote TEXT,
  confidence REAL, evidence_level TEXT, review_status TEXT, reject_reason TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS entity(
  entity_id TEXT PRIMARY KEY, name TEXT, norm_name TEXT, type TEXT, props TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS edge(
  edge_id TEXT PRIMARY KEY, s_name TEXT, rel TEXT, o_name TEXT,
  confidence REAL, claim_ids TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS survey(
  survey_id TEXT PRIMARY KEY, patch_id TEXT, payload TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS stage_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, stage TEXT, status TEXT,
  detail TEXT, cnt INTEGER, ts TEXT);
CREATE TABLE IF NOT EXISTS checkpoint(
  run_id TEXT, stage TEXT, done_at TEXT, PRIMARY KEY(run_id, stage));
CREATE TABLE IF NOT EXISTS expert_edit(
  edit_id TEXT PRIMARY KEY, claim_id TEXT, reviewer TEXT, action TEXT,
  old_value TEXT, new_value TEXT, reason TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS gold(
  gold_id TEXT PRIMARY KEY, doc_id TEXT, s_name TEXT, rel TEXT, o_name TEXT,
  gold INTEGER, note TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_claim_status ON claim(review_status);
CREATE INDEX IF NOT EXISTS idx_claim_run ON claim(run_id);
"""


_LIT_SELECT = ("SELECT l.*, z.title_zh AS title_zh FROM literature l "
               "LEFT JOIN literature_title_zh z ON z.doc_id = l.doc_id")


class SQLiteStore:
    backend = "sqlite"

    def __init__(self, path: str | None = None):
        self.path = str(path or config.SQLITE_PATH)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------------------------------------------------------- 文献与文本
    def upsert_literature(self, doc: dict) -> str:
        doc_id = doc.get("doc_id") or _norm("doc", doc.get("file_hash") or doc.get("title", ""))
        with self._conn() as c:
            c.execute("""INSERT INTO literature(doc_id,title,doi,year,source,verify_status,
                       verify_reason,path,file_hash,title_sim,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(doc_id) DO UPDATE SET
                       verify_status=excluded.verify_status, verify_reason=excluded.verify_reason,
                       title_sim=excluded.title_sim, path=excluded.path""",
                      (doc_id, doc.get("title"), doc.get("doi"),
                       int(doc.get("year") or 0),
                       doc.get("source", "auto_search"), doc.get("verify_status", "pending"),
                       doc.get("verify_reason"), doc.get("path"), doc.get("file_hash"),
                       float(doc.get("title_sim") or 0), _now()))
        if doc.get("title_zh"):
            self.set_title_zh(doc_id, doc["title_zh"])
        return doc_id

    def set_title_zh(self, doc_id: str, title_zh: str) -> None:
        """中文标题单存一张表，不动 literature 的列。

        为什么不用 ALTER 加列：云端每次启动是"先拉快照覆盖整个 db 文件、再开库"，
        老库的列结构不一定跟得上代码；单开一张新表靠 CREATE TABLE IF NOT EXISTS
        就能稳建档，不会有"列不存在"这种半路翻车。
        """
        if not title_zh:
            return
        with self._conn() as c:
            c.execute("""INSERT INTO literature_title_zh(doc_id,title_zh) VALUES(?,?)
                         ON CONFLICT(doc_id) DO UPDATE SET title_zh=excluded.title_zh""",
                      (doc_id, title_zh))

    def find_literature_fuzzy(self, title: str, threshold: float = 0.92) -> dict | None:
        """标题相近就当同一篇。人工上传时常换文件名，靠文件名/哈希查重会漏。"""
        if not title:
            return None
        from difflib import SequenceMatcher

        def norm(s: str) -> str:
            return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in s).split())

        t = norm(title)
        if not t:
            return None
        best, best_score = None, 0.0
        for lit in self.list_literature():
            for cand in (lit.get("title") or "", lit.get("title_zh") or ""):
                if not cand:
                    continue
                score = SequenceMatcher(None, t, norm(cand)).ratio()
                if score > best_score:
                    best, best_score = lit, score
        return best if best and best_score >= threshold else None

    def get_literature(self, doc_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute(_LIT_SELECT + " WHERE l.doc_id=?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def find_literature(self, doi: str = "", title: str = "", file_hash: str = "") -> dict | None:
        """按文件指纹 / DOI / 标题找已有文献，用于重复提示。

        优先级就是可靠程度：同一个文件内容一定同一篇；DOI 是文献身份证；
        标题完全一致只能算"很可能是同一篇"，由调用方决定怎么提示。
        """
        with self._conn() as c:
            if file_hash:
                row = c.execute(_LIT_SELECT + " WHERE l.file_hash=?", (file_hash,)).fetchone()
                if row:
                    return dict(row)
            if doi:
                row = c.execute(_LIT_SELECT + " WHERE lower(l.doi)=lower(?)",
                                (doi.strip(),)).fetchone()
                if row:
                    return dict(row)
            if title:
                row = c.execute(_LIT_SELECT + " WHERE l.title=?", (title.strip(),)).fetchone()
                if row:
                    return dict(row)
        return None

    def list_literature(self, status: str | None = None) -> list[dict]:
        sql = _LIT_SELECT
        args: tuple = ()
        if status:
            sql += " WHERE l.verify_status=?"
            args = (status,)
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql + " ORDER BY l.created_at DESC", args).fetchall()]

    def add_chunk(self, chunk: dict) -> str:
        chunk_id = chunk["chunk_id"]
        with self._conn() as c:
            c.execute("""INSERT OR REPLACE INTO chunk(chunk_id,doc_id,page,seq,section,text)
                         VALUES(?,?,?,?,?,?)""",
                      (chunk_id, chunk["doc_id"], int(chunk.get("page") or 0),
                       int(chunk.get("seq") or 0), chunk.get("section", "body"), chunk["text"]))
        return chunk_id

    def get_chunk(self, chunk_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM chunk WHERE chunk_id=?", (chunk_id,)).fetchone()
        return dict(row) if row else None

    def list_chunks(self, doc_id: str) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM chunk WHERE doc_id=? ORDER BY seq", (doc_id,)).fetchall()]

    def delete_literature(self, doc_id: str, remove_file: bool = False) -> dict:
        """把一篇文献连同它的切块、证据一起删掉，返回删了多少东西给界面提示。

        实体表不在这里动：同一个实体可能还有别的文献在用，删完由
        「按当前证据重建关系边」统一收口，免得把还在用的点删成孤儿。
        """
        import os

        with self._conn() as c:
            row = c.execute(_LIT_SELECT + " WHERE l.doc_id=?", (doc_id,)).fetchone()
            if not row:
                return {"ok": False, "reason": "库里没有这条"}
            path = row["path"] or ""
            n_claim = c.execute("SELECT COUNT(*) FROM claim WHERE doc_id=?",
                                (doc_id,)).fetchone()[0]
            n_chunk = c.execute("SELECT COUNT(*) FROM chunk WHERE doc_id=?",
                                (doc_id,)).fetchone()[0]
            c.execute("DELETE FROM claim WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM chunk WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM literature_title_zh WHERE doc_id=?", (doc_id,))
            c.execute("DELETE FROM literature WHERE doc_id=?", (doc_id,))

        if remove_file and path:
            # 只删 data/docs 里那份副本。sample_doc.txt 这类模板文件在 data/ 下，
            # 绝不能被"删文献"顺手删掉——删了演示数据就再也灌不回来了。
            try:
                if os.path.dirname(os.path.abspath(path)) == \
                        os.path.dirname(os.path.abspath(str(config.DOC_DIR / "x"))):
                    os.remove(path)
            except OSError:
                pass      # 文件本来就不在，或者被占用：不拦着删库

        return {"ok": True, "doc_id": doc_id, "claims": n_claim, "chunks": n_chunk,
                "title": row["title"], "path": path}

    # ---------------------------------------------------------- 证据层
    def add_claim(self, claim: dict) -> str:
        claim_id = claim.get("claim_id") or _norm(
            "claim", claim["doc_id"], claim["chunk_id"], claim["s_name"], claim["rel"], claim["o_name"])
        with self._conn() as c:
            if c.execute("SELECT 1 FROM claim WHERE claim_id=?", (claim_id,)).fetchone():
                # 证据已存在：只把 run_id 挪到本次运行，置信度和等级一律不覆盖，
                # 否则重跑一次就把上一轮打好的分抹成 0。
                c.execute("UPDATE claim SET run_id=? WHERE claim_id=?", (claim.get("run_id"), claim_id))
                return claim_id
            c.execute("""INSERT INTO claim(claim_id,run_id,doc_id,chunk_id,page,section,char_start,char_end,
                       s_name,s_type,rel,o_name,o_type,quote,confidence,evidence_level,review_status,
                       reject_reason,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (claim_id, claim.get("run_id"), claim["doc_id"], claim["chunk_id"],
                       int(claim.get("page") or 0), claim.get("section", "body"),
                       int(claim.get("char_start") or -1), int(claim.get("char_end") or -1),
                       claim["s_name"], claim["s_type"], claim["rel"], claim["o_name"], claim["o_type"],
                       claim.get("quote"), float(claim.get("confidence") or 0),
                       claim.get("evidence_level", "L2"), claim.get("review_status", "pending"),
                       claim.get("reject_reason"), _now()))
        return claim_id

    def get_claim(self, claim_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM claim WHERE claim_id=?", (claim_id,)).fetchone()
        return dict(row) if row else None

    def list_claims(self, status: str | None = None, level: str | None = None,
                    run_id: str | None = None, doc_id: str | None = None) -> list[dict]:
        sql, args, conds = "SELECT * FROM claim", [], []
        if status:
            conds.append("review_status=?"); args.append(status)
        if level:
            conds.append("evidence_level=?"); args.append(level)
        if run_id:
            conds.append("run_id=?"); args.append(run_id)
        if doc_id:
            conds.append("doc_id=?"); args.append(doc_id)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                sql + " ORDER BY confidence DESC, created_at DESC", args).fetchall()]

    def set_claim_status(self, claim_id: str, status: str, reason: str | None = None) -> None:
        with self._conn() as c:
            if reason is None:
                c.execute("UPDATE claim SET review_status=? WHERE claim_id=?", (status, claim_id))
            else:
                c.execute("UPDATE claim SET review_status=?, reject_reason=? WHERE claim_id=?",
                          (status, reason, claim_id))

    _UPDATABLE = {"confidence", "evidence_level", "review_status", "reject_reason",
                  "s_name", "o_name", "rel", "s_type", "o_type"}

    def update_claim(self, claim_id: str, **fields) -> None:
        """只允许改白名单字段，防止把原文和文档编号一起覆盖掉。"""
        sets = {k: v for k, v in fields.items() if k in self._UPDATABLE}
        if not sets:
            return
        with self._conn() as c:
            sql = "UPDATE claim SET " + ",".join(f"{k}=?" for k in sets) + " WHERE claim_id=?"
            c.execute(sql, (*sets.values(), claim_id))

    def delete_claims(self, claim_ids: list[str]) -> int:
        """彻底删掉几条证据。删完记得重建关系边，否则边上还留着它们的编号。"""
        if not claim_ids:
            return 0
        n = 0
        with self._conn() as c:
            for cid in claim_ids:
                cur = c.execute("DELETE FROM claim WHERE claim_id=?", (cid,))
                n += cur.rowcount or 0
        return n

    # ---------------------------------------------------------- 知识层
    def upsert_entity(self, name: str, etype: str, props: dict | None = None,
                      source: str = "literature") -> str:
        norm = ontology.normalize_name(name)
        entity_id = _norm("ent", etype, norm)
        with self._conn() as c:
            c.execute("""INSERT INTO entity(entity_id,name,norm_name,type,props,source)
                         VALUES(?,?,?,?,?,?)
                         ON CONFLICT(entity_id) DO UPDATE SET
                         props=COALESCE(excluded.props, entity.props)""",
                      (entity_id, name, norm, etype,
                       json.dumps(props, ensure_ascii=False) if props else None, source))
        return entity_id

    def get_entity(self, name: str, etype: str | None = None) -> dict | None:
        norm = ontology.normalize_name(name)
        sql, args = "SELECT * FROM entity WHERE norm_name=?", (norm,)
        if etype:
            sql += " AND type=?"; args = (norm, etype)
        with self._conn() as c:
            row = c.execute(sql, args).fetchone()
        return dict(row) if row else None

    def list_entities(self, etype: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM entity", ()
        if etype:
            sql += " WHERE type=?"; args = (etype,)
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def materialize(self, claim: dict) -> str:
        """把一条被采信的证据写成关系边；已存在就合并 claim_ids 并抬高置信度。"""
        edge_id = _norm("edge", claim["s_name"], claim["rel"], claim["o_name"])
        with self._conn() as c:
            row = c.execute("SELECT * FROM edge WHERE edge_id=?", (edge_id,)).fetchone()
            if row:
                ids = json.loads(row["claim_ids"] or "[]")
                if claim["claim_id"] not in ids:
                    ids.append(claim["claim_id"])
                conf = max(float(row["confidence"] or 0), float(claim["confidence"]))
                c.execute("UPDATE edge SET claim_ids=?, confidence=?, updated_at=? WHERE edge_id=?",
                          (json.dumps(ids), conf, _now(), edge_id))
            else:
                c.execute("""INSERT INTO edge(edge_id,s_name,rel,o_name,confidence,claim_ids,updated_at)
                             VALUES(?,?,?,?,?,?,?)""",
                          (edge_id, claim["s_name"], claim["rel"], claim["o_name"],
                           float(claim["confidence"]), json.dumps([claim["claim_id"]]), _now()))
        return edge_id

    def clear_edges(self) -> int:
        """清空知识层。专家驳回证据后要重算边，先清再建，避免残留旧结论。"""
        with self._conn() as c:
            n = c.execute("SELECT COUNT(*) FROM edge").fetchone()[0]
            c.execute("DELETE FROM edge")
        return n

    def list_edges(self, rel: str | None = None, s_name: str | None = None,
                   o_type: str | None = None) -> list[dict]:
        sql, args, conds = "SELECT * FROM edge", [], []
        if rel:
            conds.append("rel=?"); args.append(rel)
        if s_name:
            conds.append("s_name=?"); args.append(s_name)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        if o_type:
            rows = [r for r in rows if ontology.canonical_of(r["o_name"])[0] == o_type]
        for r in rows:
            r["claim_ids"] = json.loads(r.get("claim_ids") or "[]")
        return rows

    # ---------------------------------------------------------- 监测数据
    def add_survey(self, survey: dict) -> str:
        survey_id = survey.get("survey_id") or _norm(
            "svy", survey.get("patch_id", ""), survey.get("survey_date", ""))
        with self._conn() as c:
            c.execute("""INSERT OR REPLACE INTO survey(survey_id,patch_id,payload,created_at)
                         VALUES(?,?,?,?)""",
                      (survey_id, survey.get("patch_id"),
                       json.dumps(survey, ensure_ascii=False), _now()))
        return survey_id

    def list_surveys(self) -> list[dict]:
        with self._conn() as c:
            return [json.loads(r["payload"]) for r in c.execute(
                "SELECT payload FROM survey ORDER BY created_at DESC").fetchall()]

    # ---------------------------------------------------------- 运行记录
    def log_stage(self, run_id: str, stage: str, status: str,
                  detail: str = "", cnt: int = 0) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO stage_log(run_id,stage,status,detail,cnt,ts) VALUES(?,?,?,?,?,?)",
                      (run_id, stage, status, detail, int(cnt), _now()))

    def list_logs(self, run_id: str) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM stage_log WHERE run_id=? ORDER BY id", (run_id,)).fetchall()]

    def is_done(self, run_id: str, stage: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM checkpoint WHERE run_id=? AND stage=?",
                             (run_id, stage)).fetchone() is not None

    def set_done(self, run_id: str, stage: str) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO checkpoint(run_id,stage,done_at) VALUES(?,?,?)",
                      (run_id, stage, _now()))

    # ---------------------------------------------------------- 专家留痕
    def add_expert_edit(self, edit: dict) -> str:
        edit_id = edit.get("edit_id") or _norm("edit", edit["claim_id"], _now(), edit["action"])
        with self._conn() as c:
            c.execute("""INSERT OR REPLACE INTO expert_edit(edit_id,claim_id,reviewer,action,
                         old_value,new_value,reason,ts) VALUES(?,?,?,?,?,?,?,?)""",
                      (edit_id, edit["claim_id"], edit.get("reviewer", "expert"),
                       edit["action"], edit.get("old_value"), edit.get("new_value"),
                       edit.get("reason"), _now()))
        return edit_id

    def list_expert_edits(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM expert_edit ORDER BY ts DESC").fetchall()]

    # ------------------------------------------------------------ 人工标准答案
    def add_gold(self, row: dict) -> str:
        """往人工标准答案里加一条：同一篇 + 同一主语关系宾语只留一条（重复即覆盖）。"""
        gid = _norm("gold", row["doc_id"], row["s_name"], row["rel"], row["o_name"])
        with self._conn() as c:
            c.execute("""INSERT OR REPLACE INTO gold(gold_id,doc_id,s_name,rel,o_name,
                         gold,note,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                      (gid, row["doc_id"], row["s_name"], row["rel"], row["o_name"],
                       int(row.get("gold", 1)), row.get("note") or "", _now()))
        return gid

    def list_gold(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM gold ORDER BY doc_id, s_name").fetchall()]

    def delete_gold(self, gold_ids: list[str]) -> int:
        ids = list(gold_ids or [])
        if not ids:
            return 0
        with self._conn() as c:
            q = ",".join("?" * len(ids))
            cur = c.execute(f"DELETE FROM gold WHERE gold_id IN ({q})", ids)
            return cur.rowcount

    def clear_gold(self) -> int:
        with self._conn() as c:
            cur = c.execute("DELETE FROM gold")
            return cur.rowcount

    def stats(self) -> dict:
        with self._conn() as c:
            def cnt(sql: str, args: tuple = ()) -> int:
                return c.execute(sql, args).fetchone()[0]
            return {
                "literature": cnt("SELECT COUNT(*) FROM literature"),
                "literature_verified": cnt("SELECT COUNT(*) FROM literature WHERE verify_status IN ('verified','user_uploaded')"),
                "claim": cnt("SELECT COUNT(*) FROM claim"),
                "claim_L1": cnt("SELECT COUNT(*) FROM claim WHERE evidence_level='L1'"),
                "claim_rejected": cnt("SELECT COUNT(*) FROM claim WHERE review_status='expert_rejected'"),
                "claim_conflict": cnt("SELECT COUNT(*) FROM claim WHERE review_status='conflict'"),
                "claim_pending": cnt("SELECT COUNT(*) FROM claim WHERE review_status='pending'"),
                "entity": cnt("SELECT COUNT(*) FROM entity"),
                "edge": cnt("SELECT COUNT(*) FROM edge"),
                "survey": cnt("SELECT COUNT(*) FROM survey"),
            }


_store = None


def get_store(force: bool = False):
    global _store
    if _store is not None and not force:
        return _store
    if config.GRAPH_BACKEND == "neo4j":
        try:
            from graph_neo4j import Neo4jStore
            _store = Neo4jStore()
            return _store
        except Exception as e:
            print(f"[warn] Neo4j 连接失败，已回退 SQLite：{e}")
    _store = SQLiteStore()
    return _store
