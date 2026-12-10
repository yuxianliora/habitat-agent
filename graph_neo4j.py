"""存储层（Neo4j 后端）。

节点与关系的写法对照 graph_schema.cypher：
  证据层  (:Literature)-[:HAS_CHUNK]->(:Chunk)  (:Claim)-[:IN_CHUNK]->(:Chunk)
  知识层  (:Entity)-[:REL {rel: 'FEEDS_ON'}]->(:Entity)

所有标签名带一个可配置前缀（NEO4J_LABEL_PREFIX）。
原因：这台机器的 Neo4j 里已经有另一个项目建好的图谱（2074 节点 / 8434 关系，
标签是 __Entity__ 加中文类型）。同一个数据库只能共存一套图，
不加前缀两边会混在一起，既污染已有数据，也没法单独清理。
"""
from __future__ import annotations

import json
from datetime import datetime

import config
import ontology
from graph import _norm

_P = config.NEO4J_LABEL_PREFIX


def L(name: str) -> str:
    """标签名加前缀。"""
    return f"{_P}{name}"


def R(name: str) -> str:
    """关系类型加前缀。"""
    return f"{_P}{name}"


CON = (_P or "base_").lower()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Neo4jStore:
    backend = "neo4j"

    def __init__(self):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(
            config.NEO4J_URI, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))
        self.db = config.NEO4J_DATABASE
        self._ensure_schema()

    def _run(self, cypher: str, **params):
        with self.driver.session(database=self.db) as s:
            return [r.data() for r in s.run(cypher, **params)]

    def _ensure_schema(self):
        for stmt in [
            f"CREATE CONSTRAINT {CON}_lit IF NOT EXISTS FOR (l:{L('Literature')}) REQUIRE l.doc_id IS UNIQUE",
            f"CREATE CONSTRAINT {CON}_chunk IF NOT EXISTS FOR (c:{L('Chunk')}) REQUIRE c.chunk_id IS UNIQUE",
            f"CREATE CONSTRAINT {CON}_claim IF NOT EXISTS FOR (c:{L('Claim')}) REQUIRE c.claim_id IS UNIQUE",
            f"CREATE CONSTRAINT {CON}_ent IF NOT EXISTS FOR (e:{L('Entity')}) REQUIRE (e.type, e.norm_name) IS UNIQUE",
            f"CREATE CONSTRAINT {CON}_survey IF NOT EXISTS FOR (s:{L('Survey')}) REQUIRE s.survey_id IS UNIQUE",
            f"CREATE CONSTRAINT {CON}_edit IF NOT EXISTS FOR (e:{L('ExpertEdit')}) REQUIRE e.edit_id IS UNIQUE",
            f"CREATE INDEX {CON}_claim_status IF NOT EXISTS FOR (c:{L('Claim')}) ON (c.review_status)",
            f"CREATE INDEX {CON}_claim_level IF NOT EXISTS FOR (c:{L('Claim')}) ON (c.evidence_level)",
        ]:
            try:
                self._run(stmt)
            except Exception as e:
                print(f"[warn] 建约束失败：{e}")

    # ---------------------------------------------------------- 文献与文本
    def upsert_literature(self, doc: dict) -> str:
        doc_id = doc.get("doc_id") or _norm("doc", doc.get("file_hash") or doc.get("title", ""))
        self._run(f"""MERGE (l:{L('Literature')} {{doc_id:$doc_id}})
                     SET l.title=$title, l.doi=$doi, l.year=$year, l.source=$source,
                         l.verify_status=$status, l.verify_reason=$reason,
                         l.path=$path, l.file_hash=$fh, l.title_sim=$sim, l.created_at=$now""",
                  doc_id=doc_id, title=doc.get("title"), doi=doc.get("doi"),
                  year=int(doc.get("year") or 0), source=doc.get("source", "auto_search"),
                  status=doc.get("verify_status", "pending"), reason=doc.get("verify_reason"),
                  path=doc.get("path"), fh=doc.get("file_hash"),
                  sim=float(doc.get("title_sim") or 0), now=_now())
        return doc_id

    def get_literature(self, doc_id: str):
        rows = self._run(f"MATCH (l:{L('Literature')} {{doc_id:$id}}) RETURN l{{.*}} AS l", id=doc_id)
        return rows[0]["l"] if rows else None

    def find_literature(self, doi: str = "", title: str = "", file_hash: str = ""):
        """与 SQLiteStore.find_literature 同口径：指纹 > DOI > 标题。"""
        for l in self.list_literature():
            if file_hash and l.get("file_hash") == file_hash:
                return l
            if doi and (l.get("doi") or "").lower() == doi.strip().lower():
                return l
            if title and (l.get("title") or "") == title.strip():
                return l
        return None

    def list_literature(self, status: str | None = None):
        if status:
            rows = self._run(f"MATCH (l:{L('Literature')} {{verify_status:$s}}) "
                             "RETURN l{.*} AS l ORDER BY l.created_at DESC", s=status)
        else:
            rows = self._run(f"MATCH (l:{L('Literature')}) RETURN l{{.*}} AS l ORDER BY l.created_at DESC")
        return [r["l"] for r in rows]

    def add_chunk(self, chunk: dict) -> str:
        self._run(f"""MERGE (c:{L('Chunk')} {{chunk_id:$cid}})
                     SET c.doc_id=$doc_id, c.page=$page, c.seq=$seq, c.section=$section, c.text=$text
                     WITH c
                     MATCH (l:{L('Literature')} {{doc_id:$doc_id}})
                     MERGE (l)-[:{R('HAS_CHUNK')}]->(c)""",
                  cid=chunk["chunk_id"], doc_id=chunk["doc_id"], page=int(chunk.get("page") or 0),
                  seq=int(chunk.get("seq") or 0), section=chunk.get("section", "body"), text=chunk["text"])
        return chunk["chunk_id"]

    def get_chunk(self, chunk_id: str):
        rows = self._run(f"MATCH (c:{L('Chunk')} {{chunk_id:$id}}) RETURN c{{.*}} AS c", id=chunk_id)
        return rows[0]["c"] if rows else None

    def list_chunks(self, doc_id: str):
        rows = self._run(f"MATCH (c:{L('Chunk')} {{doc_id:$d}}) RETURN c{{.*}} AS c ORDER BY c.seq", d=doc_id)
        return [r["c"] for r in rows]

    # ---------------------------------------------------------- 证据层
    def add_claim(self, claim: dict) -> str:
        claim_id = claim.get("claim_id") or _norm(
            "claim", claim["doc_id"], claim["chunk_id"], claim["s_name"], claim["rel"], claim["o_name"])
        self._run(f"""MERGE (c:{L('Claim')} {{claim_id:$cid}})
                     SET c.run_id=$run_id, c.doc_id=$doc_id, c.chunk_id=$chunk_id, c.page=$page,
                         c.section=$section, c.char_start=$cs, c.char_end=$ce,
                         c.s_name=$s_name, c.s_type=$s_type, c.rel=$rel,
                         c.o_name=$o_name, c.o_type=$o_type, c.quote=$quote,
                         c.confidence=CASE WHEN c.confidence IS NULL THEN $conf ELSE c.confidence END,
                         c.evidence_level=CASE WHEN c.evidence_level IS NULL THEN $lvl ELSE c.evidence_level END,
                         c.review_status=coalesce(c.review_status,$status),
                         c.reject_reason=$reason, c.created_at=$now
                     WITH c
                     MATCH (l:{L('Literature')} {{doc_id:$doc_id}})
                     MERGE (c)-[:{R('FROM_DOC')}]->(l)
                     WITH c MATCH (ch:{L('Chunk')} {{chunk_id:$chunk_id}})
                     MERGE (c)-[:{R('IN_CHUNK')} {{start:$cs, end:$ce}}]->(ch)""",
                  cid=claim_id, run_id=claim.get("run_id"), doc_id=claim["doc_id"],
                  chunk_id=claim["chunk_id"], page=int(claim.get("page") or 0),
                  section=claim.get("section", "body"),
                  cs=int(claim.get("char_start") or -1), ce=int(claim.get("char_end") or -1),
                  s_name=claim["s_name"], s_type=claim["s_type"], rel=claim["rel"],
                  o_name=claim["o_name"], o_type=claim["o_type"], quote=claim.get("quote"),
                  conf=float(claim.get("confidence") or 0), lvl=claim.get("evidence_level", "L2"),
                  status=claim.get("review_status", "pending"), reason=claim.get("reject_reason"),
                  now=_now())
        return claim_id

    def get_claim(self, claim_id: str):
        rows = self._run(f"MATCH (c:{L('Claim')} {{claim_id:$id}}) RETURN c{{.*}} AS c", id=claim_id)
        return rows[0]["c"] if rows else None

    def list_claims(self, status=None, level=None, run_id=None, doc_id=None):
        conds, params = [], {}
        if status:
            conds.append("c.review_status=$status"); params["status"] = status
        if level:
            conds.append("c.evidence_level=$level"); params["level"] = level
        if run_id:
            conds.append("c.run_id=$run_id"); params["run_id"] = run_id
        if doc_id:
            conds.append("c.doc_id=$doc_id"); params["doc_id"] = doc_id
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        rows = self._run(f"MATCH (c:{L('Claim')}){where} RETURN c{{.*}} AS c "
                         "ORDER BY c.confidence DESC, c.created_at DESC", **params)
        return [r["c"] for r in rows]

    def set_claim_status(self, claim_id: str, status: str, reason: str | None = None) -> None:
        if reason is None:
            self._run(f"MATCH (c:{L('Claim')} {{claim_id:$id}}) SET c.review_status=$s",
                      id=claim_id, s=status)
        else:
            self._run(f"MATCH (c:{L('Claim')} {{claim_id:$id}}) SET c.review_status=$s, c.reject_reason=$r",
                      id=claim_id, s=status, r=reason)

    _UPDATABLE = {"confidence", "evidence_level", "review_status", "reject_reason",
                  "s_name", "o_name", "rel", "s_type", "o_type"}

    def update_claim(self, claim_id: str, **fields) -> None:
        props = {k: v for k, v in fields.items() if k in self._UPDATABLE}
        if props:
            self._run(f"MATCH (c:{L('Claim')} {{claim_id:$id}}) SET c += $props", id=claim_id, props=props)

    # ---------------------------------------------------------- 知识层
    def upsert_entity(self, name: str, etype: str, props: dict | None = None,
                      source: str = "literature") -> str:
        norm = ontology.normalize_name(name)
        self._run(f"""MERGE (e:{L('Entity')} {{type:$t, norm_name:$n}})
                     SET e.name=$name, e.source=coalesce(e.source,$src),
                         e.props=coalesce($props, e.props)""",
                  t=etype, n=norm, name=name, src=source,
                  props=json.dumps(props, ensure_ascii=False) if props else None)
        return _norm("ent", etype, norm)

    def get_entity(self, name: str, etype: str | None = None):
        norm = ontology.normalize_name(name)
        if etype:
            rows = self._run(f"MATCH (e:{L('Entity')} {{norm_name:$n, type:$t}}) RETURN e{{.*}} AS e",
                             n=norm, t=etype)
        else:
            rows = self._run(f"MATCH (e:{L('Entity')} {{norm_name:$n}}) RETURN e{{.*}} AS e", n=norm)
        return rows[0]["e"] if rows else None

    def list_entities(self, etype: str | None = None):
        if etype:
            rows = self._run(f"MATCH (e:{L('Entity')} {{type:$t}}) RETURN e{{.*}} AS e", t=etype)
        else:
            rows = self._run(f"MATCH (e:{L('Entity')}) RETURN e{{.*}} AS e")
        return [r["e"] for r in rows]

    def materialize(self, claim: dict) -> str:
        self._run(f"""MATCH (c:{L('Claim')} {{claim_id:$cid}})
                     MERGE (s:{L('Entity')} {{type:$s_type, norm_name:$sn}})
                       ON CREATE SET s.name=$s_name
                     MERGE (o:{L('Entity')} {{type:$o_type, norm_name:$on}})
                       ON CREATE SET o.name=$o_name
                     MERGE (s)-[r:{R('REL')} {{rel:$rel}}]->(o)
                       ON CREATE SET r.confidence=0, r.claim_ids=[]
                     SET r.claim_ids = CASE WHEN $cid IN r.claim_ids THEN r.claim_ids
                                            ELSE r.claim_ids + $cid END,
                         r.confidence = CASE WHEN r.confidence < $conf THEN $conf ELSE r.confidence END,
                         r.updated_at = $now""",
                  cid=claim["claim_id"], sn=ontology.normalize_name(claim["s_name"]),
                  on=ontology.normalize_name(claim["o_name"]), s_name=claim["s_name"],
                  s_type=claim["s_type"], o_name=claim["o_name"], o_type=claim["o_type"],
                  rel=claim["rel"], conf=float(claim["confidence"]), now=_now())
        return _norm("edge", claim["s_name"], claim["rel"], claim["o_name"])

    def clear_edges(self) -> int:
        rows = self._run(f"MATCH (:{L('Entity')})-[r:{R('REL')}]->(:{L('Entity')}) RETURN count(r) AS n")
        self._run(f"MATCH (:{L('Entity')})-[r:{R('REL')}]->(:{L('Entity')}) DELETE r")
        return rows[0]["n"] if rows else 0

    def list_edges(self, rel=None, s_name=None, o_type=None):
        conds, params = [], {}
        if rel:
            conds.append("r.rel=$rel"); params["rel"] = rel
        if s_name:
            conds.append("s.name=$sn"); params["sn"] = s_name
        where = (" WHERE " + " AND ".join(conds)) if conds else ""
        rows = self._run(f"""MATCH (s:{L('Entity')})-[r:{R('REL')}]->(o:{L('Entity')}){where}
                             RETURN s.name AS s_name, r.rel AS rel, o.name AS o_name,
                                    r.confidence AS confidence, r.claim_ids AS claim_ids""", **params)
        if o_type:
            rows = [r for r in rows if ontology.canonical_of(r["o_name"])[0] == o_type]
        return rows

    # ---------------------------------------------------------- 监测数据
    def add_survey(self, survey: dict) -> str:
        survey_id = survey.get("survey_id") or _norm(
            "svy", survey.get("patch_id", ""), survey.get("survey_date", ""))
        self._run(f"""MERGE (s:{L('Survey')} {{survey_id:$sid}})
                     SET s.patch_id=$pid, s.payload=$payload, s.created_at=$now""",
                  sid=survey_id, pid=survey.get("patch_id"),
                  payload=json.dumps(survey, ensure_ascii=False), now=_now())
        return survey_id

    def list_surveys(self):
        rows = self._run(f"MATCH (s:{L('Survey')}) RETURN s.payload AS p ORDER BY s.created_at DESC")
        return [json.loads(r["p"]) for r in rows]

    # ---------------------------------------------------------- 运行记录
    def log_stage(self, run_id, stage, status, detail="", cnt=0) -> None:
        self._run(f"""CREATE (g:{L('StageLog')} {{id:$id, run_id:$rid, stage:$stage,
                     status:$status, detail:$detail, cnt:$cnt, ts:$now}})""",
                  id=_norm("log", run_id, stage, _now()), rid=run_id, stage=stage,
                  status=status, detail=detail, cnt=int(cnt), now=_now())

    def list_logs(self, run_id: str):
        return self._run(f"MATCH (g:{L('StageLog')} {{run_id:$r}}) RETURN g{{.*}} AS g ORDER BY g.ts",
                         r=run_id)

    def is_done(self, run_id: str, stage: str) -> bool:
        return bool(self._run(f"MATCH (k:{L('Checkpoint')} {{run_id:$r, stage:$s}}) RETURN k",
                              r=run_id, s=stage))

    def set_done(self, run_id: str, stage: str) -> None:
        self._run(f"MERGE (k:{L('Checkpoint')} {{run_id:$r, stage:$s}}) SET k.done_at=$now",
                  r=run_id, s=stage, now=_now())

    # ---------------------------------------------------------- 专家留痕
    def add_expert_edit(self, edit: dict) -> str:
        edit_id = edit.get("edit_id") or _norm("edit", edit["claim_id"], _now(), edit["action"])
        self._run(f"""CREATE (e:{L('ExpertEdit')} {{edit_id:$eid, claim_id:$cid, reviewer:$who,
                     action:$act, old_value:$old, new_value:$new, reason:$why, ts:$now}})""",
                  eid=edit_id, cid=edit["claim_id"], who=edit.get("reviewer", "expert"),
                  act=edit["action"], old=edit.get("old_value"), new=edit.get("new_value"),
                  why=edit.get("reason"), now=_now())
        return edit_id

    def list_expert_edits(self):
        rows = self._run(f"MATCH (e:{L('ExpertEdit')}) RETURN e{{.*}} AS e ORDER BY e.ts DESC")
        return [r["e"] for r in rows]

    def stats(self) -> dict:
        c = self._run(f"""MATCH (c:{L('Claim')}) RETURN count(c) AS total,
                         sum(CASE WHEN c.evidence_level='L1' THEN 1 ELSE 0 END) AS l1,
                         sum(CASE WHEN c.review_status='conflict' THEN 1 ELSE 0 END) AS conflict,
                         sum(CASE WHEN c.review_status='pending' THEN 1 ELSE 0 END) AS pending""")[0]
        return {
            "literature": len(self.list_literature()),
            "literature_verified": len([x for x in self.list_literature()
                                       if x.get("verify_status") in ("verified", "user_uploaded")]),
            "claim": c.get("total", 0) or 0,
            "claim_L1": c.get("l1", 0) or 0,
            "claim_conflict": c.get("conflict", 0) or 0,
            "claim_pending": c.get("pending", 0) or 0,
            "claim_rejected": 0,
            "entity": len(self.list_entities()),
            "edge": len(self.list_edges()),
            "survey": len(self.list_surveys()),
        }
