"""免服务器的本地图谱驱动。

云端部署（Streamlit Community Cloud 等免费平台）跑不起 Neo4j，于是把决策线
真正用到的四类数据导出成 SQLite（scripts/export_graph.py 生成），再用这个类
伪装成 neo4j 的 driver，这样 graph_evidence.py / run_assessment.py 一行都不用改。

只支持本仓库实际发出的四条查询，按查询里的特征串分派到对应 SQL；
认不出的查询返回空列表（与 Neo4j 不可用时的行为一致，报告会注明"未连接图谱"）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List


class _Result(list):
    """模拟 neo4j Result 的最小行为：可迭代、可下标、支持 .single()。"""

    def single(self):
        return self[0] if self else None


class _Session:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._con = None

    def __enter__(self):
        self._con = sqlite3.connect(str(self.db_path))
        self._con.row_factory = sqlite3.Row
        return self

    def __exit__(self, *exc):
        if self._con is not None:
            self._con.close()
        return False

    # --- 四条查询的分派 ---------------------------------------------------
    def run(self, query: str, **kw) -> _Result:
        rows = list(self._con.execute(self._translate(query, kw)))
        return _Result(dict(r) for r in rows)

    def _translate(self, query: str, kw: Dict[str, Any]) -> str:
        q = " ".join(query.split())

        if "受威胁于" in q:
            return ("SELECT threat, weight, evidence, source_file, source_tier "
                    "FROM threats ORDER BY weight DESC")

        if "修复作用于" in q:
            aliases = kw.get("aliases") or []
            if not aliases:
                return "SELECT * FROM measure_edges WHERE 0"
            quoted = ",".join("'" + str(a).replace("'", "''") + "'" for a in aliases)
            return (
                "SELECT measure, rel, target, target_labels, weight, evidence, "
                f"source_file, source_tier FROM measure_edges WHERE measure IN ({quoted}) "
                "ORDER BY weight DESC"
            )

        if "修复措施" in q and "DISTINCT m.id" in q:
            aliases = kw.get("aliases") or []
            if not aliases:
                return "SELECT id FROM measure_names WHERE 0"
            quoted = ",".join("'" + str(a).replace("'", "''") + "'" for a in aliases)
            return f"SELECT id FROM measure_names WHERE id IN ({quoted})"

        if "count(" in q:
            for label in ("__Entity__", "__Chunk__", "__Document__"):
                if f":{label}" in q:
                    return f"SELECT c FROM counts WHERE label = '{label}'"
            return "SELECT 0 AS c"

        return "SELECT 1 AS __unknown WHERE 0"


class LocalGraphDriver:
    """与 neo4j.GraphDatabase.driver 接口兼容的最小实现（只读）。"""

    is_local = True

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)

    def session(self) -> _Session:
        return _Session(self.db_path)

    def close(self) -> None:  # 与 neo4j driver 保持同名
        return None

    def stats(self) -> Dict[str, int]:
        with self.session() as s:
            rows = [s.run("MATCH (n:__Entity__) RETURN count(n) AS c"),
                    s.run("MATCH (n:__Chunk__) RETURN count(n) AS c"),
                    s.run("MATCH (n:__Document__) RETURN count(n) AS c")]
        keys = ("__Entity__", "__Chunk__", "__Document__")
        return {k: (r[0]["c"] if r else 0) for k, r in zip(keys, rows)}


def export_payload(db_path: str | Path) -> Dict[str, Any]:
    """导出给前端用的瘦身副本（可选，用于调试）。"""
    with sqlite3.connect(str(db_path)) as con:
        con.row_factory = sqlite3.Row
        return {
            "threats": [dict(r) for r in con.execute("SELECT * FROM threats")],
            "counts": {r["label"]: r["c"] for r in con.execute("SELECT * FROM counts")},
        }


if __name__ == "__main__":
    import sys

    db = sys.argv[1] if len(sys.argv) > 1 else "data/habitat_graph.db"
    d = LocalGraphDriver(db)
    print(json.dumps(d.stats(), ensure_ascii=False))
