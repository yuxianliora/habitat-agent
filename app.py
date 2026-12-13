"""入口：默认进入 v2 证据评价版。

旧版（文献管理 / 图谱审核 / 知识图谱 / 问图谱 / 决策报告 / 评测自检）
原样保留在 app_legacy.py，需要回滚时把这个文件换回去即可。

云端（Streamlit Community Cloud）没有 Neo4j，所以默认用 SQLite；
本地仍可用 HABITAT_V2_BACKEND=neo4j 走图数据库。
"""
import os
import pathlib
import runpy

import streamlit as st

# 云端 secrets 写进环境变量：v2 的 config 在 import 时读环境变量，顺序不能反
try:
    _SECRETS = dict(st.secrets)
except Exception:
    _SECRETS = {}

for _k in ("DEEPSEEK_API_KEY", "HABITAT_V2_LLM_API_KEY", "HABITAT_V2_LLM_BASE_URL",
           "HABITAT_V2_LLM_MODEL", "HABITAT_V2_LLM_MODE", "HABITAT_V2_BACKEND"):
    if _k in _SECRETS and _k not in os.environ:
        os.environ[_k] = str(_SECRETS[_k])

if os.environ.get("DEEPSEEK_API_KEY") and not os.environ.get("HABITAT_V2_LLM_API_KEY"):
    os.environ["HABITAT_V2_LLM_API_KEY"] = os.environ["DEEPSEEK_API_KEY"]
os.environ.setdefault("HABITAT_V2_LLM_MODE", "openai")
os.environ.setdefault("HABITAT_V2_BACKEND", "sqlite")

ROOT = pathlib.Path(__file__).resolve().parent
runpy.run_path(str(ROOT / "v2" / "app.py"), run_name="__main__")
