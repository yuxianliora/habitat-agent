"""v2 全局配置。

原则：所有阈值、路径、模型参数集中在这里，业务代码里不写数字。
旧版（E:\\海南长臂猿生境修复智能体）保持不动，v2 自成一套。
"""
from __future__ import annotations

import os
import pathlib
import sys
import tomllib

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent   # ...\v2
PROJECT_DIR = BASE_DIR.parent                                # ...\海南长臂猿生境修复智能体
DATA_DIR = BASE_DIR / "data"
DOC_DIR = BASE_DIR / "docs"
REPORT_DIR = BASE_DIR / "reports"

for _p in (DATA_DIR, DOC_DIR, REPORT_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# 第三方包装在 E:\pylibs，不占 C 盘
_LIB = pathlib.Path("E:/pylibs")
if _LIB.exists() and str(_LIB) not in sys.path:
    sys.path.append(str(_LIB))

# ---------------------------------------------------------------- 存储后端
# v2 默认 Neo4j；测试或没有 Neo4j 时设 HABITAT_V2_BACKEND=memory
GRAPH_BACKEND = os.getenv("HABITAT_V2_BACKEND", "neo4j").lower()
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
# 和旧版（HR_）分开，避免两套图互相污染
NEO4J_LABEL_PREFIX = os.getenv("HABITAT_V2_PREFIX", "HRV2_")


def _load_secrets() -> dict:
    """读上一级项目的 .streamlit/secrets.toml，只取本文件需要的键。"""
    p = PROJECT_DIR / ".streamlit" / "secrets.toml"
    if not p.exists():
        return {}
    try:
        return tomllib.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


_S = _load_secrets()
if not NEO4J_PASSWORD:
    NEO4J_PASSWORD = str(_S.get("NEO4J_PASSWORD") or "")

# ---------------------------------------------------------------- 大模型
# mock：完全离线，规则抽取，用来跑通链路和单测
# openai：任意 OpenAI 兼容接口（DeepSeek、方舟、本地 vLLM）
LLM_MODE = os.getenv("HABITAT_V2_LLM_MODE", "mock").lower()
LLM_BASE_URL = os.getenv("HABITAT_V2_LLM_BASE_URL", str(_S.get("LLM_BASE_URL") or "https://api.deepseek.com/v1"))
LLM_API_KEY = os.getenv("HABITAT_V2_LLM_API_KEY", str(_S.get("LLM_API_KEY") or ""))
LLM_MODEL = os.getenv("HABITAT_V2_LLM_MODEL", str(_S.get("LLM_MODEL") or "deepseek-chat"))
LLM_TIMEOUT = int(os.getenv("HABITAT_V2_LLM_TIMEOUT", "90"))

# ---------------------------------------------------------------- 证据阈值
MIN_QUOTE_CHARS = 8          # 原话短于这个长度不当作证据
MIN_SAMPLE_FOR_HIGH = 10     # 样本量低于此值，把握度降一档
MIN_YEARS_FOR_HIGH = 2.0     # 研究年限低于此值，把握度降一档
CARD_SCHEMA_VERSION = "2.0"

GRADE_ORDER = ["极低", "低", "中", "高"]

# 迁移距离：数字越大，离“本地证据”越远
MIGRATION_SAME_PATCH = 0
MIGRATION_SAME_FOREST = 1
MIGRATION_SAME_SPECIES = 2
MIGRATION_OTHER_SPECIES = 3

# ---------------------------------------------------------------- 问题规则
# 监测指标 -> 问题。阈值是项目红线，改这里，不改代码。
PROBLEM_RULES: list[dict] = [
    {
        "uid": "problem:food_scarcity",
        "name": "食源资源匮乏",
        "indicator": "fig_density_per_ha",
        "op": "<",
        "threshold": 2.0,
        "unit": "株/公顷",
        "measure": "猿食植物补植",
        "target_indicator": "食源植物相对多度",
    },
    {
        "uid": "problem:fragmentation",
        "name": "栖息地破碎化",
        "indicator": "patch_isolation_km",
        "op": ">",
        "threshold": 3.0,
        "unit": "公里",
        "measure": "绳索廊道",
        "target_indicator": "廊道使用频次",
    },
    {
        "uid": "problem:canopy_deficit",
        "name": "郁闭度不足",
        "indicator": "canopy_cover_pct",
        "op": "<",
        "threshold": 60.0,
        "unit": "%",
        "measure": "封育巡护",
        "target_indicator": "郁闭度",
    },
    {
        "uid": "problem:forest_degradation",
        "name": "林型退化",
        "indicator": "food_species_richness",
        "op": "<",
        "threshold": 5,
        "unit": "种",
        "measure": "择伐与带状改造",
        "target_indicator": "林分结构",
    },
    {
        "uid": "problem:human_disturbance",
        "name": "人为干扰偏强",
        "indicator": "human_disturbance_index",
        "op": ">",
        "threshold": 0.6,
        "unit": "指数",
        "measure": "封育巡护",
        "target_indicator": "干扰强度",
    },
    {
        "uid": "problem:population_isolation",
        "name": "种群隔离",
        "indicator": "group_count",
        "op": "<",
        "threshold": 3,
        "unit": "群",
        "measure": "生态搬迁",
        "target_indicator": "家域面积",
    },
]

# 措施清单：第一版只做生境修复，不做执法/社区/旅游
MEASURES: list[dict] = [
    {"uid": "measure:replant", "name": "猿食植物补植", "cost": "中", "risk": "需防先锋树种压制"},
    {"uid": "measure:corridor", "name": "绳索廊道", "cost": "低", "risk": "成年个体可能不通过"},
    {"uid": "measure:thinning", "name": "择伐与带状改造", "cost": "中", "risk": "施工期扰动"},
    {"uid": "measure:enclosure", "name": "封育巡护", "cost": "低", "risk": "见效慢"},
    {"uid": "measure:resettle", "name": "生态搬迁", "cost": "高", "risk": "社会影响大"},
]

# 斑块基础事实（第一版手工录入；以后从监测表/GIS 同步）
PATCHES: list[dict] = [
    {"uid": "patch:BWL-01", "name": "斧头岭", "forest_type": "低地雨林", "elev_band": "400-800"},
    {"uid": "patch:BWL-02", "name": "东崩岭", "forest_type": "山地雨林", "elev_band": "800-1200"},
    {"uid": "patch:BWL-03", "name": "雅加大岭", "forest_type": "山地雨林", "elev_band": "1200-1600"},
]

# 家庭群基础事实（示例值，正式使用前必须用监测报告核对）
GROUPS: list[dict] = [
    {"uid": "group:A", "name": "A 群", "patch": "patch:BWL-01", "individuals": 5},
    {"uid": "group:B", "name": "B 群", "patch": "patch:BWL-01", "individuals": 4},
    {"uid": "group:C", "name": "C 群", "patch": "patch:BWL-02", "individuals": 6},
    {"uid": "group:D", "name": "D 群", "patch": "patch:BWL-02", "individuals": 3},
]

# 树种基础事实（role: food / roost / pioneer）
TREES: list[dict] = [
    {"uid": "tree:高山榕", "name": "高山榕", "role": "food"},
    {"uid": "tree:黄毛榕", "name": "黄毛榕", "role": "food"},
    {"uid": "tree:海南蒲桃", "name": "海南蒲桃", "role": "food"},
    {"uid": "tree:南亚松", "name": "南亚松", "role": "pioneer"},
    {"uid": "tree:黄牛木", "name": "黄牛木", "role": "pioneer"},
]


def describe() -> str:
    if GRAPH_BACKEND == "sqlite":
        return f"库：SQLite（v2/data/v2.db，随仓库发布）｜模型：{LLM_MODE}"
    if GRAPH_BACKEND == "memory":
        return f"库：内存（仅演示，不落盘）｜模型：{LLM_MODE}"
    return f"库：Neo4j {NEO4J_URI} 前缀 {NEO4J_LABEL_PREFIX}｜模型：{LLM_MODE}"
