"""全局配置。所有阈值、后端选择、模型参数集中在这里，代码里不写死数字。"""
from __future__ import annotations

import os
import pathlib
import sys

BASE_DIR = pathlib.Path(__file__).resolve().parent

# 第三方驱动装在 E:\pylibs（不占 C 盘），这里自动挂进模块搜索路径，
# 免得每次都要手动设 PYTHONPATH。
_LIB = pathlib.Path("E:/pylibs")
if _LIB.exists() and str(_LIB) not in sys.path:
    sys.path.append(str(_LIB))

DATA_DIR = BASE_DIR / "data"
DOC_DIR = DATA_DIR / "docs"
DB_DIR = DATA_DIR / "db"
REPORT_DIR = DATA_DIR / "reports"

for _p in (DATA_DIR, DOC_DIR, DB_DIR, REPORT_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- 存储后端
# sqlite：本地文件库，开箱即用，用于开发与离线验证
# neo4j ：图数据库，正式汇报 / 课题交付用
GRAPH_BACKEND = os.getenv("HABITAT_GRAPH_BACKEND", "sqlite").lower()
SQLITE_PATH = DB_DIR / "habitat.db"

NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
# 标签前缀。同一个库里已经有别的项目的图谱时，加前缀把两套图隔开，
# 互不污染，也能单独 MATCH (n:HR_...) DETACH DELETE n 清理。
NEO4J_LABEL_PREFIX = os.getenv("NEO4J_LABEL_PREFIX", "")

# ---------------------------------------------------------------- 大模型
# mock：完全离线，用本体里的关键词规则模拟抽取与判断，用于跑通流程和单元验证
# openai：任意 OpenAI 兼容接口（含豆包方舟、DeepSeek、本地 vLLM），改 base_url 即可
LLM_MODE = os.getenv("HABITAT_LLM_MODE", "mock").lower()
LLM_BASE_URL = os.getenv("HABITAT_LLM_BASE_URL", "https://api.openai.com/v1")
LLM_API_KEY = os.getenv("HABITAT_LLM_API_KEY", "")
LLM_MODEL = os.getenv("HABITAT_LLM_MODEL", "gpt-4o-mini")
LLM_TIMEOUT = int(os.getenv("HABITAT_LLM_TIMEOUT", "90"))
LLM_TEMPERATURE = float(os.getenv("HABITAT_LLM_TEMPERATURE", "0.0"))

# ---------------------------------------------------------------- 判定阈值
CONF_L1 = 0.75          # 强证据线：达到才允许物化成关系边
CONF_L2 = 0.50          # 弱证据线：低于此值直接丢弃
TITLE_MATCH_VERIFY = 90       # 标题相似度 >= 90 判为真实文献
TITLE_MATCH_SUSPICIOUS = 60   # 60~90 之间进人工复核
MIN_DOC_CHARS = 5000          # 上传文献正文最少字符数
MAX_CHUNK_CHARS = 1200        # 分块上限，超过就切
RETRY_TIMES = 3               # 网络类失败重试次数


# ---------------------------------------------------------------- 云端密钥
# 在 Streamlit Cloud 上，密钥放 .streamlit/secrets.toml，不进代码库。
# 这里把 secrets 的值覆盖到环境变量同级，优先级高于默认值、低于已设置的环境变量。
# 命令行 / 自动化测试里没有 Streamlit 运行时，就直接读同一个文件，免得两套口径。
def _load_secrets() -> dict:
    try:
        import streamlit as _st

        return dict(_st.secrets)
    except Exception:
        pass
    try:
        import tomllib

        p = BASE_DIR / ".streamlit" / "secrets.toml"
        if p.exists():
            return tomllib.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


_secrets = _load_secrets()
if _secrets:

    def _pick(env_name: str, secret_key: str, current):
        """环境变量第一优先，没设过用 secrets，都没有才用默认值。"""
        env_value = os.getenv(env_name)
        if env_value not in (None, ""):
            return env_value
        secret_value = _secrets.get(secret_key)
        if secret_value not in (None, ""):
            return secret_value
        return current

    GRAPH_BACKEND = str(_pick("HABITAT_GRAPH_BACKEND", "GRAPH_BACKEND", GRAPH_BACKEND)).lower()
    NEO4J_URI = _pick("NEO4J_URI", "NEO4J_URI", NEO4J_URI)
    NEO4J_USER = _pick("NEO4J_USER", "NEO4J_USER", NEO4J_USER)
    NEO4J_PASSWORD = _pick("NEO4J_PASSWORD", "NEO4J_PASSWORD", NEO4J_PASSWORD)
    NEO4J_LABEL_PREFIX = _pick("NEO4J_LABEL_PREFIX", "NEO4J_LABEL_PREFIX", NEO4J_LABEL_PREFIX)
    LLM_MODE = str(_pick("HABITAT_LLM_MODE", "LLM_MODE", LLM_MODE)).lower()
    LLM_BASE_URL = _pick("HABITAT_LLM_BASE_URL", "LLM_BASE_URL", LLM_BASE_URL)
    LLM_API_KEY = _pick("HABITAT_LLM_API_KEY", "LLM_API_KEY", LLM_API_KEY)
    LLM_MODEL = _pick("HABITAT_LLM_MODEL", "LLM_MODEL", LLM_MODEL)
