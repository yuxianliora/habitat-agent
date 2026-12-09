"""从 Neo4j 取真实证据：威胁清单、措施-威胁连边。查不到就如实说查不到。"""

from __future__ import annotations

from typing import Any, Dict, List

from habitat_agent.rules_engine import THREAT_KEYWORDS


def _safe_run(driver, query: str, **kw) -> List[Dict[str, Any]]:
    if driver is None:
        return []
    try:
        with driver.session() as s:
            return [dict(r) for r in s.run(query, **kw)]
    except Exception:
        return []


def fetch_threats(driver) -> List[Dict[str, Any]]:
    """海南长臂猿 -> 受威胁于 -> 威胁因素，带证据句与来源文件。"""
    q = """
    MATCH (s:物种 {id:'海南长臂猿'})-[r:受威胁于]->(t:威胁因素)
    RETURN t.id AS threat, r.weight AS weight, r.description AS evidence,
           r.source_file AS source_file, r.source_tier AS source_tier
    """
    rows = _safe_run(driver, q)
    return [
        {
            "threat": r["threat"],
            "weight": r.get("weight") or 0.0,
            "evidence": r.get("evidence") or "",
            "source_file": r.get("source_file") or "",
            "source_tier": r.get("source_tier") or "",
        }
        for r in rows
    ]


def rank_threats(threats: List[Dict[str, Any]], deg_names: List[str], top: int = 3) -> List[Dict[str, Any]]:
    """按'与本斑块退化类型的相关度 + 图谱权重'排序。"""
    keys: List[str] = []
    for d in deg_names:
        keys.extend(THREAT_KEYWORDS.get(d, []))

    scored = []
    for t in threats:
        hit = sum(1 for k in keys if k in t["threat"])
        score = round((t["weight"] or 0) + 0.15 * min(hit, 3), 3)
        scored.append({**t, "relevance_hits": hit, "score": score})

    scored.sort(key=lambda x: (-x["score"], x["threat"]))
    return scored[:top]


def fetch_measure_evidence(driver, aliases: List[str]) -> List[Dict[str, Any]]:
    """按措施的同义名去库里找节点，取出它连到的威胁/物种/栖息地。"""
    q = """
    MATCH (m:__Entity__) WHERE m.id IN $aliases
    MATCH (m)-[r]->(t:__Entity__)
    WHERE type(r) IN ['修复作用于','改善','保护']
    RETURN m.id AS measure, type(r) AS rel, t.id AS target, labels(t) AS target_labels,
           r.weight AS weight, r.description AS evidence, r.source_file AS source_file,
           r.source_tier AS source_tier
    """
    rows = _safe_run(driver, q, aliases=aliases)

    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows:
        key = (r["measure"], r["rel"], r["target"])
        if key in seen:
            continue
        seen.add(key)
        labels = [l for l in (r.get("target_labels") or []) if l != "__Entity__"]
        out.append({
            "measure": r["measure"],
            "rel": r["rel"],
            "target": r["target"],
            "target_type": labels[0] if labels else "",
            "weight": r.get("weight") or 0.0,
            "evidence": r.get("evidence") or "",
            "source_file": r.get("source_file") or "",
            "source_tier": r.get("source_tier") or "",
        })
    out.sort(key=lambda x: -(x["weight"] or 0))
    return out


def fetch_measure_name_nodes(driver, aliases: List[str]) -> List[str]:
    q = """
    MATCH (m:修复措施) WHERE m.id IN $aliases
    RETURN DISTINCT m.id AS id
    """
    return [r["id"] for r in _safe_run(driver, q, aliases=aliases)]


def graph_stats(driver) -> Dict[str, int]:
    stats = {}
    for label in ("__Entity__", "__Chunk__", "__Document__"):
        rows = _safe_run(driver, f"MATCH (n:{label}) RETURN count(n) AS c")
        stats[label] = rows[0]["c"] if rows else 0
    return stats
