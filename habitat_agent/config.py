"""路径、规则文件、图数据连接（可在免服务器环境下运行）。

与本地开发版的区别只有两处：
    1. ROOT 改成相对本文件定位，不再写死 E:\\graph-rag-agent；
    2. neo4j_driver() 优先连 Neo4j，连不上或没配 Neo4j 时，自动退回
       由 scripts/export_graph.py 导出的 SQLite 证据库（data/habitat_graph.db）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

import yaml

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "habitat_agent"
RULES_DIR = AGENT_DIR / "rules"
SAMPLES_DIR = AGENT_DIR / "samples"
REPORTS_DIR = ROOT / "reports"
LOCAL_GRAPH_DB = ROOT / "data" / "habitat_graph.db"


def load_env() -> None:
    """读仓库根目录的 .env（给本地调试用；云端用平台的环境变量/密钥）。"""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def load_yaml(name: str) -> Dict[str, Any]:
    path = RULES_DIR / name
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_rules() -> Dict[str, Any]:
    """一次性加载两张规则表。"""
    deg = load_yaml("degradation_rules.yaml")
    mea = load_yaml("measures.yaml")
    return {
        "degradation": deg,
        "measures": mea,
        "version": f"degradation_rules v{deg.get('version')} / measures v{mea.get('version')}",
    }


def local_graph_driver():
    """SQLite 证据库驱动；库文件不存在就返回 None。"""
    if not LOCAL_GRAPH_DB.exists():
        return None
    try:
        from habitat_agent.local_graph import LocalGraphDriver

        return LocalGraphDriver(LOCAL_GRAPH_DB)
    except Exception:
        return None


def neo4j_driver():
    """只读连接。优先 Neo4j，失败退回本地 SQLite，二者都没有才返回 None。"""
    load_env()
    uri = os.getenv("NEO4J_URI", "")
    if uri and os.getenv("HABITAT_FORCE_LOCAL", "0") != "1":
        try:
            from neo4j import GraphDatabase

            return GraphDatabase.driver(
                uri,
                auth=(os.getenv("NEO4J_USERNAME", ""), os.getenv("NEO4J_PASSWORD", "")),
            )
        except Exception:
            pass
    return local_graph_driver()
