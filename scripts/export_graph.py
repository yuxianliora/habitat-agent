"""把 Neo4j 里的证据子图导出成一个 SQLite 文件，供免服务器部署版使用。

只导出决策线真正用到的四类数据：
    1. 海南长臂猿 --受威胁于--> 威胁因素（权重、证据句、出处、来源等级）
    2. 措施实体 --修复作用于/改善/保护--> 任意实体（同上）
    3. 措施节点名（用于别名核对）
    4. 节点计数（界面上的"图谱在线"角标）

用法（在能连上 Neo4j 的机器上跑一次，然后把生成的 data/habitat_graph.db 提交到仓库）：
    python scripts/export_graph.py --out data/habitat_graph.db
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REL_TYPES = ["修复作用于", "改善", "保护"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS threats (
    threat TEXT PRIMARY KEY,
    weight REAL, evidence TEXT, source_file TEXT, source_tier TEXT
);
CREATE TABLE IF NOT EXISTS measure_edges (
    measure TEXT, rel TEXT, target TEXT, target_labels TEXT,
    weight REAL, evidence TEXT, source_file TEXT, source_tier TEXT,
    PRIMARY KEY (measure, rel, target)
);
CREATE TABLE IF NOT EXISTS measure_names (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS counts (label TEXT PRIMARY KEY, c INTEGER);
CREATE TABLE IF NOT EXISTS entity_edges (
    src TEXT, rel TEXT, dst TEXT,
    src_type TEXT, dst_type TEXT,
    weight REAL, source_file TEXT, evidence TEXT,
    PRIMARY KEY (src, rel, dst)
);
CREATE INDEX IF NOT EXISTS idx_entity_edges_src ON entity_edges(src);
CREATE INDEX IF NOT EXISTS idx_entity_edges_dst ON entity_edges(dst);
"""


def connect_neo4j():
    from neo4j import GraphDatabase

    uri = os.getenv("NEO4J_URI") or "neo4j://localhost:7687"
    user = os.getenv("NEO4J_USERNAME") or "neo4j"
    pwd = os.getenv("NEO4J_PASSWORD") or "12345678"
    return GraphDatabase.driver(uri, auth=(user, pwd))


def run(driver, q, **kw):
    with driver.session() as s:
        return [dict(r) for r in s.run(q, **kw)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "habitat_graph.db"))
    ap.add_argument("--env", default="", help="可指定 .env 路径，默认沿用环境变量")
    args = ap.parse_args()

    if args.env:  # 从指定的 .env 读连接信息，不依赖 python-dotenv
        for line in Path(args.env).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))

    driver = connect_neo4j()

    threats = run(driver, """
        MATCH (s:物种 {id:'海南长臂猿'})-[r:受威胁于]->(t:威胁因素)
        RETURN t.id AS threat, r.weight AS weight, r.description AS evidence,
               r.source_file AS source_file, r.source_tier AS source_tier
    """)

    edges = run(driver, """
        MATCH (m:__Entity__)-[r]->(t:__Entity__)
        WHERE type(r) IN $rels
        RETURN m.id AS measure, type(r) AS rel, t.id AS target, labels(t) AS target_labels,
               r.weight AS weight, r.description AS evidence,
               r.source_file AS source_file, r.source_tier AS source_tier
    """, rels=REL_TYPES)

    names = run(driver, "MATCH (m:修复措施) RETURN DISTINCT m.id AS id")

    # 全部语义关系（排除实体消歧用的 SIMILAR 噪声边），供知识图谱视图使用
    all_edges = run(driver, """
        MATCH (a:__Entity__)-[r]->(b:__Entity__)
        WHERE type(r) <> 'SIMILAR'
        RETURN a.id AS src, type(r) AS rel, b.id AS dst,
               labels(a) AS src_labels, labels(b) AS dst_labels,
               r.weight AS weight, r.source_file AS source_file,
               coalesce(r.evidence_text, r.description, '') AS evidence
    """)

    counts = {}
    for label in ("__Entity__", "__Chunk__", "__Document__"):
        rows = run(driver, f"MATCH (n:{label}) RETURN count(n) AS c")
        counts[label] = rows[0]["c"] if rows else 0
    driver.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    con = sqlite3.connect(out)
    con.executescript(SCHEMA)
    con.executemany(
        "INSERT OR REPLACE INTO threats VALUES (?,?,?,?,?)",
        [(t["threat"], t.get("weight") or 0.0, t.get("evidence") or "",
          t.get("source_file") or "", t.get("source_tier") or "") for t in threats],
    )
    con.executemany(
        "INSERT OR REPLACE INTO measure_edges VALUES (?,?,?,?,?,?,?,?)",
        [(e["measure"], e["rel"], e["target"], json.dumps(e.get("target_labels") or [], ensure_ascii=False),
          e.get("weight") or 0.0, e.get("evidence") or "", e.get("source_file") or "",
          e.get("source_tier") or "") for e in edges],
    )
    con.executemany("INSERT OR REPLACE INTO measure_names VALUES (?)", [(n["id"],) for n in names])
    con.executemany("INSERT OR REPLACE INTO counts VALUES (?,?)", list(counts.items()))

    def _labels(x):
        labs = [l for l in (x or []) if l != "__Entity__"]
        return labs[0] if labs else "未知"

    con.executemany(
        "INSERT OR REPLACE INTO entity_edges VALUES (?,?,?,?,?,?,?,?)",
        [(e["src"], e["rel"], e["dst"], _labels(e.get("src_labels")), _labels(e.get("dst_labels")),
          e.get("weight") or 0.0, e.get("source_file") or "", (e.get("evidence") or "")[:260])
         for e in all_edges],
    )
    con.commit()
    con.close()

    print(f"导出完成: {out} ({out.stat().st_size/1024:.1f} KB)")
    print(f"  威胁关系 {len(threats)} 条 | 措施连边 {len(edges)} 条 | 措施节点 {len(names)} 个 "
          f"| 实体间关系 {len(all_edges)} 条 | 计数 {counts}")


if __name__ == "__main__":
    main()
