"""Neo4j 存储层。

四件事必须做对，否则图一大就崩：
1. 每个业务实体有 uid 唯一约束；
2. 只给会查的字段建索引；
3. 决策边物化，边上带 evidence_ids，不要每次现展开；
4. 所有查询带 LIMIT，禁止无界变长路径。
"""
from __future__ import annotations

import json

from . import config
from .schema import EvidenceCard


def L(name: str) -> str:
    return f"{config.NEO4J_LABEL_PREFIX}{name}"


def R(name: str) -> str:
    return f"{config.NEO4J_LABEL_PREFIX}{name}"


class Neo4jStore:
    backend = "neo4j"

    def __init__(self, uri: str | None = None, user: str | None = None,
                 password: str | None = None, database: str | None = None):
        from neo4j import GraphDatabase

        self.uri = uri or config.NEO4J_URI
        self.user = user or config.NEO4J_USER
        self.password = password if password is not None else config.NEO4J_PASSWORD
        self.database = database or config.NEO4J_DATABASE
        if not self.password:
            raise RuntimeError("Neo4j 密码为空：请在环境变量或 .streamlit/secrets.toml 里配置 NEO4J_PASSWORD")
        self.driver = GraphDatabase.driver(self.uri, auth=(self.user, self.password))
        self.driver.verify_connectivity()
        self.ensure_schema()

    def close(self) -> None:
        self.driver.close()

    def _run(self, cypher: str, **params):
        with self.driver.session(database=self.database) as s:
            return [r.data() for r in s.run(cypher, **params)]

    # ------------------------------------------------------------ schema
    def ensure_schema(self) -> None:
        labels = ["Patch", "Group", "Tree", "Measure", "Problem", "Indicator",
                  "Document", "Evidence", "Policy", "Threat"]
        stmts = []
        for lab in labels:
            key = "evidence_id" if lab == "Evidence" else "uid"
            stmts.append(
                f"CREATE CONSTRAINT {R('c')}_{lab.lower()} IF NOT EXISTS "
                f"FOR (n:{L(lab)}) REQUIRE n.{key} IS UNIQUE"
            )
        # 只给会用来查的字段建索引
        stmts += [
            f"CREATE INDEX {R('i')}_patch_name IF NOT EXISTS FOR (n:{L('Patch')}) ON (n.name)",
            f"CREATE INDEX {R('i')}_measure_name IF NOT EXISTS FOR (n:{L('Measure')}) ON (n.name)",
            f"CREATE INDEX {R('i')}_tree_name IF NOT EXISTS FOR (n:{L('Tree')}) ON (n.name)",
            f"CREATE INDEX {R('i')}_ev_doc IF NOT EXISTS FOR (n:{L('Evidence')}) ON (n.doc_id)",
            f"CREATE INDEX {R('i')}_ev_status IF NOT EXISTS FOR (n:{L('Evidence')}) ON (n.status)",
            f"CREATE INDEX {R('i')}_doc_doi IF NOT EXISTS FOR (n:{L('Document')}) ON (n.doi)",
        ]
        for s in stmts:
            try:
                self._run(s)
            except Exception as e:  # 权限不足或已存在的旧约束，不阻塞启动
                print(f"[warn] 建约束/索引失败：{e}")

    # ------------------------------------------------------------ 基础实体
    def upsert_patch(self, p: dict) -> None:
        self._run(
            f"""MERGE (n:{L('Patch')} {{uid:$uid}})
                SET n.name=$name, n.forest_type=$ft, n.elev_band=$eb""",
            uid=p["uid"], name=p.get("name", ""), ft=p.get("forest_type", ""),
            eb=p.get("elev_band", ""),
        )

    def upsert_group(self, g: dict) -> None:
        self._run(
            f"""MERGE (n:{L('Group')} {{uid:$uid}})
                SET n.name=$name, n.individuals=$n
                WITH n
                MATCH (p:{L('Patch')} {{uid:$patch}})
                MERGE (n)-[:{R('LIVES_IN')}]->(p)""",
            uid=g["uid"], name=g.get("name", ""), n=int(g.get("individuals") or 0),
            patch=g.get("patch", ""),
        )

    def upsert_tree(self, t: dict) -> None:
        self._run(
            f"""MERGE (n:{L('Tree')} {{uid:$uid}})
                SET n.name=$name, n.role=$role""",
            uid=t["uid"], name=t.get("name", ""), role=t.get("role", ""),
        )

    def upsert_measure(self, m: dict) -> None:
        self._run(
            f"""MERGE (n:{L('Measure')} {{uid:$uid}})
                SET n.name=$name, n.cost=$cost, n.risk=$risk""",
            uid=m["uid"], name=m.get("name", ""), cost=m.get("cost", ""), risk=m.get("risk", ""),
        )

    def upsert_problem(self, p: dict, indicator_uid: str) -> None:
        self._run(
            f"""MERGE (n:{L('Problem')} {{uid:$uid}})
                SET n.name=$name
                WITH n
                MERGE (i:{L('Indicator')} {{uid:$ind}})
                SET i.name=$ind_name
                MERGE (n)-[:{R('MEASURED_BY')}]->(i)""",
            uid=p["uid"], name=p.get("name", ""), ind=indicator_uid,
            ind_name=p.get("target_indicator", ""),
        )

    # ------------------------------------------------------------ 文献与证据
    def upsert_document(self, doc: dict) -> str:
        self._run(
            f"""MERGE (d:{L('Document')} {{uid:$uid}})
                SET d.title=$title, d.year=$year, d.doi=$doi,
                    d.source_type=$st, d.identity_status=$ids,
                    d.availability=$av, d.locator=$loc""",
            uid=doc["uid"], title=doc.get("title", ""), year=int(doc.get("year") or 0),
            doi=doc.get("doi", ""), st=doc.get("source_type", "journal"),
            ids=doc.get("identity_status", "pending"), av=doc.get("availability", "abstract"),
            loc=doc.get("file", ""),
        )
        return doc["uid"]

    def upsert_evidence(self, card: EvidenceCard) -> str:
        d = card.to_dict()
        # list/dict 字段转 JSON 字符串，Neo4j 属性只存标量
        for k in ("grade_reasons", "counter_search"):
            d[k] = json.dumps(d.get(k) or ([] if k == "grade_reasons" else {}), ensure_ascii=False)
        # Neo4j 不允许属性值为 null：空值直接不写，读的时候按“未报告”处理
        props = {k: v for k, v in d.items() if v is not None}
        self._run(
            f"""MERGE (e:{L('Evidence')} {{evidence_id:$evidence_id}})
                SET e += $props
                WITH e
                MATCH (doc:{L('Document')} {{uid:$doc_id}})
                MERGE (doc)-[:{R('HAS_EVIDENCE')}]->(e)""",
            evidence_id=d["evidence_id"], doc_id=d["doc_id"], props=props,
        )
        return d["evidence_id"]

    def link_evidence_patch(self, evidence_id: str, patch_uid: str) -> None:
        self._run(
            f"""MATCH (e:{L('Evidence')} {{evidence_id:$eid}})
                MATCH (p:{L('Patch')} {{uid:$pid}})
                MERGE (e)-[:{R('ABOUT')}]->(p)""",
            eid=evidence_id, pid=patch_uid,
        )

    def upsert_decision(self, measure_uid: str, problem_uid: str, edge: dict) -> None:
        """一条决策边 = 一个措施针对一个问题的一次可用结论。"""
        self._run(
            f"""MATCH (m:{L('Measure')} {{uid:$m}})
                MATCH (p:{L('Problem')} {{uid:$p}})
                MERGE (m)-[d:{R('DECISION')} {{problem_uid:$p}}]->(p)
                SET d += $props""",
            m=measure_uid, p=problem_uid,
            props={
                "indicator": edge.get("indicator", ""),
                "condition": edge.get("condition", ""),
                "effect": edge.get("effect", ""),
                "time_to_effect": edge.get("time_to_effect", ""),
                "cost": edge.get("cost", ""),
                "risk": edge.get("risk", ""),
                "confidence": edge.get("confidence", "极低"),
                "evidence_ids": json.dumps(edge.get("evidence_ids", []), ensure_ascii=False),
                "migration_level": int(edge.get("migration_level", 3)),
                "status": edge.get("status", "参考"),
            },
        )

    def annotate(self, evidence_id: str, status: str, reviewer: str = "",
                 note: str = "") -> None:
        if status not in ("approved", "rejected", "pending", "conflict"):
            raise ValueError(f"非法状态：{status}")
        self._run(
            f"""MATCH (e:{L('Evidence')} {{evidence_id:$eid}})
                SET e.status=$s, e.reviewer=$r, e.review_note=$n,
                    e.reviewed_at=toString(datetime())""",
            eid=evidence_id, s=status, r=reviewer, n=note,
        )

    # ------------------------------------------------------------ 查询
    def get_patch(self, patch_uid: str) -> dict | None:
        rows = self._run(
            f"MATCH (p:{L('Patch')} {{uid:$uid}}) RETURN p{{.*}} AS p LIMIT 1",
            uid=patch_uid,
        )
        return rows[0]["p"] if rows else None

    def list_decisions(self, problem_uid: str, limit: int = 50) -> list[dict]:
        rows = self._run(
            f"""MATCH (m:{L('Measure')})-[d:{R('DECISION')}]->(p:{L('Problem')} {{uid:$uid}})
                RETURN m.uid AS measure_uid, m.name AS measure,
                       m.cost AS measure_cost, m.risk AS measure_risk,
                       d{{.*}} AS edge
                ORDER BY d.confidence DESC
                LIMIT $limit""",
            uid=problem_uid, limit=int(limit),
        )
        return rows

    def get_evidence(self, evidence_ids: list[str], limit: int = 50) -> list[dict]:
        if not evidence_ids:
            return []
        rows = self._run(
            f"""MATCH (e:{L('Evidence')})
                WHERE e.evidence_id IN $ids
                RETURN e{{.*}} AS e
                LIMIT $limit""",
            ids=evidence_ids[:limit], limit=int(limit),
        )
        return [r["e"] for r in rows]

    def approved_evidence(self, limit: int = 800) -> list[dict]:
        rows = self._run(
            f"""MATCH (e:{L('Evidence')})
                WHERE e.status = 'approved'
                RETURN e{{.*}} AS e
                LIMIT $limit""",
            limit=int(limit),
        )
        return [r["e"] for r in rows]

    def list_pending(self, limit: int = 200) -> list[dict]:
        rows = self._run(
            f"""MATCH (e:{L('Evidence')})
                WHERE e.status = 'pending'
                RETURN e{{.*}} AS e
                LIMIT $limit""",
            limit=int(limit),
        )
        return [r["e"] for r in rows]

    def coverage(self) -> dict:
        """证据覆盖条的数据：本地、同林型、外推、已驳回各几条。"""
        rows = self._run(
            f"""MATCH (e:{L('Evidence')})
                RETURN e.migration_level AS lvl, e.status AS status, count(*) AS n"""
        )
        out = {"local": 0, "same_forest": 0, "external": 0, "rejected": 0, "total": 0}
        for r in rows:
            n = int(r["n"])
            out["total"] += n
            if r.get("status") == "rejected":
                out["rejected"] += n
                continue
            lvl = int(r["lvl"]) if r.get("lvl") is not None else 3
            if lvl == 0:
                out["local"] += n
            elif lvl == 1:
                out["same_forest"] += n
            else:
                out["external"] += n
        return out

    def stats(self) -> dict:
        rows = self._run(
            f"""MATCH (n)
                WHERE any(l IN labels(n) WHERE l STARTS WITH $p)
                UNWIND labels(n) AS lab
                RETURN lab, count(*) AS n""",
            p=config.NEO4J_LABEL_PREFIX,
        )
        return {r["lab"].replace(config.NEO4J_LABEL_PREFIX, ""): int(r["n"]) for r in rows}

    def delete_evidence_by_doc(self, doc_uid: str) -> None:
        """重接同一篇文献前，先清掉它旧的证据卡。"""
        self._run(
            f"""MATCH (doc:{L('Document')} {{uid:$uid}})-[:{R('HAS_EVIDENCE')}]->(e:{L('Evidence')})
                DETACH DELETE e""", uid=doc_uid)

    def doc_stats(self) -> dict:
        rows = self._run(
            f"MATCH (d:{L('Document')}) RETURN d.availability AS av, d.source_type AS st")
        out = {"total": 0, "fulltext": 0, "abstract": 0, "record": 0, "demo": 0}
        for r in rows:
            if r.get("st") == "demo":
                out["demo"] += 1
                continue
            out["total"] += 1
            k = r.get("av") or "record"
            out[k] = out.get(k, 0) + 1
        return out

    def known_files(self) -> set[str]:
        rows = self._run(f"MATCH (d:{L('Document')}) RETURN d.locator AS f")
        return {r["f"] for r in rows if r.get("f")}

    def clear_v2(self) -> None:
        """只删本前缀的节点，绝不碰旧版 HR_ 的图。"""
        self._run(
            """MATCH (n)
               WHERE any(l IN labels(n) WHERE l STARTS WITH $p)
               DETACH DELETE n""",
            p=config.NEO4J_LABEL_PREFIX,
        )


def get_store(backend: str | None = None):
    backend = (backend or config.GRAPH_BACKEND).lower()
    if backend == "sqlite":
        from .store_sqlite import SQLiteStore
        return SQLiteStore()
    if backend in ("", "auto", "neo4j"):
        return Neo4jStore()
    raise ValueError(f"未知存储后端：{backend}（可选 sqlite / neo4j）")
