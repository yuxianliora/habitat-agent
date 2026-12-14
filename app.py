"""Streamlit 界面：文献管理 / 图谱审核 / 知识图谱 / 问图谱（含处置报告）/ 评测自检。

启动：streamlit run app.py
云端：Streamlit Community Cloud 上无法访问本机 Neo4j，这里会自动退回 SQLite，
      并用内置样例数据把流程跑通，保证打开就能看到东西。
"""
from __future__ import annotations
# 触发重新部署：2026-12-11 11:2x

import os
import html as _html
import pathlib
import re
import time
import json
import urllib.parse

import streamlit as st
from streamlit.components.v1 import html as st_html

import audit
import config
import ask
import docget
import eval_extraction
import eval_cross
import evidence_view
import expert
import graph
import graph_snapshot
import graph_view
import check_claim
import cite
import llm as llm_mod
import lit_view
import ontology
import pipeline
import report
import search
import survey as survey_mod
import survey_nl
import threading
import traps
import verify

st.set_page_config(page_title="海南长臂猿生境修复智能体", page_icon="🌿", layout="wide")


def _inject_style() -> None:
    """只调观感：底色、字阶、卡片边界、按钮高度。不改任何一处布局与功能。"""
    st.markdown(
        """
<style>
:root{--ink:#1B2E24;--muted:#6C7A72;--line:#E2E8DE;--card:#FFFFFF;--accent:#2F7D5C;--accent-soft:#EDF4EE;}
[data-testid="stAppViewContainer"]{background:
   radial-gradient(1200px 420px at 8% -8%, #EFF5EC 0%, rgba(239,245,236,0) 62%),
   linear-gradient(180deg,#FBFAF6 0%,#F7F8F3 100%);}
.block-container{padding-top:2rem;max-width:1180px;}
h1,h2,h3,h4{font-family:"PingFang SC","Microsoft YaHei","Source Han Sans SC",system-ui,sans-serif;}
[data-testid="stAppViewContainer"]::before{content:"";position:fixed;top:0;left:0;right:0;height:4px;
   background:linear-gradient(90deg,#2F7D5C 0%,#7FB069 45%,#D9B26A 100%);z-index:999;}
h1{font-size:1.95rem!important;letter-spacing:-.01em;color:#14301F;font-weight:600;}
h1::after{content:"";display:block;width:56px;height:3px;margin-top:10px;border-radius:2px;
   background:linear-gradient(90deg,#2F7D5C,#8FBF6E);}
h2{font-size:1.28rem!important;margin-top:1.9rem!important;color:#173A27;}
h3{font-size:1.1rem!important;color:#173A27;background:linear-gradient(90deg,var(--accent-soft),rgba(237,244,238,0));
   border-left:4px solid var(--accent);border-radius:0 10px 10px 0;padding:7px 12px;margin-top:1.5rem!important;}
h4{font-size:1rem!important;color:var(--ink);}
p,li{color:#2A3630;line-height:1.65;}
[data-testid="stCaptionContainer"] p{color:var(--muted);font-size:12.5px;line-height:1.6;}
[data-testid="stForm"]{background:var(--card);border:1px solid var(--line);border-radius:16px;
   padding:18px 20px 16px;box-shadow:0 3px 14px rgba(31,43,37,.05);}
[data-testid="stMetric"]{background:var(--card);border:1px solid var(--line);
   border-radius:14px;padding:14px 16px;box-shadow:0 2px 8px rgba(31,43,37,.05);}
[data-testid="stMetricLabel"] p{font-size:12px;color:var(--muted);}
[data-testid="stMetricValue"]{font-size:1.5rem;color:#173A27;}
.stButton>button,.stLinkButton>a{border-radius:10px;min-height:40px;font-weight:500;border:1px solid transparent;}
.stButton>button[kind="secondary"],.stLinkButton>a{background:#FFFFFF;border-color:#DCE4D9;color:#2A3630;}
.stButton>button[kind="secondary"]:hover,.stLinkButton>a:hover{border-color:var(--accent);color:var(--accent);}
.stButton>button[kind="primary"]{background:linear-gradient(135deg,#3B8F6A,#2C7355);border:none;
   box-shadow:0 4px 12px rgba(47,125,92,.28);}
[data-testid="stExpander"]{background:var(--card);border:1px solid var(--line);border-radius:12px;
   box-shadow:0 1px 3px rgba(31,43,37,.04);}
[data-testid="stExpander"] summary{font-weight:500;color:#22402E;}
div[data-testid="stVerticalBlockBorderWrapper"]{border:1px solid var(--line)!important;border-radius:16px!important;
   background:var(--card);box-shadow:0 2px 10px rgba(31,43,37,.05);}
[data-testid="stSidebar"]{background:linear-gradient(180deg,#F2F6EF,#FAFBF7);border-right:1px solid var(--line);}
[data-testid="stSidebar"] h1{font-size:1.15rem!important;color:#173A27;}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p{color:#3A4A40;}
[data-testid="stFileUploader"] section{border:1.5px dashed #BCCDBF;border-radius:14px;background:#FCFDFB;}
hr{border-color:var(--line);}
</style>
        """,
        unsafe_allow_html=True,
    )


_inject_style()


# ---------------------------------------------------------------- 流水线后台跑
# 为什么放后台：Streamlit 的按钮在脚本跑的时候点不动。把流水线丢到线程里，
# 页面就一直能响应，右上角那个“立即停止”才真的按得下去。

def _pipe_worker(job: dict) -> None:
    """后台线程：只写 job 里的数据，一律不碰 st.*。"""
    lines, t0, store = job["lines"], job["t0"], job["store"]

    def log(msg: str) -> None:
        lines.append(f"[{time.time() - t0:6.1f}s] {msg}")

    def on_stage(stage: str, status: str, cnt: int) -> None:
        job["done"] += 1
        zh = pipeline.STAGE_ZH.get(stage, stage)
        if status == "cancelled":
            return
        mark = "失败" if cnt < 0 else ("本次跳过" if status == "skipped" else f"{cnt} 条")
        lines.append(f"[{time.time() - t0:6.1f}s] ✔ {zh} 这一步完成：{mark}")

    try:                     # 记下开跑前库里已有的证据，用于“删掉这次新抽的”
        job["before"] = {c["claim_id"] for c in store.list_claims()}
    except Exception:        # noqa: BLE001
        job["before"] = set()

    try:
        res = pipeline.run_pipeline(job["docs"], store=store, llm=job["client"],
                                    force=job["force"], on_stage=on_stage, on_log=log,
                                    should_stop=job["stop"].is_set)
        job["run_id"] = res.get("run_id")
        job["cancelled"] = bool(res.get("cancelled"))
        job["out"] = res.get("summary") or {}
        job["skipped"] = res.get("skipped_docs") or []
        if not job["cancelled"]:
            try:
                job["n_edges"] = pipeline.rebuild_edges(store)
            except Exception as e:  # noqa: BLE001
                log(f"关系边重建没成功（{type(e).__name__}: {e}），抽取结果已经存好了")
        if job.get("purge"):
            # 用户点了“停下并删掉这次抽的”：只删本次新出现的证据，开跑前就有的不动
            fresh = [c["claim_id"] for c in store.list_claims()
                     if c["claim_id"] not in (job.get("before") or set())]
            n_del = store.delete_claims(fresh) if hasattr(store, "delete_claims") else 0
            try:
                job["n_edges"] = pipeline.rebuild_edges(store)
            except Exception:  # noqa: BLE001
                pass
            job["purged"] = n_del
            log(f"已删掉这次新抽的 {n_del} 条证据，关系边按剩下的证据重建好了")
            job["cancelled"] = True
        if hasattr(store, "flush_now"):
            store.flush_now()
        log("流水线结束" if not job["cancelled"] else "已停止，抽到的证据都保留在库里")
    except Exception as e:  # noqa: BLE001
        job["error"] = f"{type(e).__name__}: {e}"
        log(f"出错停下：{job['error']}")
    finally:
        job["finished"] = True


@st.fragment(run_every="1s")
def _pipe_live() -> None:
    """每秒自己刷一次，负责画进度、画直播、接“立即停止”。"""
    job = st.session_state.get("pipe_job")
    if not job:
        return
    if not job["started"]:
        job["started"] = True
        threading.Thread(target=_pipe_worker, args=(job,), daemon=True).start()

    n = job["n_stage"]
    done = job["done"]
    if job["finished"]:
        bar_text = "已结束" if job["cancelled"] else "跑完了"
    else:
        bar_text = f"第 {done}/{n} 步进行中（已经跑了 {time.time() - job['t0']:.0f} 秒）"
    st.progress(1.0 if job["finished"] else min(done / n, 1.0), text=bar_text)

    if not job["finished"]:
        c1, c2 = st.columns([1, 1])
        if c1.button("⏹ 立即停止（已抽到的证据都留着）", type="secondary"):
            job["stop"].set()
            st.rerun(scope="fragment")
        if c2.button("⏹ 停下并删掉这次抽的", type="secondary"):
            job["stop"].set()
            job["purge"] = True
            st.rerun(scope="fragment")
        st.caption("左边那个只是停手，已经抽到的留着；右边那个停手之后，把**这次跑出来**的证据也一起删掉"
                   "（开跑前就有的不动）。两个都在下一小步生效，不用等它跑完。")
    elif job.get("purged"):
        st.warning(f"已停止，并删掉这次新抽的 {job['purged']} 条证据。"
                   "开跑前库里已有的证据一条没动，关系边已按剩下的证据重建。")
    elif job["cancelled"]:
        st.warning("已按你的要求停止。已经抽到并写进库的，全都留着；"
                   "下次再点开始会跳过这些，不会重复花钱。")
    elif job["error"]:
        st.error(f"跑一半出错停了：{job['error']}")

    lines = job["lines"]
    st.caption("执行过程直播（最新一行在最上面）：哪篇文章、哪一块正文、抽出了什么、"
               "依据哪句原文，都逐行写着。")
    st.code("\n".join(list(reversed(lines[-120:]))), language=None, height=420,
            wrap_lines=True)

    if job["finished"] and not job["cancelled"] and not job["error"]:
        st.session_state["run_id"] = job["run_id"]
        st.success(f"全部跑完，运行编号 {job['run_id']}。"
                   f"关系边已按当前证据重建 {job['n_edges']} 条，不用再点别的。")
        if job.get("skipped"):
            st.warning("这 " + str(len(job["skipped"])) + " 篇之前已经抽过，本次跳过：" +
                       "；".join(x["title"] for x in job["skipped"][:6]))
        for stage, cnt in (job["out"] or {}).items():
            st.markdown(f"- {pipeline.STAGE_ZH.get(stage, stage)}："
                        f"{'失败' if cnt < 0 else str(cnt) + ' 条'}")
        if st.button("清掉这块直播窗"):
            st.session_state.pop("pipe_job", None)
            st.rerun()

# 云端判定：Streamlit Cloud 的代码目录固定在 /mount/src 下
IS_CLOUD = pathlib.Path("/mount/src").exists()
if IS_CLOUD and "localhost" in str(config.NEO4J_URI):
    config.GRAPH_BACKEND = "sqlite"      # 云端连不到本机图数据库，退回文件库


DEMO_TEXT = """⚠ 本文档为项目组编写的演示用合成文本，不是真实文献，仅用于验证流水线能否跑通。
真实项目请替换为你自己检索或上传的文献，系统会对每篇文献做存在性校验。

海南长臂猿以榕属植物的果实为主要食源。

海南长臂猿栖息于霸王岭。

栖息地破碎化严重威胁海南长臂猿的种群存续。

道路建设导致生境斑块隔离加剧。

食源植物补植可修复低地雨林的食源缺口。

食源植物补植需要高山榕等榕属植物。

廊道建设能够修复被隔离的生态廊道。

封山育林有助于修复退化的山地雨林。

限制放牧可缓解放牧对林下更新的干扰。

巡护监测能减少盗猎威胁。

郁闭度反映生境斑块的结构质量。

海南长臂猿分布于白沙。

讨论：封山育林可能缓解放牧干扰。
"""

# 演示用监测数据：三个斑块分别代表「确实退化」「本来很好」「高海拔错配」三种情形
DEMO_SURVEYS = [
    {"patch_id": "BWL-01", "survey_date": "2026-11-15", "region_id": "霸王岭",
     "patch_area_ha": 320.0, "canopy_cover_pct": 52.0, "elevation_m": 780.0, "slope_deg": 22.0,
     "patch_isolation_km": 4.5, "fig_density_per_ha": 1.2, "food_species_richness": 4.0,
     "group_count": 2.0, "individual_count": 9.0, "road_distance_m": 80.0,
     "human_disturbance_index": 0.72, "annual_rain_mm": 1900.0},
    {"patch_id": "BWL-02", "survey_date": "2026-11-16", "region_id": "霸王岭",
     "patch_area_ha": 540.0, "canopy_cover_pct": 71.0, "elevation_m": 910.0, "slope_deg": 18.0,
     "patch_isolation_km": 1.2, "fig_density_per_ha": 3.6, "food_species_richness": 7.0,
     "group_count": 5.0, "individual_count": 21.0, "road_distance_m": 320.0,
     "human_disturbance_index": 0.35, "annual_rain_mm": 2050.0},
    {"patch_id": "BWL-03", "survey_date": "2026-11-17", "region_id": "霸王岭",
     "patch_area_ha": 180.0, "canopy_cover_pct": 48.0, "elevation_m": 1580.0, "slope_deg": 30.0,
     "patch_isolation_km": 5.1, "fig_density_per_ha": 1.0, "food_species_richness": 3.0,
     "group_count": 2.0, "individual_count": 8.0, "road_distance_m": 60.0,
     "human_disturbance_index": 0.80, "annual_rain_mm": 1750.0},
]


def seed_demo(store) -> str:
    """把内置演示文献灌进去跑一遍，让人一打开就能看到完整结果。

    文本内嵌在代码里，不依赖数据文件——云端解包目录里有没有 data 都不影响。
    """
    doc_dir = config.DOC_DIR
    doc_dir.mkdir(parents=True, exist_ok=True)
    doc = doc_dir / "sample_doc.txt"
    if not doc.exists():
        doc.write_text(DEMO_TEXT, encoding="utf-8")
    doc_id = store.upsert_literature({
        "title": "海南长臂猿生境因子与修复措施（项目组演示合成文本）",
        "doi": "", "year": 2026, "source": "user_upload",
        "verify_status": "user_uploaded", "verify_reason": "内置演示文本，非真实文献",
        "path": str(doc), "file_hash": verify.file_sha256(doc),
    })
    pipeline.run_pipeline([doc_id], store=store, llm=llm_mod.get_llm("mock"))
    for r in DEMO_SURVEYS:
        store.add_survey(r)
    return doc_id


@st.cache_resource
def bootstrap():
    # 云端临时目录是空的，先把上一次的整库快照取回来，再开库
    if config.PERSIST_ON:
        _ok, _msg = graph_snapshot.pull()
        st.session_state["persist_msg"] = _msg
    try:
        store = graph.get_store()
    except Exception as exc:  # noqa: BLE001
        # 云端图数据库连不上（地址错、密码错、配额满）不能让整个页面白屏，
        # 退回临时文件库照常演示，同时把原因挂在侧栏，别假装连上了。
        st.session_state["db_error"] = str(exc)
        store = graph.SQLiteStore(str(config.SQLITE_PATH))
    if config.PERSIST_ON and str(getattr(store, "backend", "")) == "sqlite":
        store = graph_snapshot.SnapshotStore(store)
    if store.list_literature():
        return store
    try:
        seed_demo(store)
    except Exception as exc:  # noqa: BLE001
        # 灌数据失败不能把整个页面拖垮，页面上给个手动按钮兜底
        st.session_state["seed_error"] = str(exc)
    return store


store = bootstrap()

# 大模型预设：选一家，地址和模型名自动填好，用户只管填 key；最后一项留给自己填
MODEL_PRESETS = {
    "豆包方舟 · Seed 2.1 lite（便宜、够用）":
        ("https://ark.cn-beijing.volces.com/api/v3", "doubao-seed-2-1-lite-260915"),
    "DeepSeek · deepseek-chat":
        ("https://api.deepseek.com", "deepseek-chat"),
    "Kimi（月之暗面）· moonshot-v1-8k":
        ("https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    "智谱 GLM · glm-4-flash":
        ("https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    "通义千问 · qwen-plus":
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    "OpenAI · gpt-4o-mini":
        ("https://api.openai.com/v1", "gpt-4o-mini"),
    "自定义（自己填接口地址和模型名）": ("", ""),
}
_PRESET_NAMES = list(MODEL_PRESETS)
_CUSTOM = _PRESET_NAMES[-1]


def _preset_for(base: str, model: str) -> str:
    """反查：现在配的地址和模型对得上哪一家，对不上就是自定义。"""
    for name, (b, m) in MODEL_PRESETS.items():
        if b and base.rstrip("/") == b.rstrip("/") and model == m:
            return name
    return _CUSTOM

# ---------------- 记住 key：写进你这个页面的网址里，刷新、关掉重开都还在
# 为什么不用 cookie：实测 Streamlit Cloud 的 st.context.cookies 读不到浏览器 cookie（返回空），
# 写在网址参数里是唯一能跨刷新生效的办法。它只跟着这个网址走，换台电脑打开新网址就得重填。
# 代价：网址里会带着 key，别把地址栏整条链接发给别人，也别在带地址栏的截图里露出来。


def _qp_get(name: str) -> dict:
    raw = st.query_params.get(name)
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _qp_set(name: str, payload: dict | None) -> None:
    if payload is None:
        try:
            st.query_params.pop(name, None)
        except Exception:  # noqa: BLE001
            pass
    else:
        st.query_params[name] = json.dumps(payload, ensure_ascii=False)


# ---------------- 访客自己的 key：本站不代付模型费用，谁要用谁填
st.session_state.setdefault("my_base", "https://api.deepseek.com")
st.session_state.setdefault("my_model", "deepseek-chat")
_ck = _qp_get("k1")
if _ck.get("k") and not st.session_state.get("my_key"):
    st.session_state["my_key"] = _ck["k"]
    st.session_state["my_base"] = _ck.get("b") or st.session_state["my_base"]
    st.session_state["my_model"] = _ck.get("m") or st.session_state["my_model"]
    st.session_state["key_restored"] = True
with st.sidebar.expander("① 填你自己的大模型 Key（必填，否则不能用）", expanded=True):
    st.caption("这个网站不提供免费模型额度。抽文献、翻译、问图谱，都用你自己选的模型、"
               "花你自己的钱（几分钱级别）。")
    st.caption("**这台设备只填一次**：勾了下面那个「记住」，key 就写进你这个页面的网址里，"
               "刷新、关掉重开都还在；换电脑、换浏览器打开就得重填。"
               "代价是网址里会带 key——别把地址栏整条链接发给别人，截图别露出地址栏。公用电脑别勾。")
    if "my_preset_box" not in st.session_state:
        st.session_state["my_preset_box"] = _preset_for(
            st.session_state.get("my_base", ""), st.session_state.get("my_model", ""))
    _mp = st.selectbox("用哪个模型（地址和模型名已帮你填好）", _PRESET_NAMES, key="my_preset_box")
    if MODEL_PRESETS[_mp][0] and _mp != st.session_state.get("my_preset_applied"):
        st.session_state["my_base"] = MODEL_PRESETS[_mp][0]
        st.session_state["my_model"] = MODEL_PRESETS[_mp][1]
        st.session_state["my_preset_applied"] = _mp
    st.text_input("API Key（只需要填这一项）", type="password", key="my_key")
    with st.expander("高级：接口地址和模型名（一般不用动）"):
        st.text_input("接口地址", key="my_base")
        st.text_input("模型名", key="my_model",
                      help="豆包方舟填模型 ID（如 doubao-seed-2-1-lite-260915）；DeepSeek 填 deepseek-chat。")
        st.caption(f"现在实际在用：{st.session_state.get('my_base','')} ｜ "
                   f"{st.session_state.get('my_model','')}")
    st.checkbox("在这台设备上记住（刷新不用重填）", value=True, key="remember_key")
    kc1, kc2 = st.columns(2)
    if kc1.button("用这个 key", use_container_width=True, type="primary"):
        llm_mod.set_runtime(st.session_state.get("my_key", ""),
                            st.session_state.get("my_base", ""),
                            st.session_state.get("my_model", ""))
        if st.session_state.get("remember_key"):
            _qp_set("k1", {"k": st.session_state.get("my_key", ""),
                           "b": st.session_state.get("my_base", ""),
                           "m": st.session_state.get("my_model", "")})
        else:
            _qp_set("k1", None)
        st.rerun()
    if kc2.button("清空", use_container_width=True):
        st.session_state["my_key"] = ""
        st.session_state["key_restored"] = False
        llm_mod.set_runtime("", "", "")
        _qp_set("k1", None)
        st.rerun()
    if st.session_state.get("key_restored") and st.session_state.get("my_key"):
        st.caption("（这台设备上次填过的 key 已自动填好，可以直接用。）")

if st.session_state.get("my_key"):
    llm_mod.set_runtime(st.session_state.get("my_key", ""),
                        st.session_state.get("my_base", ""),
                        st.session_state.get("my_model", ""))

# ---------------- 第二个模型：可选，只用来交叉验证“你到底抽得准不准”
st.session_state.setdefault("cr_base", "https://ark.cn-beijing.volces.com/api/v3")
st.session_state.setdefault("cr_model", "doubao-seed-2-1-lite-260915")
_ck2 = _qp_get("k2")
if _ck2.get("k") and not st.session_state.get("cr_key"):
    st.session_state["cr_key"] = _ck2["k"]
    st.session_state["cr_base"] = _ck2.get("b") or st.session_state["cr_base"]
    st.session_state["cr_model"] = _ck2.get("m") or st.session_state["cr_model"]
with st.sidebar.expander("② 第二个模型（可选，用来交叉验证）", expanded=False):
    st.caption("换一个模型独立把原文再抽一遍，两个都抽到的才叫稳。"
               "**这个功能强弱取决于第二个模型本身**：换个更强的模型，分歧指出的地方更有参考价值；"
               "换同一个模型等于自己跟自己比，说明力很弱。不填也能用全站，只是交叉验证按钮会灰着。")
    if "cr_preset_box" not in st.session_state:
        st.session_state["cr_preset_box"] = _preset_for(
            st.session_state.get("cr_base", ""), st.session_state.get("cr_model", ""))
    _cp = st.selectbox("用哪个模型（地址和模型名已帮你填好）", _PRESET_NAMES,
                       key="cr_preset_box")
    if MODEL_PRESETS[_cp][0] and _cp != st.session_state.get("cr_preset_applied"):
        st.session_state["cr_base"] = MODEL_PRESETS[_cp][0]
        st.session_state["cr_model"] = MODEL_PRESETS[_cp][1]
        st.session_state["cr_preset_applied"] = _cp
    st.text_input("第二个模型的 Key（只需要填这一项）", type="password", key="cr_key")
    with st.expander("高级：接口地址和模型名（一般不用动）"):
        st.text_input("接口地址", key="cr_base")
        st.text_input("模型名", key="cr_model",
                      help="豆包方舟填模型 ID（如 doubao-seed-2-1-lite-260915）；OpenAI 填 gpt-4o-mini 这类名字。")
        st.caption(f"现在实际在用：{st.session_state.get('cr_base','')} ｜ "
                   f"{st.session_state.get('cr_model','')}")
    st.checkbox("在这台设备上记住这个 key", value=True, key="remember_key2")
    if st.button("用这个第二个模型", use_container_width=True):
        llm_mod.set_cross(st.session_state.get("cr_key", ""),
                          st.session_state.get("cr_base", ""),
                          st.session_state.get("cr_model", ""))
        if st.session_state.get("remember_key2"):
            _qp_set("k2", {"k": st.session_state.get("cr_key", ""),
                           "b": st.session_state.get("cr_base", ""),
                           "m": st.session_state.get("cr_model", "")})
        else:
            _qp_set("k2", None)
        st.rerun()

if st.session_state.get("cr_key"):
    llm_mod.set_cross(st.session_state.get("cr_key", ""),
                      st.session_state.get("cr_base", ""),
                      st.session_state.get("cr_model", ""))
client = llm_mod.get_llm()

# 能不能花钱调模型：填了自己的 key 才行（站长那把不会被白用）
MODEL_OK = (not config.REQUIRE_OWN_KEY) or llm_mod.runtime_active()
CROSS_OK = llm_mod.cross_active()
if not MODEL_OK:
    st.sidebar.error("还没填自己的 API Key：抽取、翻译、问答都用不了，只能看已有数据。")
else:
    st.sidebar.success("已用你自己的 key，花费算你的（几分钱一次）。")


def flush_store() -> None:
    """重要操作结束后立刻把整库回存云端，别等 3 秒节流，防止重启回滚。"""
    if hasattr(store, "flush_now"):
        ok, msg = store.flush_now()
        if not ok:
            st.warning(f"云端快照回存失败：{msg}")


def zh_text(text: str) -> str:
    """英文自动中文：返回这句英文的中文，没翻过就先记下，页面末尾统一翻一次。
    关掉侧栏那个勾就一律返回空字符串，一个字都不花钱。"""
    t = " ".join((text or "").split())
    if not t or not st.session_state.get("zh_auto", True):
        return ""
    cache = st.session_state.setdefault("zh_done", {})
    if t in cache:
        return cache[t]
    tries = st.session_state.setdefault("zh_try", {})
    if tries.get(t, 0) >= 2:          # 连着两次没翻出来才放弃，不再一次失败就永久跳过
        return ""
    todo = st.session_state.setdefault("zh_todo", [])
    if t not in todo and len(todo) < 120:
        todo.append(t)
    return ""


def zh_flush() -> None:
    """页面画完后，把这一页遇到但还没翻的英文一次性翻掉（一次模型调用），然后重画。"""
    if not MODEL_OK:
        st.session_state["zh_todo"] = []
        return
    todo = st.session_state.get("zh_todo") or []
    if not todo or not st.session_state.get("zh_auto", True):
        st.session_state["zh_todo"] = []
        return
    batch = todo[:10]
    st.session_state["zh_todo"] = todo[25:]
    tries = st.session_state.setdefault("zh_try", {})
    with st.spinner(f"正在把这一页的 {len(batch)} 句英文翻成中文（一次调用，翻过就记住）……"):
        got, err = search.translate_lines_dbg(batch)
    if err:
        for t in batch:
            tries[t] = tries.get(t, 0) + 1
        st.caption("这几句这次没翻成：" + err)
        return
    cache = st.session_state.setdefault("zh_done", {})
    for i, t in enumerate(batch):
        if got.get(i):
            cache[t] = got[i]
        else:
            tries[t] = tries.get(t, 0) + 1
    st.session_state["zh_done"] = cache
    st.rerun()

def level_help() -> None:
    """三档证据到底怎么判出来的，做成一按就展开的说明，页面里到处可以引用。"""
    with st.expander("「很稳 / 含糊 / 废」这三档到底按什么判的？（点开看，判完机器会自动写理由）"):
        st.markdown(
            "机器给每一句证据打一个分，满分 1.00，然后按分数线切三档：\n"
            "- **0.75 以上 → 很稳**：原话能在原文里逐字找到、关系是明说的、"
            "而且不是从“方法”“讨论”“结论”这种不该下结论的地方抽出来的；\n"
            "- **0.50 ~ 0.74 → 含糊**：上面几条有哪一条被扣了分，话没说死，得人来判断；\n"
            "- **0.50 以下 → 废**：扣得太多；或者复读一遍原文发现“这句话根本不支持这个结论”，"
            "直接判 0 分；或者原话在原文里**根本搜不到**，这种不给分、直接作废（常见于模型自己编句子）。")
        st.markdown(
            "**具体怎么扣分（一分一分扣在哪儿）**\n"
            "- 引文里出现 `may / might / likely / suggest / possibly / 可能 / 或许 / 推测 / 倾向于` "
            "这类没把话说死的词：**扣 0.25**；\n"
            "- 从**摘要**抽的：扣 0.05；从**讨论**章节抽的：扣 0.15；"
            "从**结论**章节抽的：扣 0.20；从**方法**章节抽的：扣 0.30"
            "（方法里写的是“我们怎么做”，本来就不该拿来当结论）；\n"
            "- 再让模型自己复读一遍原句，问“这句话真的能推出这个结论吗”："
            "答“推不出、相反” → **直接 0 分**；答“不确定” → 只给 0.55；答“能推出” → 给 1.00；\n"
            "- 最后**取两个分数里小的那个**，避免规则宽松、模型宽松时互相放水。")
        st.markdown(
            "**举个算得出来的例子**\n"
            "- `gibbon protection curbs poaching`（正文、动词 curbs 很明确、模型判能推出）"
            "→ 1.00 → 很稳；\n"
            "- `canopy cover may promote...` 且出自结论章 → 1.00 − 0.25 − 0.20 = 0.55 → 含糊；\n"
            "- 方法章里带 `may` 的一句 → 1.00 − 0.25 − 0.30 = 0.45 → 废。")
        st.caption("每条证据下面那行「为什么是这个状态」写的就是它被卡在哪一条，"
                   "比如“引文无法在原文定位”“主语类型不在本体里”。")

st.sidebar.title("生境修复智能体")
st.sidebar.checkbox("英文自动翻成中文（整站生效；翻过的记住，一页最多一次调用）",
                    value=True, key="zh_auto")
if st.session_state.get("page") == "决策报告":
    st.session_state["page"] = "问图谱"
_PAGES = ["问图谱", "知识图谱", "文献管理", "体检与审核"]
_qp = None
try:
    _qp = st.query_params.get("p")
except Exception:
    _qp = None
if _qp in ("图谱审核", "一键体检"):
    _qp = "体检与审核"
if _qp in _PAGES and not st.session_state.get("_qp_done"):
    st.session_state["page"] = _qp
st.session_state["_qp_done"] = True
page = st.sidebar.radio("功能", _PAGES, key="page")
st.sidebar.caption(f"存储后端：{store.backend}　抽取模式：{client.mode}")
st.sidebar.caption(ontology.describe())
st.sidebar.caption(config.describe())
if IS_CLOUD and not (config.IS_REMOTE_GRAPH or config.PERSIST_ON):
    st.sidebar.warning("数据不持久：云端现在用临时文件库，重启即清空。长期使用请配云端数据库（见 README）。")
if st.session_state.get("persist_msg"):
    st.sidebar.caption(f"快照：{st.session_state['persist_msg']}")
if st.session_state.get("db_error"):
    st.sidebar.error(f"持久库连接失败，已退回临时库：{st.session_state['db_error'][:120]}")

stats = store.stats()
st.sidebar.markdown(
    f"文献 {stats['literature']}（可用 {stats['literature_verified']}）  \n"
    f"证据 {stats['claim']}（其中很稳 {stats['claim_L1']}）  \n"
    f"待确认 {stats['claim_pending']}　说法矛盾 {stats['claim_conflict']}  \n"
    f"实体 {stats['entity']}　关系 {stats['edge']}"
)

_usage = llm_mod.get_usage()
with st.sidebar.expander("哪些操作花钱？（只有调模型才花钱）"):
    st.markdown(
        "**会调 DeepSeek 的操作**\n\n"
        "- 开始流水线：每段正文 1 次抽取 + 每条关系 1 次事实核查，文献越多越贵\n"
        "- 问图谱（知识图谱问答）：每问一句 1 次\n"
        "- 问图谱页下半段「给一块林子出处置报告」：识别那段话里的数字 1 次；"
        "生成报告时每条候选措施 1 次适宜性判断 + 1 次事实核查\n\n"
        "**不花钱的操作**\n\n"
        "- 检索文献、真伪校验（OpenAlex / Crossref 免费接口）\n"
        "- 上传文献、确认、作废、改值、重判说法矛盾、重建关系边\n"
        "- 下载报告、判据自检用例、抽取质量评测（只比对已有数据）")
    st.caption(f"自应用启动以来：调用 {_usage['calls']} 次，"
               f"输入 {_usage['prompt_tokens']} + 输出 {_usage['completion_tokens']} token。"
               "应用重启后清零。")


def _render_audit():
    """原来「图谱审核」页的全部内容：确认、作废、改值、说法矛盾重判。

    现在挂在「体检与审核」页最上面，不用再切页。"""
    st.markdown("**证据审核与说法矛盾裁决**")
    st.caption("确认 = 这条我认；作废 = 这条不成立，从图谱和统计里去掉（文献和原文都保留，随时点「确认」能恢复）。"
               "只有「很稳」的证据会自动画进图谱；"
               "「含糊」的，就算你点了确认，也不会被当成定论。")
    level_help()

    with st.expander("说法矛盾太多？先按地点层级重判一次（不会改动原文和证据等级）"):
        st.caption(
            "老规则把“分布于霸王岭 / 海南热带雨林国家公园 / 白沙”当成三条互相矛盾的结论。"
            "其实霸王岭就在国家公园里、跨白沙和昌江，是同一个地方的三种粒度。"
            "这个按钮会把历史说法矛盾退回待确认，按上下位关系重判：互为上下级的合并成一条边，"
            "同级的（例如低地雨林与山地雨林）仍然保留为说法矛盾，交给你裁决。")
        if st.button("按层级重判历史矛盾并重建关系边"):
            r = pipeline.reassess_conflicts(store)
            flush_store()
            st.success(f"重判完成：退回 {r['released']} 条，仍判定说法矛盾 {r['conflict']} 条，"
                       f"本次入库 {r['committed']} 条，当前关系边 {r['edges']} 条")
            st.rerun()

    _cross_llm = llm_mod.get_cross_llm() if CROSS_OK else None
    if "nli_cache" not in st.session_state:
        st.session_state["nli_cache"] = {}
    _nli_cache = st.session_state["nli_cache"]
    if _cross_llm is None:
        st.warning("第二个模型没配：现在只能验“原句在不在原文”，验不了“意思有没有被改”。"
                   "要去左侧「② 第二个模型」填一个和主模型不同的 key。")
    claims = store.list_claims(status="pending") + store.list_claims(status="conflict")
    STATUS_TEXT = {"pending": "待确认", "conflict": "说法打架",
                   "expert_approved": "已确认", "expert_rejected": "已作废"}
    if not claims:
        st.success("没有待确认的证据。")
    _LV = {"L1": "很稳", "L2": "含糊", "reject": "废"}
    _SIZE = 20
    _pg = int(st.session_state.get("rv_page", 0) or 0)
    _maxpg = max((len(claims) - 1) // _SIZE, 0) if claims else 0
    _pg = max(0, min(_pg, _maxpg))
    st.session_state["rv_page"] = _pg
    _batch = claims[_pg * _SIZE:(_pg + 1) * _SIZE]
    if claims:
        st.caption(f"共 {len(claims)} 条待审，这一页是第 {_pg * _SIZE + 1}–{_pg * _SIZE + len(_batch)} 条。"
                   "一页 20 条，好让第二个模型一条一条读得过来，页面不至于卡死。")
        _p1, _p2, _p3 = st.columns([1, 1, 4])
        if _p1.button("← 上一批", disabled=_pg == 0, key="rv_prev"):
            st.session_state["rv_page"] = _pg - 1
            st.rerun()
        if _p2.button("下一批 →", disabled=_pg >= _maxpg, key="rv_next"):
            st.session_state["rv_page"] = _pg + 1
            st.rerun()
    for c in _batch:
        title = f"{c['s_name']} —{ontology.REL_LABEL.get(c['rel'], c['rel'])}→ {c['o_name']}"
        _st = STATUS_TEXT.get(c["review_status"], c["review_status"])
        _lvw = _LV.get(c.get("evidence_level"), c.get("evidence_level") or "")
        with st.expander(f"{title}　机器把握 {c['confidence']}　{_lvw}　{_st}"):
            lit = store.get_literature(c.get("doc_id", "")) or {}
            _ttl = lit.get("title") or "未知"
            st.markdown(f"**来源**：{_ttl}　第 {c.get('page')} 页")
            _tzh = zh_text(_ttl)
            if _tzh:
                st.caption("文献名中文：" + _tzh)
            st.markdown(f"**原文**：「{c.get('quote')}」")
            _qzh = zh_text(c.get("quote"))
            if _qzh:
                st.info("中文：" + _qzh)

            # ---------------- 检验一：这条断言靠不靠得住 ----------------
            _ck = check_claim.check_claim(store, c, llm=_cross_llm, cache=_nli_cache)
            _v = _ck["verdict"]
            _vicon = {"可入库": "🟢", "参考": "🟡", "打回": "🔴", "待人工": "⚪"}.get(_v, "⚪")
            st.markdown(f"**检验结果：{_vicon} {_v}**"
                        + (f"　理由：{'；'.join(_ck['reasons'])}" if _ck["reasons"] else ""))
            if _cross_llm is not None and _ck["nli_note"]:
                st.caption(f"第二个模型读过这句：{_ck['nli_note']}")

            _ca, _cb = st.columns([3, 2])
            with _ca:
                if _ck["span"]["ok"] is True:
                    st.markdown(f"✅ 原句逐字一致｜{_ck['span']['where']}｜"
                                f"字符 {_ck['span']['start']}–{_ck['span']['end']}")
                elif _ck["span"]["ok"] is False:
                    st.markdown(f"🔴 {_ck['span']['note']}")
                else:
                    st.markdown(f"⚪ {_ck['span']['note']}")
                st.caption(f"说法强度：{_ck['strength']['note']}")
                if _ck["strength"]["flag"]:
                    st.markdown(f"🟡 {_ck['strength']['flag']}")
                st.caption(f"能不能用在这块地：{_ck['place']['note']}")
                if _ck["names"]:
                    st.caption("本库里写法相近（可能同一个东西）："
                               + "、".join(f"{x['name']}（相似 {x['score']}）" for x in _ck["names"][:3]))
                if _ck["conflicts"]:
                    st.caption("库里还有相反说法："
                               + "、".join(str(x["o"]) for x in _ck["conflicts"]))
            with _cb:
                if _ck["span"]["text"]:
                    with st.expander("看原文（这句已涂黄）"):
                        st_html(check_claim.quote_html(_ck["span"]), height=280, scrolling=True)

            if c.get("reject_reason"):
                st.warning(c["reject_reason"])
            c1, c2 = st.columns(2)
            if c1.button("确认", key=f"ok_{c['claim_id']}"):
                store.set_claim_status(c["claim_id"], "expert_approved")
                store.add_expert_edit({"claim_id": c["claim_id"], "action": "approve",
                                       "reviewer": "课题组成员", "reason": "人工复核通过"})
                pipeline.rebuild_edges(store)
                flush_store()
                st.rerun()
            if c2.button("作废", key=f"no_{c['claim_id']}"):
                store.set_claim_status(c["claim_id"], "expert_rejected", "专家作废")
                store.add_expert_edit({"claim_id": c["claim_id"], "action": "reject",
                                       "reviewer": "课题组成员", "old_value": c["o_name"],
                                       "reason": "专家作废"})
                flush_store()
                st.rerun()

            with st.form(key=f"ovr_{c['claim_id']}"):
                st.caption("改值：模型抽错了就自己改，改完自动采纳并留痕")
                os_, orel, oo = st.columns(3)
                n_s = os_.text_input("主语", value=c["s_name"], key=f"ns_{c['claim_id']}")
                n_rel = orel.selectbox("关系", list(ontology.RELATIONS),
                                       index=list(ontology.RELATIONS).index(c["rel"])
                                       if c["rel"] in ontology.RELATIONS else 0,
                                       format_func=lambda k: ontology.REL_LABEL.get(k, k),
                                       key=f"nr_{c['claim_id']}")
                n_o = oo.text_input("宾语", value=c["o_name"], key=f"no2_{c['claim_id']}")
                reason = st.text_input("改值理由（必填）", key=f"rs_{c['claim_id']}")
                if st.form_submit_button("改并采纳"):
                    try:
                        expert.override_claim(store, c["claim_id"], n_s, n_rel, n_o, reason)
                        st.success("已改值并采纳，关系边已重建")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

    st.divider()
    st.subheader("说法矛盾裁决：数值区间先做一次机器判断")
    conflicts = store.list_claims(status="conflict")
    notes = expert.conflict_notes(conflicts)
    if not notes:
        st.caption("当前没有单值关系的说法矛盾。")
    for n in notes:
        st.markdown(f"**{n['subject']} —{n['rel_label']}→** 共有 {len(n['claims'])} 条取值")
        for p in n["pairs"]:
            st.markdown(f"- 「{p['a']}」 vs 「{p['b']}」：{p['verdict']}，{p['note']}")
        for cl in n["claims"]:
            st.caption(f"　证据 {cl['claim_id']}　取值 {cl['object']}　置信度 {cl['confidence']}")

    st.divider()
    st.subheader("知识层关系边")
    edges = store.list_edges()
    if not edges:
        st.info("还没有被确认的关系。跑完流水线后这里会显示。")
    for e in edges[:100]:
        st.markdown(f"- {e['s_name']} —{ontology.REL_LABEL.get(e['rel'], e['rel'])}→ {e['o_name']}"
                    f"　置信度 {round(float(e['confidence']), 2)}　证据 {len(e.get('claim_ids', []))} 条")

    st.divider()
    st.subheader("专家修改留痕")
    edits = store.list_expert_edits()
    if not edits:
        st.caption("暂无")
    for ed in edits[:40]:
        st.markdown(f"- `{ed['ts']}` {ed['action']}　证据 {ed['claim_id']}　"
                    f"{ed.get('reason') or ''}　操作人 {ed.get('reviewer')}")


# ================================================================== 图谱可视化


# ================================================================== 第一页
if page == "文献管理":
    st.header("文献管理")
    st.caption("三件事在这一页做完：**搜文献** → **补全文**（缺正文的去「找全文」）→ **抽证据**（跑一次流水线）。"
               "下面按顺序排好了，从上往下走一遍就够。")

    if st.session_state.get("seed_error"):
        st.warning(f"启动时自动灌演示数据失败：{st.session_state['seed_error']}")
    if store.stats()["literature"] == 0:
        st.info("库里还是空的：先在下面搜一轮，或者直接拖 PDF 进来。")

    st.subheader("一、搜文献（最常用，先从这里开始）")
    st.markdown("**一个框，英文期刊库 + 中文免费刊一起搜**：搜到的给你链接，能免费下的当场入库。")

    with st.form("auto_search"):
        q = st.text_input(
            "搜什么（中文、英文都能填）",
            value="Hainan gibbon habitat restoration",
            key="search_q",
            placeholder="例：Hainan gibbon habitat restoration　/　海南长臂猿 栖息地 恢复",
        )
        r1, r2, r3 = st.columns([2, 1, 1])
        mode = r1.selectbox("搜完给我",
                            ["给我链接清单（我自己下 PDF）", "直接入库（能下的自动下）"])
        lim = r2.slider("要几条", 2, 10, 5)
        zh_t = r3.checkbox("题目翻成中文", value=True)
        with st.expander("更多设置（不点也行）"):
            fy = st.number_input("起始年份（0 不限）", 0, 2100, 0, step=1)
            oj = st.checkbox("只取正式期刊论文（排除预印本、会议摘要、学位论文）", value=True)
            sc = st.checkbox("按被引次数从高到低取（先要学界认可度高的）", value=False)
            dl = st.checkbox("直接入库时尝试下载开放获取全文", value=True)
        a1, a2 = st.columns([1, 1])
        go = a1.form_submit_button("🔍 开始搜", type="primary", use_container_width=True)
        nxt = a2.form_submit_button("换一批（同一个词往后翻）", use_container_width=True)

    with st.expander("这里到底能搜哪些库（就看这一处，就这么多）"):
        st.markdown(
            "- **英文期刊（已接通 3 个）** → OpenAlex（约三亿条）、Europe PMC（生命科学，长臂猿论文多）、"
            "Semantic Scholar（带一句机器摘要）；Crossref 只用来核对论文编号真不真。\n"
            "- **免费全文检测** → Unpaywall：拿编号问“这篇有没有合法的免费版”。\n"
            "- **中文免费期刊** → DOAJ（只收完全免费的刊，含《野生动物学报》），点开直接下 PDF。\n"
            "- **知网、万方、维普、百度学术、Web of Science、Scopus**：这些系统没有接口，"
            "只能把搜索页替你拼好，要学校账号或校园网——按钮在下面这行。")
        import urllib.parse as _up
        kw = _up.quote((q or "").strip())
        b1, b2, b3, b4 = st.columns(4)
        b1.link_button("百度学术", f"https://xueshu.baidu.com/s?wd={kw}", use_container_width=True)
        b2.link_button("中国知网", f"https://kns.cnki.net/kns8s/defaultresult/index?kw={kw}",
                       use_container_width=True)
        b3.link_button("万方", f"https://s.wanfangdata.com.cn/paper?q={kw}", use_container_width=True)
        b4.link_button("维普", f"https://qikan.cqvip.com/Qikan/Search/Index?key={kw}",
                       use_container_width=True)
        b5, b6, _, _ = st.columns(4)
        b5.link_button("Web of Science", "https://www.webofscience.com/wos/woscc/basic-search",
                       use_container_width=True)
        b6.link_button("Scopus", "https://www.scopus.com/search/form.uri?display=basic",
                       use_container_width=True)
        st.caption("改上面的关键词，这些按钮会跟着变；WoS 和 Scopus 只能进首页后自己再粘关键词。")

    if q != st.session_state.get("link_q"):
        st.session_state["link_q"] = q
        st.session_state["link_pg"] = 1
    if go:
        st.session_state["link_pg"] = 1
    if nxt:
        st.session_state["link_pg"] = st.session_state.get("link_pg", 1) + 1
    pg = max(1, int(st.session_state.get("link_pg", 1)))

    if (go or nxt) and mode.startswith("给我链接"):
        with st.spinner(f"正在问三个英文库（第 {pg} 批）……"):
            oa = search.search_works(q, limit=lim, from_year=int(fy) or None,
                                     only_journal=oj, sort_by_cited=sc,
                                     per_page=max(lim, 10), page=pg)
            for it in oa:
                it.setdefault("source", "OpenAlex")
            try:
                ep = search.search_europepmc(q, limit=lim)
            except Exception:  # noqa: BLE001
                ep = []
            try:
                s2 = search.search_semantic(q, limit=lim, offset=(pg - 1) * lim)
            except Exception:  # noqa: BLE001
                s2 = []

        merged: list[dict] = []
        seen: set[str] = set()
        for it in oa + ep + s2:
            key = ((it.get("doi") or "").lower().strip()
                   or (it.get("title") or "").lower().strip()[:80])
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(it)
        merged = merged[:max(lim, 10)]

        # 对没有免费版本的那几条，去 Unpaywall 问一句「到底有没有合法免费版」
        checked = 0
        for it in merged:
            if it.get("is_oa") or checked >= 8:
                continue
            doi = (it.get("doi") or "").strip()
            if not doi:
                continue
            checked += 1
            try:
                u = search.unpaywall(doi)
            except Exception:  # noqa: BLE001
                u = {}
            if u.get("is_oa"):
                it["is_oa"] = True
                it["pdf_url"] = u.get("pdf") or ""
                it["oa_host"] = u.get("host") or ""
                it["source"] = (it.get("source") or "") + " + Unpaywall"

        # 查一遍库里有没有：有了就标出来，别让你重复下载
        for it in merged:
            doi = (it.get("doi") or "").strip()
            title = (it.get("title") or "").strip()
            hit = None
            try:
                hit = (store.find_literature(doi=doi, title=title)
                       or (store.find_literature_fuzzy(title) if title else None))
            except Exception:  # noqa: BLE001
                hit = None
            it["in_lib"] = bool(hit)
            it["doc_id"] = (hit or {}).get("doc_id", "")

        zh_map = {}
        if merged and zh_t:
            with st.spinner("正在把题目翻成中文……"):
                try:
                    zh_map = search.translate_titles([it["title"] for it in merged])
                except Exception:  # noqa: BLE001
                    zh_map = {}

        counts = {}
        for it in merged:
            counts[it.get("source", "?")] = counts.get(it.get("source", "?") or "?", 0) + 1
        src_line = "、".join(f"{k} {v} 条" for k, v in counts.items())
        # 库里已有的直接不显示：省得你一条条看过去，结果里只留“还没有的”
        n_in_lib = sum(1 for it in merged if it.get("in_lib"))
        shown = [it for it in merged if not it.get("in_lib")]
        if not merged:
            st.info("这个主题一条都没搜到。换个词，或把起始年份调早。")
        else:
            st.markdown(f"**英文期刊 {len(shown)} 篇（第 {pg} 批）**（{src_line}）")
            if n_in_lib:
                st.caption(f"另有 **{n_in_lib} 篇你库里已经有了，已自动隐藏不显示**（要看就去「四、文献列表」）。")
            st.caption("同一个关键词，第 1 批每回都一样——这是库按相关性排好的固定顺序，不是出错。"
                       "想要新的：点上面的「换一批」往后翻，或者换关键词。翻到底了会只剩几条甚至空。")
            st.caption("🟢 免费全文，点开就能下　🟡 有正文但出版社要钱，需学校账号或校园网　"
                       "🔴 只有题录，没正文")
            if not shown:
                st.info("这批里每一条你库里都已经有了，所以一条都没显示。点「换一批」往后翻。")
            for i, it in enumerate(shown):
                st.checkbox("勾选这条，用于下面批量抓全文", key=f"pick_{q}_{pg}_{i}",
                            label_visibility="collapsed")
                doi = (it.get("doi") or "").strip()
                en = (it.get("title") or "").strip()
                zh = (zh_map.get(i) or "").strip()
                head = zh or en[:95]
                mark = "📚 " if it.get("in_lib") else ""
                if doi:
                    st.markdown(f"{i+1}. {mark}[{head}](https://doi.org/{doi})")
                elif it.get("url"):
                    st.markdown(f"{i+1}. {mark}[{head}]({it['url']})")
                else:
                    st.markdown(f"{i+1}. {mark}{head}")
                if zh:
                    st.caption(f"　英文原标题：{en[:120]}")
                bits = [f"{it.get('year') or '年份未知'} 年"]
                if it.get("journal"):
                    bits.append(str(it["journal"]))
                if it.get("publisher") and it["publisher"] not in ("Europe PMC", "Semantic Scholar"):
                    bits.append(str(it["publisher"]))
                bits.append(f"来源 {it.get('source') or 'OpenAlex'}")
                if it.get("cited_by"):
                    bits.append(f"被引 {it['cited_by']} 次")
                bits.append(f"编号 {doi or '无'}")
                st.caption("　" + "　·　".join(bits))
                if it.get("is_oa") and it.get("pdf_url"):
                    st.caption("　🟢 免费全文：点这里的直链就能下 "
                               f"[下载 PDF]({it['pdf_url']})")
                elif it.get("is_oa"):
                    st.caption("　🟢 开放获取：点题目进页面，里面有 PDF 下载按钮")
                elif doi:
                    st.caption("　🟡 有正文，但出版社要钱：点题目进出版社，用学校账号或校园网下")
                else:
                    st.caption("　🔴 只有题录（题目、年份、期刊），没有正文")

            # 批量只处理你亲手勾中的那几条，一条不勾就什么都不做
            picks = [it for i, it in enumerate(shown)
                     if st.session_state.get(f"pick_{q}_{pg}_{i}")]
            st.divider()
            st.markdown(f"**批量抓全文**：当前勾选 **{len(picks)}** 条"
                        "（只动你勾的，没勾的一条都不碰）")
            if not picks:
                st.caption("勾中上面某几条前面的小方框，这里就会出现按钮。抓的是「开放获取」的免费版本，"
                           "要权限的抓不到，会列出来让你用校园网补。")
            elif st.button(f"把勾选的 {len(picks)} 条抓全文并入库"):
                ok_list, miss = [], []
                prog = st.progress(0.0, text="正在逐条抓……")
                for k, it in enumerate(picks):
                    prog.progress(k / max(len(picks), 1),
                                  text=f"第 {k + 1}/{len(picks)} 条：{(it.get('title') or '')[:40]}")
                    one_doi = (it.get("doi") or "").strip()
                    data, used, err = docget.grab_for(one_doi, it.get("pdf_url") or "")
                    if not data:
                        miss.append((it.get("title") or one_doi or "（无题）", err))
                        continue
                    fname = (one_doi or "noid").replace("/", "_") + \
                        (".pdf" if data[:4] == b"%PDF" else ".txt")
                    dst = config.DOC_DIR / fname
                    dst.write_bytes(data)
                    title_use = it.get("title") or fname
                    if data[:4] == b"%PDF":
                        try:
                            ident = verify.pdf_identity(
                                verify.read_document_text(dst), pathlib.Path(fname).stem)
                            title_use = ident.get("title") or title_use
                            one_doi = ident.get("doi") or one_doi
                        except Exception:  # noqa: BLE001
                            pass
                    has = None
                    if one_doi:
                        try:
                            has = store.find_literature(doi=one_doi, title=title_use)
                        except Exception:  # noqa: BLE001
                            has = None
                    payload = {
                        "title": title_use, "doi": one_doi, "year": it.get("year") or 0,
                        "source": "auto_download", "verify_status": "verified",
                        "verify_reason": f"批量抓取，来源 {(used or '')[:60]}",
                        "path": str(dst), "file_hash": verify.file_sha256(dst),
                    }
                    if has:
                        payload["doc_id"] = has["doc_id"]
                    store.upsert_literature(payload)
                    ok_list.append(title_use)
                prog.progress(1.0, text="抓完了")
                try:
                    flush_store()
                except Exception:  # noqa: BLE001
                    pass
                st.success(f"抓到并入库 {len(ok_list)} 条，没抓到 {len(miss)} 条。")
                for t in ok_list:
                    st.markdown(f"✅ {t[:110]}")
                for t, e in miss:
                    st.markdown(f"❌ {t[:85]}　{e}")
                if miss:
                    st.caption("没抓到的不建条目、不占库位。要它们就走「打开论文」或「用学校账号下」，"
                               "下好拖进「二、上传我自己的 PDF」。")

        doaj = search.search_doaj(q, limit=max(lim, 5))
        st.markdown("**中文期刊 / 免费全文（来源：DOAJ 开放获取期刊目录 doaj.org）**")
        if doaj:
            st.caption("DOAJ 只收完全免费的期刊，中文的像《野生动物学报》《兽类学报》这类都在里面，"
                       "点进去直接能下 PDF，不用学校权限。")
            for it in doaj:
                name = (it.get("title") or "").strip()[:95] or "（无标题）"
                st.markdown(f"- [{name}]({it['url']})")
                st.caption(f"　{it.get('year') or '年份未知'} 年　{it.get('journal') or '期刊未知'}"
                           f"　编号 {it.get('doi') or '无'}")
        else:
            st.caption("这个主题在 DOAJ 里没有中文免费文章，中文的只能走上面那四个入口自己找。")
    elif go:
        with st.spinner("正在检索与校验……"):
            res = search.harvest(q, lim, dl, int(fy) or None, store=store,
                                 log=lambda *_: None,
                                 only_journal=oj, sort_by_cited=sc)
        st.session_state["last_harvest"] = {"query": q, "stats": res["stats"],
                                            "items": res["items"]}
        if hasattr(store, "flush_now"):
            store.flush_now()         # 本轮入库的文献先写回云端，再刷新页面
        st.rerun()

    last = st.session_state.get("last_harvest")
    if last:
        s, its = last["stats"], last["items"]
        new_items = [i for i in its if i.get("doc_id")]
        st.markdown(f"**本轮检索结果**　主题：{last['query']}")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("翻了几页", s.get("pages", 0))
        m2.metric("扫过多少条", s.get("scanned", 0))
        m3.metric("库里已有·跳过", s.get("duplicate", 0))
        m4.metric("本轮新进库", len(new_items))
        if not new_items:
            st.info("**这一轮一条新文献都没检索到。**\n\n"
                    "这里只显示新进来的，所以空着就代表 OpenAlex 里这个主题能翻到的都已经在库里了。"
                    "换一个检索词，或者把起始年份调早、把「尝试下载开放获取全文」取消勾选再搜，会捞到另一批。")
        else:
            st.success(f"本轮新进库 {len(new_items)} 篇，都已通过真伪校验。")
            for it in new_items:
                title = it.get("title_zh") or it["title"]
                st.markdown(f"✅ **{title}**（{it['year']}）")
                if it.get("title_zh"):
                    st.caption(f"　英文原标题：{it['title']}")
                bits = [it.get("reason") or "", it.get("note") or ""]
                tail = "　".join(x for x in bits if x)
                if tail:
                    st.caption(f"　{tail}")

    st.divider()
    st.divider()
    lit_view.render_fulltext(store, store.list_literature())

    st.subheader("二、上传我自己的 PDF（可一次拖一堆）")
    st.caption("学校图书馆有权限的论文，你自己点开下载成 PDF，全选拖进来，一次就能全入库；"
               "重复的文件自动跳过。入库后到下面「五、运行抽取流水线」跑一遍，证据才进图。")
    ups = st.file_uploader("支持 PDF / TXT / MD，可多选", type=["pdf", "txt", "md"],
                           accept_multiple_files=True)
    if ups:
        st.caption(f"已选 {len(ups)} 个文件。")
        if st.button("全部解析并入库", type="primary"):
            done, duped, failed, patched, fixed = [], [], [], [], []
            for up in ups:
                dst = config.DOC_DIR / up.name
                tmp = dst.with_name(f"{dst.stem}.__upload__{dst.suffix}")
                try:
                    # 容器刚重启时目录可能还没建好，先确保存在再写，否则会报“No such file”
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp.write_bytes(up.getbuffer())
                    result = verify.verify_uploaded_file(tmp)
                except Exception as e:  # noqa: BLE001
                    failed.append((up.name, f"读不了：{e}"))
                    tmp.unlink(missing_ok=True)
                    continue
                if result["status"] == "invalid":
                    tmp.unlink(missing_ok=True)
                    failed.append((up.name, result["reason"]))
                    continue
                # 上传时自己认标题和编号：PDF 正文里有真标题、有 DOI，就别用文件名当标题
                body_text = result.get("text") or ""
                ident = verify.pdf_identity(body_text, pathlib.Path(up.name).stem)
                guess = ident["title"] or verify.guess_title(body_text)
                real_title, real_doi = ident["title"], ident["doi"]
                real_year = ident.get("year") or 0
                real_status, real_reason = ident["status"], ident["reason"]
                title_use = real_title or pathlib.Path(up.name).stem

                same_file = store.find_literature(file_hash=result.get("file_hash") or "")
                dup = same_file
                if not dup and real_doi:
                    try:
                        dup = store.find_literature(doi=real_doi, title=title_use)
                    except Exception:  # noqa: BLE001
                        dup = None
                if not dup and title_use:
                    dup = store.find_literature_fuzzy(title_use)
                if dup:
                    has_body = bool((dup.get("path") or "").strip()) and \
                        pathlib.Path(dup.get("path") or "").exists()
                    if has_body:
                        tmp.unlink(missing_ok=True)
                        # 只有文件名当标题、这次却认出了编号：顺手把名字更正过来
                        if real_doi and not (dup.get("doi") or "").strip():
                            store.upsert_literature({
                                "doc_id": dup["doc_id"],
                                "title": real_title or dup["title"],
                                "doi": real_doi,
                                "year": real_year or dup.get("year") or 0,
                                "source": dup.get("source") or "user_upload",
                                "verify_status": "verified",
                                "verify_reason": real_reason,
                                "path": dup.get("path") or str(dst),
                                "file_hash": dup.get("file_hash"),
                                "title_sim": 100.0,
                            })
                            fixed.append((dup["doc_id"], real_title))
                        else:
                            duped.append((up.name, dup.get("title_zh") or dup["title"]))
                        continue
                    # 库里只有题录、没有正文：这次上传正好把正文补上，不新建一条
                    tmp.replace(dst)
                    store.upsert_literature({
                        "doc_id": dup["doc_id"],
                        "title": dup.get("title") or title_use,
                        "doi": dup.get("doi") or real_doi, "year": dup.get("year") or 0,
                        "source": dup.get("source") or "user_upload",
                        "verify_status": dup.get("verify_status") or real_status or result["status"],
                        "verify_reason": (real_reason or result.get("reason")
                                          or dup.get("verify_reason")),
                        "path": str(dst), "file_hash": result.get("file_hash"),
                        "title_sim": dup.get("title_sim") or 0,
                    })
                    try:
                        with store._conn() as _c:
                            _c.execute("UPDATE literature SET file_hash=? WHERE doc_id=?",
                                       (result.get("file_hash"), dup["doc_id"]))
                    except Exception:  # noqa: BLE001
                        pass
                    patched.append((up.name, dup.get("title_zh") or dup["title"],
                                    result.get("char_count")))
                    continue
                tmp.replace(dst)
                doc_id = store.upsert_literature({
                    "title": title_use,
                    "doi": real_doi, "year": real_year, "source": "user_upload",
                    "verify_status": real_status or result["status"],
                    "verify_reason": real_reason or result["reason"],
                    "path": str(dst), "file_hash": result.get("file_hash"),
                })
                done.append((up.name, doc_id, result.get("char_count"), title_use))
            if done or patched or fixed:
                try:
                    flush_store()
                except Exception:  # noqa: BLE001
                    pass
            st.success(f"新入库 {len(done)} 篇，给已有题录补上正文 {len(patched)} 篇，"
                       f"已有的跳过 {len(duped)} 篇，失败 {len(failed)} 篇。")
            for name, doc_id, n, t in done:
                st.markdown(f"✅ **{t}**　正文 {n} 字符　编号 {doc_id}")
                st.caption(f"　文件：{name}")
            for _doc_id, _t in fixed:
                st.markdown(f"✏️ 已按 PDF 里的论文编号更正标题：**{_t}**")
            for name, title, n in patched:
                st.markdown(f"🩹 **{name}**　《{title}》原来只有题录，现在补上正文 {n} 字符")
            for name, title in duped:
                st.markdown(f"⏭ **{name}**　库里已有：{title}")
            for name, why in failed:
                st.markdown(f"❌ **{name}**　{why}")
            st.caption("已入库的这才有正文，还没有证据。去下面「五、运行抽取流水线」点一下就抽。")

    st.divider()
    st.subheader("三、只给论文编号或题目也能登记")
    with st.form("manual_lit"):
        title = st.text_input("标题")
        c1, c2 = st.columns(2)
        doi = c1.text_input("论文编号（可空）")
        year = c2.number_input("年份（可空填 0）", min_value=0, max_value=2100, value=0, step=1)
        submitted = st.form_submit_button("校验并登记")
    if submitted and title.strip():
        existed = (store.find_literature(doi=doi, title=title)
                   or store.find_literature_fuzzy(title))
        if existed:
            st.info(f"这篇已经在库里了：{existed.get('title_zh') or existed['title']}"
                    f"（编号 {existed['doc_id']}，判定 {existed['verify_status']}），不用重复登记。")
        else:
            result = verify.verify_literature({"title": title, "doi": doi, "year": int(year)})
            st.markdown(f"**判定：{result['status']}** — {result.get('reason')}")
            if result["status"] in ("verified", "suspicious", "network_failed"):
                store.upsert_literature({
                    "title": title, "doi": doi, "year": int(year), "source": "auto_search",
                    "verify_status": result["status"], "verify_reason": result.get("reason"),
                    "title_sim": result.get("title_sim"),
                })

    st.divider()
    st.subheader("四、文献列表")
    lits = store.list_literature()
    missing = [l for l in lits if not (l.get("title_zh") or "")]
    if missing:
        c1, c2 = st.columns([1, 3])
        if c1.button(f"补中文名（{len(missing)} 篇）"):
            titles = [l["title"] for l in missing]
            got, failed, errs = 0, [], []
            batch = 8
            prog = st.progress(0.0, text="正在翻译标题……")
            for start in range(0, len(titles), batch):
                chunk = titles[start:start + batch]
                zh, err = search.translate_titles_dbg(chunk)
                if err:
                    errs.append(f"第 {start // batch + 1} 批：{err}")
                for j, t in enumerate(chunk):
                    i = start + j
                    if j in zh:
                        try:
                            if hasattr(store, "set_title_zh"):
                                store.set_title_zh(missing[i]["doc_id"], zh[j])
                            else:
                                store.upsert_literature(dict(missing[i], title_zh=zh[j]))
                            got += 1
                        except Exception as e:      # noqa: BLE001
                            errs.append(f"写库失败：{type(e).__name__}: {e}")
                    else:
                        failed.append(t)
                prog.progress(min(1.0, (start + len(chunk)) / max(1, len(titles))),
                              text=f"已翻 {start + len(chunk)}/{len(titles)} 条")
                if hasattr(store, "flush_now"):
                    store.flush_now()    # 每批落一次盘：云端调模型慢，中途断线也不丢已翻的
            prog.empty()
            if got:
                st.success(f"补上 {got} 篇中文名" + (f"，{len(failed)} 篇没翻出来" if failed else ""))
                if errs:
                    with st.expander("有报错，点开看"):
                        for e in errs[:6]:
                            st.text(e)
                st.rerun()
            else:
                st.error("一条都没翻出来。下面写了原因，对照侧栏「哪些操作花钱？」看调用次数有没有增加。")
                for e in errs[:6]:
                    st.code(e)
                if not errs:
                    st.caption("没有报错但也没结果，再点一次试试。")
        c2.caption("这些是早先入库的文献，还没有中文标题。点一下补上，每 8 篇调 1 次模型。")
    # 一篇一张卡片：能打开论文、能看原文、能删（以前这里只有一行行文字，点不开也删不掉）
    lit_view.render(store)

    st.divider()
    st.subheader("五、运行抽取流水线")
    all_docs = [x for x in store.list_literature()
                if x["verify_status"] in ("verified", "user_uploaded") and x.get("path")]
    st.caption(f"有正文、可抽取的文献 {len(all_docs)} 篇（没有正文的只登记题录，不参与抽取）")
    doc_label, doc_done = {}, {}
    for x in all_docs:
        n_claim = len(store.list_claims(doc_id=x["doc_id"]))
        doc_done[x["doc_id"]] = n_claim
        mark = f"已抽 {n_claim} 条" if n_claim else "还没抽"
        doc_label[x["doc_id"]] = f"{x.get('title_zh') or x['title']}｜{mark}"
    keys = [x["doc_id"] for x in all_docs]

    if "pick_docs" not in st.session_state:
        st.session_state["pick_docs"] = keys
    st.session_state["pick_docs"] = [k for k in st.session_state["pick_docs"] if k in keys]

    c1, c2, c3 = st.columns(3)
    if c1.button("全选", use_container_width=True):
        st.session_state["pick_docs"] = keys
        st.rerun()
    if c2.button("只选还没抽过的", use_container_width=True):
        st.session_state["pick_docs"] = [k for k in keys if not doc_done[k]]
        st.rerun()
    if c3.button("全不选", use_container_width=True):
        st.session_state["pick_docs"] = []
        st.rerun()

    picked = st.multiselect("这次抽哪几篇（从这里勾，只抽勾中的，其余不碰）",
                            keys, format_func=lambda k: doc_label.get(k, k),
                            key="pick_docs")
    st.caption(f"已勾 {len(picked)} 篇。勾中的、还没抽过的才会真的调模型；"
               "已抽过的默认跳过（要重抽就勾下面那个强制）。")
    force = st.checkbox("连抽过的也重新抽一遍（会再花模型的钱；已经打的分数不变）",
                        value=False)
    if not MODEL_OK:
        st.warning("抽取要用你自己的 API Key（左侧展开框里填）。没填就点不动，免得花站长的钱。")
    if st.button("开始流水线（一条龙跑到底，不用再点别的）", type="primary",
                 disabled=(not picked) or (not MODEL_OK)):
        # 重活丢到后台线程，页面保持可点，这样才能随时按“立即停止”
        st.session_state["pipe_job"] = {
            "lines": [],
            "t0": time.time(),
            "done": 0,
            "n_stage": len(pipeline.STAGE_ZH),
            "docs": list(picked),
            "force": force,
            "store": store,
            "client": client,
            "stop": threading.Event(),
            "finished": False,
            "cancelled": False,
            "error": None,
            "run_id": None,
            "n_edges": 0,
            "started": False,
            "out": [],
        }
        st.rerun()

    job = st.session_state.get("pipe_job")
    if job:
        _pipe_live()

    st.divider()
    st.subheader("六、看看这篇抽到了什么（不对的直接删）")
    lit_all = store.list_literature()
    with_claims = [(x, len(store.list_claims(doc_id=x["doc_id"]))) for x in lit_all]
    with_claims = [(x, n) for x, n in with_claims if n]
    if not with_claims:
        st.caption("库里还没有抽出来的证据。先在上面跑一次流水线。")
    else:
        dlabel = {x["doc_id"]: f"{x.get('title_zh') or x['title']}｜证据 {n} 条"
                  for x, n in with_claims}
        pick_doc = st.selectbox("选一篇，看它到底抽出了什么", [x["doc_id"] for x, _ in with_claims],
                                format_func=lambda k: dlabel.get(k, k))
        cl = store.list_claims(doc_id=pick_doc)
        ST_ZH = {"pending": "待确认", "conflict": "说法打架",
                 "expert_approved": "已确认", "expert_rejected": "已作废"}

        mode = st.radio("英文文献和依据原文怎么显示",
                        ["英文原文（不翻译，不花钱）", "中英对照", "只看中文翻译"],
                        horizontal=True)
        zh_cache = st.session_state.setdefault("quote_zh", {})
        if mode != "英文原文（不翻译，不花钱）":
            missing = [c for c in cl if (c["claim_id"], c.get("quote") or "") not in zh_cache]
            if missing:
                if not MODEL_OK:
                    st.caption("想翻成中文：先在左侧填自己的 API Key（翻译要花你自己的钱）。")
                elif st.button(f"把这篇的原文句子翻成中文（{len(missing)} 句，一次模型调用）"):
                    with st.spinner("正在翻译……"):
                        got, err = search.translate_lines_dbg(
                            [c.get("quote") or "" for c in missing])
                    if err:
                        st.warning(f"没翻成：{err}")
                    else:
                        for j, c in enumerate(missing):
                            zh_cache[(c["claim_id"], c.get("quote") or "")] = got.get(j, "")
                        st.session_state["quote_zh"] = zh_cache
                        st.rerun()
                st.caption("翻过的会记住，换页面回来不用再翻，也不会重复花钱。")

        def _rel(c: dict) -> str:
            """关系在界面上一律给中文：DISTRIBUTED_IN 就写“分布于”。"""
            return ontology.REL_LABEL.get(c["rel"], c["rel"])

        _SEC_ZH_APP = {"abstract": "摘要", "introduction": "引言", "intro": "引言",
                       "methods": "方法", "method": "方法", "results": "结果",
                       "discussion": "讨论", "conclusion": "结论", "body": "正文"}

        def _sec(c: dict) -> str:
            s = (c.get("section") or "body").strip()
            return _SEC_ZH_APP.get(s.lower(), s)

        def _lv(c: dict) -> str:
            lv = c.get("evidence_level") or "-"
            return {"L1": "很稳", "L2": "含糊",
                    "reject": "废"}.get(lv, lv)

        def _q(c: dict, n: int = 80) -> str:
            en = (c.get("quote") or "").replace("\n", " ")
            zh = zh_cache.get((c["claim_id"], c.get("quote") or ""), "")
            if mode == "只看中文翻译":
                return (zh or "（这句还没翻）")[:n]
            if mode == "中英对照":
                return (f"{en[:n]}　／　{zh[:n]}" if zh else en[:n])
            return en[:n]

        def _cl_label(c: dict) -> str:
            q = (c.get("quote") or "").replace("\n", " ")
            q = q if len(q) <= 36 else q[:36] + "…"
            return (f"{ST_ZH.get(c['review_status'], c['review_status'])}"
                    f"｜{_lv(c)} {float(c.get('confidence') or 0):.2f}"
                    f"｜{c['s_name']} —{_rel(c)}→ {c['o_name']}｜“{_q(c, 36)}”")

        def _why(c: dict) -> str:
            """这条为什么待确认 / 为什么作废，直接说人话。"""
            stt = c.get("review_status")
            why = (c.get("reject_reason") or "").strip()
            lv = c.get("evidence_level")
            if stt == "expert_approved":
                return why or "已确认：原话一字不差，已经画成图谱里的关系"
            if stt == "expert_rejected":
                if why:
                    return why
                return "作废：原文里找不着这句话，或者它根本没把关系说清楚"
            if stt == "conflict":
                return why or "说法打架：同一件事，两篇文章说的是两个结果，等你裁决"
            if why:
                return why
            if lv == "L2":
                return "待确认：原话能找到，但说得含糊，机器不敢替你定"
            return "待确认：机器抽出来的，还没人看过"

        cnt = {}
        for c in cl:
            cnt[ST_ZH.get(c["review_status"], c["review_status"])] = \
                cnt.get(ST_ZH.get(c["review_status"], c["review_status"]), 0) + 1
        st.caption("这篇一共 " + str(len(cl)) + " 条证据：" +
                   "、".join(f"{k} {v} 条" for k, v in cnt.items()))
        st.caption("「靠不靠得住」就三档：**很稳**＝原话一字不差、关系明说；"
                   "**含糊**＝原话在，但说得绕，要人判断；"
                   "**废**＝原话搜不到或主宾乱，直接删。")
        level_help()
        st.dataframe(
            [{"序号": i, "状态": ST_ZH.get(c["review_status"], c["review_status"]),
              "靠不靠得住": _lv(c),
              "机器把握": round(float(c.get("confidence") or 0), 2),
              "主语": c["s_name"], "关系": _rel(c), "宾语": c["o_name"],
              "页": c.get("page") or "-", "章节": _sec(c),
              "为什么是这个状态": _why(c),
              "依据句（截短版，完整原文见下方“原文对照”）": _q(c, 90)}
             for i, c in enumerate(cl, 1)],
            use_container_width=True, hide_index=True, height=min(420, 60 + 35 * len(cl)),
        )

        # ---------------- 把每条证据放回它所在的那段原文 ----------------
        chunks = {}
        try:
            chunks = {x["chunk_id"]: x for x in (store.list_chunks(pick_doc) or [])}
        except Exception:
            chunks = {}
        n_chunks = len(chunks)

        def _nws(x: str) -> str:
            """PDF 抽出来的文字换行乱七八糟，先压成一行再比对。"""
            return " ".join((x or "").split())

        def _find_span(body: str, q: str) -> tuple[int, int]:
            """在原文里定位依据句。先逐字找，找不到再用开头 60 字模糊找一次
            （模型抄原句时常改一两个标点/单复数）。返回（起点, 长度），长度 0 = 没找到。"""
            if not body or not q:
                return -1, 0
            i = body.find(q)
            if i >= 0:
                return i, len(q)
            i = body.lower().find(q.lower())
            if i >= 0:
                return i, len(q)
            probe = q[:60]
            if len(probe) >= 20:
                k = body.lower().find(probe.lower())
                if k >= 0:
                    return k, min(len(q), len(body) - k)
            return -1, 0

        def _render(c: dict, whole: bool) -> tuple[str, tuple[str, str, str, bool]]:
            """把这条证据放回原文，返回（HTML, （前文, 依据句, 后文, 是否找到））。
            模型给的依据句常常只有几个字（比如一个地名 Changjiang），
            所以它所在的整句用淡蓝底框出来，那几个字再用黄底加粗压上去。"""
            def e(x: str) -> str:
                return (x or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

            body = _nws((chunks.get(c.get("chunk_id") or "") or {}).get("text"))
            q = _nws(c.get("quote"))
            i, ln = _find_span(body, q)
            if i < 0:
                head = body[:2500] if whole else body[:800]
                tail = "…" if len(body) > len(head) else ""
                return (("<div style='line-height:1.9;font-size:15px'>"
                         + e(head + tail) + "</div>"), (head + tail, "", "", "", "", False))
            seps = (". ", "? ", "! ", ".” ", "。", "；")
            s0 = 0
            for sep in seps:
                k = body.rfind(sep, max(0, i - 900), i)
                if k >= 0:
                    s0 = max(s0, k + len(sep))
            s1 = len(body)
            for sep in seps:
                j = body.find(sep, i + ln, min(len(body), i + ln + 900))
                if j >= 0:
                    s1 = min(s1, j + len(sep))
            if whole:
                pre, post = body[:s0], body[s1:]
                pre = ("…" if s0 > 0 else "") + pre
                post = post + ("…" if s1 < len(body) else "")
            else:
                pre = body[max(0, s0 - 320):s0]
                post = body[s1:s1 + 320]
                pre = ("…" if s0 > 320 else "") + pre
                post = post + ("…" if s1 + 320 < len(body) else "")
            sent = body[s0:s1]
            a, b = max(0, i - s0), min(len(sent), i - s0 + ln)
            inner = (e(sent[:a])
                     + "<mark style='background:#ffe066;color:#111;font-weight:700;"
                       "padding:1px 3px;border-radius:3px;box-shadow:0 0 0 2px #ffd43b'>"
                     + e(sent[a:b]) + "</mark>" + e(sent[b:]))
            html = ("<div style='line-height:2.0;font-size:15px'>" + e(pre)
                    + "<span style='background:#e7f5ff;border-radius:4px'>" + inner + "</span>"
                    + e(post) + "</div>")
            # 五段交给翻译：前文 / 整句里依据句之前 / 依据句 / 整句里依据句之后 / 后文
            return html, (pre, sent[:a], sent[a:b], sent[b:], post, True)

        def _zh_html(z0: str, z1: str, z2: str, z3: str, z4: str) -> str:
            """中文版原文，切块与英文完全一致：整句淡蓝底，依据句黄底，不会漏掉句子。"""
            def e(x: str) -> str:
                return (x or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

            return ("<div style='line-height:2.0;font-size:15px'>" + e(z0)
                    + "<span style='background:#e7f5ff;border-radius:4px'>"
                    + e(z1)
                    + "<mark style='background:#ffe066;color:#111;font-weight:700;"
                      "padding:1px 3px;border-radius:3px'>" + e(z2) + "</mark>"
                    + e(z3)
                    + "</span>" + e(z4) + "</div>")

        def _mk(x: str) -> str:
            """原文偶尔带 * _ [ 这些符号，交给 markdown 前先转义，别被吃掉。"""
            for sym in ("\\", "*", "_", "`", "["):
                x = x.replace(sym, "\\" + sym)
            return x

        doc_title = next((x.get("title_zh") or x["title"] for x, _ in with_claims
                          if x["doc_id"] == pick_doc), pick_doc)
        lit_now = next((x for x, _ in with_claims if x["doc_id"] == pick_doc), {})
        st.divider()
        st.markdown("### 原文对照（黄底加粗那句＝模型选来当依据的原句）")
        st.caption("上面表格里的“依据”只是截短的一句话，判断对错一定要看这里：整块原文连着上下文，"
                   "依据句高亮成黄色。觉得对不上就照原话记下来，再到下面删。")
        how = st.radio("怎么看原文",
                       ["一条一条看（推荐：只看某一条的上下文）", "这篇的全部证据都铺开"],
                       horizontal=True, key="para_how")
        whole = st.checkbox("显示它所在那一整块的全文（不勾＝只显示这句前后几句）", value=True)
        if how.startswith("一条一条"):
            kk = st.selectbox("看第几条", list(range(1, len(cl) + 1)),
                              format_func=lambda i: _cl_label(cl[i - 1]), key="para_pick")
            show_ids = {cl[kk - 1]["claim_id"]}
        else:
            show_ids = {c["claim_id"] for c in cl}
        if mode != "英文原文（不翻译，不花钱）" and not zh_cache:
            st.caption("想把依据句一起看中文，先在上面点一下“翻成中文”那个按钮。")
        for i, c in enumerate(cl, 1):
            if c["claim_id"] not in show_ids:
                continue
            html, (pre, s_head, real, s_tail, post, found) = _render(c, whole)
            ch_now = chunks.get(c.get("chunk_id") or "") or {}
            head = (f"**第 {i} 条** · {ST_ZH.get(c['review_status'], c['review_status'])}"
                    f" · {_lv(c)} · {c['s_name']} —{_rel(c)}→ {c['o_name']}"
                    f" · 第 {c.get('page') or '-'} 页 · {_sec(c)}")
            if n_chunks:
                head += f" · 全文第 {ch_now.get('seq') or '?'} 块（共 {n_chunks} 块）"
            st.markdown(head)
            st.caption(f"出处：《{doc_title}》· {_sec(c)} · 第 {c.get('page') or '-'} 页"
                       f" · 为什么是{ST_ZH.get(c['review_status'], c['review_status'])}：{_why(c)}")
            if not found:
                st.warning("⚠ 模型给的那句引文在这篇原文里找不到（这就是它被判作废的原因）。"
                           "下面是它所在那一块的原文，你自己扫一眼有没有这个说法：")
                st.markdown(html, unsafe_allow_html=True)
                st.markdown("它声称的依据句：「" + (c.get("quote") or "") + "」")
            else:
                st.markdown(html, unsafe_allow_html=True)
                zh_sent = zh_cache.get((c["claim_id"], c.get("quote") or ""), "")
                if not zh_sent:
                    zh_sent = zh_text(c.get("quote"))
                if zh_sent:
                    st.info("依据句中文：" + zh_sent)

                # ---------------- 整段原文的中文（你要看得懂，不能只给英文） ----------------
                want_zh = st.checkbox("这段原文也给我看中文（翻一次就记住，再看不再花钱）",
                                      key="pz_" + c["claim_id"])
                if want_zh:
                    pz = st.session_state.setdefault("passage_zh", {})
                    pkey = (c["claim_id"], bool(whole))
                    if pkey in pz:
                        z0, z1, z2, z3, z4 = pz[pkey]
                        st.markdown("**中文**")
                        st.markdown(_zh_html(z0, z1, z2, z3, z4), unsafe_allow_html=True)
                    else:
                        parts = [pre, s_head, real, s_tail, post]
                        n_chars = sum(len(x) for x in parts)
                        if not MODEL_OK:
                            st.caption("想翻成中文：先在左侧填自己的 API Key（翻译要花你自己的钱）。")
                        elif st.button(f"把这段翻成中文（约 {n_chars} 字符，一次模型调用）",
                                       key="pzb_" + c["claim_id"]):
                            with st.spinner("正在翻译，等十几秒……"):
                                got, err = search.translate_passage_dbg(parts)
                            if err:
                                st.error("没翻成：" + err)
                                st.caption("如果提示被截断，把“显示整块全文”的勾去掉，只翻这一句前后几句再试。")
                            else:
                                pz[pkey] = tuple(got.get(k, "") for k in range(5))
                                st.session_state["passage_zh"] = pz
                                st.rerun()
            if how.startswith("一条一条"):
                doi = (lit_now.get("doi") or "").strip()
                if doi:
                    st.link_button("打开这篇原文（DOI 链接）", "https://doi.org/" + doi)
                g1, g2 = st.columns(2)
                if g1.button("这条该抽到 → 存进标准答案", key="gok_" + c["claim_id"],
                             use_container_width=True):
                    store.add_gold({"doc_id": pick_doc, "s_name": c["s_name"], "rel": c["rel"],
                                    "o_name": c["o_name"], "gold": 1,
                                    "note": "人工确认：原文 " + (c.get("quote") or "")[:90]})
                    flush_store()
                    st.success("已存进标准答案。以后跑评测，这条抽到了才算对。")
                if g2.button("这篇不该抽这条 → 存成错例", key="gno_" + c["claim_id"],
                             use_container_width=True):
                    store.add_gold({"doc_id": pick_doc, "s_name": c["s_name"], "rel": c["rel"],
                                    "o_name": c["o_name"], "gold": 0,
                                    "note": "人工确认：这篇没这么说，抽到就算多抽"})
                    flush_store()
                    st.success("已存成错例。以后跑评测，它再从这篇抽出这条就算多抽。")
            st.divider()

        def _del_and_refresh(ids: list[str], what: str) -> None:
            n = store.delete_claims(ids) if hasattr(store, "delete_claims") else 0
            pipeline.rebuild_edges(store)
            flush_store()
            st.success(f"删掉了{what} {n} 条，关系边已按剩下的证据重建。")
            st.rerun()

        n_rej = [c["claim_id"] for c in cl if c["review_status"] == "expert_rejected"]
        n_pend = [c["claim_id"] for c in cl if c["review_status"] in ("pending", "conflict")]
        n_conf = [c["claim_id"] for c in cl if c["review_status"] == "conflict"]
        st.markdown("**一键清理**（点下去立刻删，不可恢复）")
        q1, q2, q3 = st.columns(3)
        if q1.button(f"删掉这篇已作废的 {len(n_rej)} 条", disabled=not n_rej,
                     use_container_width=True):
            _del_and_refresh(n_rej, "所有已作废的")
        if q2.button(f"删掉这篇说法打架的 {len(n_conf)} 条", disabled=not n_conf,
                     use_container_width=True):
            _del_and_refresh(n_conf, "所有说法打架的")
        if q3.button(f"删掉这篇待确认的 {len(n_pend)} 条", disabled=not n_pend,
                     use_container_width=True):
            _del_and_refresh(n_pend, "所有待确认的")

        sel = st.multiselect("只想删其中几条？在这里勾（可多选）",
                             [c["claim_id"] for c in cl], format_func=lambda k: _cl_label(
                                 next(c for c in cl if c["claim_id"] == k)))
        cA, cB = st.columns([1, 1])
        if cA.button(f"删掉勾中的 {len(sel)} 条", disabled=not sel):
            _del_and_refresh(sel, "勾中的")
        with cB.expander(f"危险：删掉这篇抽到的全部 {len(cl)} 条"):
            sure = st.checkbox("我确认全删，删了不可恢复")
            if st.button("确认全删", disabled=not sure):
                _del_and_refresh([c["claim_id"] for c in cl], "这篇全部")

    if st.session_state.get("run_id"):
        st.subheader("运行日志")
        for log in store.list_logs(st.session_state["run_id"]):
            st.markdown(f"- `{log['stage']}` {log['status']}　{log.get('detail') or ''}　"
                        f"数量 {log.get('cnt')}")

    if st.button("按当前证据重建关系边"):
        n = pipeline.rebuild_edges(store)
        st.success(f"已按当前被确认的强证据重建 {n} 条关系边")


# ================================================================== 第二页
elif page == "知识图谱":
    st.header("知识图谱（全量）")
    st.caption("这张图就是智能体的知识储备量：每跑一篇文献、每确认一条证据，这里就多一个点、多一条线。"
               "实线＝很稳的证据，虚线＝含糊的，灰虚线＝抽出来还没确认的。")

    lit_stats = store.stats()
    payload = graph_view.build_payload(store)
    s = payload["stats"]
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("入库文献", lit_stats["literature"])
    c2.metric("抽出证据", lit_stats["claim"])
    c3.metric("实体", lit_stats["entity"])
    c4.metric("已确认关系", lit_stats["edge"])
    c5.metric("待确认关系", s.get("pending", 0))
    st.caption(f"图上画了 {s['nodes']} 个节点、{s['edges']} 条线（待确认证据的端点也算进来，"
               f"所以比侧栏的库内实体数多一点）。数字只会往上长：文献进来 → 抽证据 → 证据被确认 → 边进图。"
               "想看它变大的过程，去「文献管理」多喂两篇，再回来刷新。")

    with st.expander("这些知识是谁贡献的？每篇文献往图里加了什么"):
        accepted_ids = {cid for e in store.list_edges() for cid in (e.get("claim_ids") or [])}
        rows: dict[str, dict] = {}
        for c in store.list_claims():
            d = c.get("doc_id") or "（未知来源）"
            r = rows.setdefault(d, {"claims": 0, "L1": 0, "edges": set(), "ok": 0})
            r["claims"] += 1
            if c.get("evidence_level") == "L1":
                r["L1"] += 1
            if c["claim_id"] in accepted_ids:
                r["ok"] += 1
                r["edges"].add((c["s_name"], c["rel"], c["o_name"]))
        if not rows:
            st.caption("还没有任何文献跑过流水线。")
        for doc_id, r in sorted(rows.items(), key=lambda kv: -len(kv[1]["edges"])):
            lit = store.get_literature(doc_id) or {}
            title = (lit.get("title") or doc_id)[:52]
            bar = "█" * min(24, max(1, len(r["edges"])))
            st.markdown(f"- **{title}**　证据 {r['claims']} 条（很稳 {r['L1']}，已确认 {r['ok']}）"
                        f"　贡献关系 **{len(r['edges'])}** 条　{bar}")
        st.caption("贡献关系 = 这篇文献的确认证据在图上新增/加强了几条边。同一个结论被两篇文献支持时只算一条边，"
                   "所以两篇加起来可能比总数多。")

    if not payload["nodes"]:
        st.info("还没有入库的关系。先去「文献管理」跑流水线，或在本页最底下确认证据。")
    else:
        st.caption("拖空白处平移，滚轮缩放，点节点看它连着谁、依据哪句话；右上角 ↺ 一键复原；左上搜索框输入名字回车会自动跳过去。")
        st_html(graph_view.render_html(payload, height=960), height=980, scrolling=False)
        with st.expander("看不清图？看文字版邻接表"):
            for e in store.list_edges():
                st.markdown(f"- **{e['s_name']}** —{ontology.REL_LABEL.get(e['rel'], e['rel'])}→ "
                            f"**{e['o_name']}**　置信度 {round(float(e['confidence']), 2)}　"
                            f"证据 {len(e.get('claim_ids', []))} 条")

    st.divider()
    st.subheader("每条关系是从哪篇文章、哪句话来的")
    st.caption("图只能看形状，这一节回答评委一定会问的那句「你凭什么这么说」："
               "每一条关系下面，摆着支撑它的原始证据——原句、哪篇文献、第几段、第几个字，"
               "旁边有按钮直接打开那篇论文。原句对不上，这条关系就不该留。")
    evidence_view.render(store)

    st.divider()
    st.subheader("图谱里有哪些东西")
    by_type: dict[str, list[str]] = {}
    for ent in store.list_entities():
        by_type.setdefault(ent["type"], []).append(ent["name"])
    for etype, names in sorted(by_type.items()):
        label, color = graph_view._style(etype)
        shown = []
        for n in sorted(names):
            z = zh_text(n)
            shown.append(f"{n}（{z}）" if z and z != n else n)
        st.markdown(f"- **{label}**（{len(names)}）：{'、'.join(shown)}")


# ================================================================== 图谱问答
elif page == "问图谱":
    st.header("问图谱")
    st.caption("像豆包一样聊：问一句，它只在图谱的关系和原文里找答案；也可以把监测数据表拖进来，"
               "或者直接一句大白话说清地块情况，让它出一份带依据的处置报告。")

    with st.expander("花钱怎么算（问一句一两分钱，点开看细账）"):
        st.markdown("问一句 = 1 次模型调用（DeepSeek，通常一两分钱）；出报告按候选措施条数算。"
                    "侧栏「哪些操作花钱？」能看到自启动以来的累计次数。")

    hist = st.session_state.setdefault("qa_hist", [])
    if hist and st.button("清空对话"):
        st.session_state["qa_hist"] = []
        st.session_state.pop("qa_pending", None)
        st.rerun()

    def _run_report(survey_row, label):
        store.add_survey(survey_row)
        run_id = pipeline.new_run_id()
        rpt = report.assemble(store, survey_row, client, run_id,
                             proposed=list(st.session_state.get("qa_proposed") or []))
        report.save_report(rpt["markdown"], run_id)
        flush_store()
        hist.append({"kind": "report", "patch": label, "rpt": rpt})

    def _ingest_file(f):
        """读一张监测数据表：一块地直接出报告，多块地先列编号等用户挑。"""
        try:
            path = config.DATA_DIR / f.name
            path.write_bytes(f.getbuffer())
            surveys, errs = survey_mod.load_survey_csv(path)
            if errs:
                hist.append({"kind": "msg", "text": "**这张表有几处不合格，先改一下：**\n\n"
                                                   + "\n".join("- " + e for e in errs[:10])})
            elif not surveys:
                hist.append({"kind": "msg", "text": "表里没读到任何斑块。"})
            elif len(surveys) == 1:
                s = surveys[0]
                _run_report(s, s["patch_id"])
            else:
                st.session_state["qa_pending"] = surveys
                ids = "、".join(s["patch_id"] for s in surveys)
                hist.append({"kind": "msg", "text": f"这张表里有 {len(surveys)} 块地：{ids}。\n\n"
                                                   f"回一句编号（比如 {surveys[0]['patch_id']}），"
                                                   f"我就出那块地的报告。"})
        except Exception as ex:
            hist.append({"kind": "msg", "text": f"出报告时出错：{type(ex).__name__}: {ex}"})

    # 不会拖拽也行：点按钮选文件，选完直接出报告
    _up = st.file_uploader("⬆ 点这里上传监测数据表（CSV）：选完自动出报告，不用再按回车",
                           type=["csv"], key="qa_up", disabled=not MODEL_OK)
    if _up is not None:
        _sig = f"{_up.name}:{_up.size}"
        if st.session_state.get("qa_up_sig") != _sig:
            st.session_state["qa_up_sig"] = _sig
            with st.spinner("正在读表、出报告……"):
                _ingest_file(_up)
            st.rerun()

    if not hist:
        st.markdown("**不知道问什么？点一个试试：**")
        cols = st.columns(2)
        for i, ex in enumerate(ask.EXAMPLES):
            if cols[i % 2].button(ex, key=f"qa_ex_{i}"):
                with st.spinner("正在查图谱、组织回答……"):
                    hist.append({"kind": "ask", "q": ex, "r": ask.answer(store, ex, client)})
                st.rerun()

    def _draw_report(rpt, label, key):
        st.markdown(f"**{label}：处置建议**")
        if rpt["formal"]:
            for m in rpt["formal"]:
                st.success(f"正式措施：{m['measure']}　针对「{'、'.join(m['problem_labels'])}」")
        else:
            st.warning("这块地没有一条措施是全部过关的，下面只有参考意见。")
        if rpt["reference"]:
            with st.expander(f"只能当参考的（{len(rpt['reference'])} 条，没过全部校验）"):
                for m in rpt["reference"]:
                    st.warning(f"{m['measure']}　未通过：" + "；".join(m.get("fail_reasons", [])))
        if rpt.get("traps"):
            with st.expander(f"数据本身有问题（{len(rpt['traps'])} 条，先看这个）", expanded=True):
                for a in rpt["traps"]:
                    st.error(f"【{a['code']}｜{a['severity']}】{a['title']}\n\n"
                             f"数据依据：{a['evidence']}\n\n处理建议：{a['action']}")
        used = [m["measure"] for m in rpt["formal"] + rpt["reference"]]
        if used:
            sub = graph_view.build_payload(store, seeds=used)
            if sub.get("nodes"):
                with st.expander("这份报告走过的图谱路径（点节点看依据）"):
                    st_html(graph_view.render_html(sub, height=430), height=450, scrolling=False)
        with st.expander("完整报告正文"):
            st.markdown(rpt["markdown"])
        st.download_button("下载这份报告（Markdown）", data=rpt["markdown"],
                           file_name=f"decision_{label}.md", mime="text/markdown",
                           key=f"dl_{key}")

    for _i, turn in enumerate(hist):
        if turn.get("kind") == "msg":
            with st.chat_message("assistant"):
                st.markdown(turn.get("text") or "")
        elif turn.get("kind") == "report":
            with st.chat_message("assistant"):
                _draw_report(turn["rpt"], turn["patch"], _i)
        else:
            with st.chat_message("user"):
                st.markdown(turn["q"])
            with st.chat_message("assistant"):
                r = turn.get("r") or {}
                if r.get("mode") == "empty":
                    st.warning(r.get("answer") or "没检索到相关内容。")
                else:
                    st.markdown(r.get("answer") or "")
                    meta = []
                    if r.get("confidence"):
                        meta.append(f"把握度：{r['confidence']}")
                    if r.get("used"):
                        meta.append("引用：" + "、".join(r["used"]))
                    meta.append(f"检索到 {len(r.get('facts', []))} 条相关关系"
                                f"（图谱共 {r.get('total_edges', 0)} 条）")
                    if r.get("seeds"):
                        meta.append("命中实体：" + "、".join(r["seeds"][:5]))
                    st.caption("　·　".join(meta))
                    if r.get("gaps"):
                        st.warning("图谱里还缺：" + r["gaps"])
                    if r.get("facts"):
                        with st.expander(f"看依据（{len(r['facts'])} 条关系，点开看原文整段和出处）"):
                            for f in r["facts"]:
                                tag = "　`待确认未确认`" if f["status"] == "pending" else ""
                                st.markdown(f"**[{f['no']}] {f['s']} —{f['rel_label']}→ {f['o']}**"
                                            f"　机器把握 {f['conf']}　"
                                            f"{ {'L1': '很稳', 'L2': '含糊', 'reject': '废'}.get(f['level'], f['level']) }{tag}")
                                c = f.get("cite") or {}
                                st.markdown("**出处**：" + (c.get("title") or f.get("doc_title") or "未知文献"))
                                if c.get("title_zh"):
                                    st.caption("中文题名：" + c["title_zh"])
                                who = []
                                if c.get("authors"):
                                    who.append("作者：" + c["authors"])
                                if c.get("venue"):
                                    who.append("发表：" + c["venue"])
                                if c.get("year"):
                                    who.append("年份：" + str(c["year"]))
                                if who:
                                    st.caption("　·　".join(who))
                                if c.get("doi"):
                                    st.caption(f"DOI：[{c['doi']}](https://doi.org/{c['doi']})")
                                elif c.get("url"):
                                    st.caption(f"原文链接：{c['url']}")
                                psg = f.get("passage") or {}
                                if psg.get("hit") or psg.get("before"):
                                    where = []
                                    if psg.get("page"):
                                        where.append(f"第 {psg['page']} 页")
                                    if psg.get("section"):
                                        where.append(str(psg["section"]))
                                    if psg.get("total"):
                                        where.append(f"整段共 {psg['total']} 字")
                                    _b = _html.escape(psg.get("before") or "")
                                    _h = _html.escape(psg.get("hit") or "")
                                    _a = _html.escape(psg.get("after") or "")
                                    # 内层再用 st.expander 会嵌套报错，这里用原生 details 折叠
                                    st.markdown(
                                        '<details style="margin:4px 0 8px">'
                                        '<summary style="cursor:pointer;font-size:13px;color:#2f6fb3">'
                                        '看原文整段（黄色那句就是它引的）</summary>'
                                        '<div style="font-size:12px;color:#8a97a5;margin:6px 0 4px">'
                                        + _html.escape("　·　".join(where)) + '</div>'
                                        '<div style="max-height:280px;overflow:auto;background:#fafbfc;'
                                        'border:1px solid #e6ebf0;border-radius:8px;padding:10px 12px;'
                                        'font-size:13px;line-height:1.8;color:#31404f">…'
                                        + _b + '<mark style="background:#ffe98a;color:#1f2d3a">'
                                        + _h + '</mark>' + _a + '…</div></details>',
                                        unsafe_allow_html=True)
                                if f.get("quote"):
                                    _fzh = zh_text(f["quote"])
                                    if _fzh:
                                        st.caption("这句的中文：" + _fzh)
                    sub = r.get("sub") or {}
                    if sub.get("nodes"):
                        st.caption("这次回答用到的图谱部分（点节点能看它连到谁）：")
                        st_html(graph_view.render_html(sub, height=360), height=380, scrolling=False)

    if not MODEL_OK:
        st.warning("要调模型：先在左侧填你自己的 API Key，否则问不了、也出不了报告。")

    with st.expander("手上有现成方案，想让判据先说一句该不该做？（可选）"):
        st.multiselect("拟实施措施（选了就跟着下一份报告一起判）",
                       list(traps.MEASURE_PRECONDITION.keys()),
                       default=list(st.session_state.get("qa_proposed") or []),
                       key="qa_prop_w")

    try:
        inp = st.chat_input("问一句；要传数据表，点上面的「Upload」或把 CSV 拖到这里",
                            accept_file=True, file_type=["csv"],
                            disabled=not MODEL_OK)
    except TypeError:
        # 老版本 Streamlit 不支持拖文件，退化成纯文字输入
        inp = st.chat_input("问一句（当前版本不支持拖文件，报告用一句话描述地块即可）",
                            disabled=not MODEL_OK)
    if inp:
        text = (inp.text or "").strip()
        files = list(getattr(inp, "files", None) or [])
        handled = False
        if files:
            with st.spinner("正在读表、出报告……"):
                _ingest_file(files[0])
            handled = True
        if not handled and text:
            pool = st.session_state.get("qa_pending") or []
            picked = next((s for s in pool if s["patch_id"].upper() == text.upper()), None)
            if picked:
                st.session_state.pop("qa_pending", None)
                with st.spinner(f"正在出 {picked['patch_id']} 的报告……"):
                    try:
                        _run_report(picked, picked["patch_id"])
                    except Exception as ex:
                        hist.append({"kind": "msg", "text": f"出报告时出错：{type(ex).__name__}: {ex}"})
                handled = True
        if not handled and text:
            hint = ("郁闭度", "海拔", "坡度", "隔离度", "榕属", "群体数", "干扰指数", "公顷", "面积",
                    "斑块", "降雨", "道路")
            if sum(1 for w in hint if w in text) >= 3:
                with st.spinner("正在读这段话里的数字……"):
                    try:
                        row, notes, method = survey_nl.parse_free_text(text)
                        vals = {fd["name"]: str(row.get(fd["name"], "") or "") for fd in survey_mod.FIELDS}
                        cleaned, errs = survey_nl.confirm_row(vals)
                        if errs or not cleaned:
                            # 没说全的那几项，先用内置样例里同斑块的数顶上，省得来回补
                            base = next((d for d in DEMO_SURVEYS
                                         if d.get("patch_id") == (row.get("patch_id") or "")), None)
                            if not base and DEMO_SURVEYS:
                                base = DEMO_SURVEYS[0]
                            filled = []
                            if base:
                                merged = dict(vals)
                                for fd in survey_mod.FIELDS:
                                    if (not str(merged.get(fd["name"], "") or "").strip()
                                            and str(base.get(fd["name"], "") or "").strip()):
                                        merged[fd["name"]] = str(base[fd["name"]])
                                        filled.append(f"{fd['label']}：{base[fd['name']]}（借 {base['patch_id']} 的）")
                                cleaned, errs = survey_nl.confirm_row(merged)
                            if (not errs) and cleaned:
                                if filled:
                                    hist.append({"kind": "msg",
                                                 "text": "你没说的这几项，我先用内置样例的数顶上：\n\n- "
                                                         + "\n- ".join(filled)})
                                _run_report(cleaned, cleaned.get("patch_id") or "这块地")
                            else:
                                hist.append({"kind": "msg", "text": "**这段话还缺几项关键数字：**\n\n"
                                                                   + "\n".join("- " + e for e in errs)
                                                                   + "\n\n补齐后再发一次（一句话说完就行），"
                                                                     "或者干脆把监测数据 CSV 拖进来。"})
                    except Exception as ex:
                        hist.append({"kind": "msg", "text": f"出报告时出错：{type(ex).__name__}: {ex}"})
                handled = True
        if not handled and text:
            hist.append({"kind": "ask", "q": text,
                         "r": ask.answer(store, text, client)})
        st.rerun()


# ================================================================== 第四页
elif page in ("体检与审核", "一键体检", "图谱审核"):
    st.header("体检与审核")
    st.caption("一页做完，顺序固定：先审核证据、收进图谱；再体检整张图靠不靠得住；不对的当场作废。")
    st.markdown(
        "**顺序为什么不能反**：审核决定“谁进图谱”，体检检查“进了图谱的对不对”。"
        "没进图谱的东西，体检根本看不见。\n\n"
        "**在查什么**：图谱里每条关系，论文里到底说没说——原话搜得到、主语谓语搭得上、盖了等级章、"
        "换个模型重读也读到、没漏、没读反。")

    st.markdown("### 第一步：审核证据，决定谁进图谱")
    _n_pend = len(store.list_claims(status="pending")) + len(store.list_claims(status="conflict"))
    _n_appr = len(store.list_claims(status="expert_approved"))
    st.caption(f"现在待审 {_n_pend} 条、已确认 {_n_appr} 条。这一步不花钱：只核“原句在不在原文、意思有没有被改”，"
               "你点「确认」它才画进图谱，点「作废」就不进。确认完再往下体检。")
    with st.expander(f"打开待审清单：确认 / 作废 / 改值（{_n_pend} 条待审）", expanded=False):
        _render_audit()

    st.divider()
    st.markdown("### 第二步：整张图扫一眼（不花钱、几秒）")
    st.caption("这一步在你自己电脑上算，几秒出，不调模型、不花钱、不填 key 也能跑。")
    _g = check_claim.check_graph(store)
    _m1, _m2, _m3, _m4, _m5 = st.columns(5)
    _m1.metric("关系边", _g["edges"], help="图谱里一共连了多少条关系")
    _m2.metric("边全过", _g["passed"], help="几条关系的证据齐全、站得住")
    _m3.metric("只有 1 篇撑着", len(_g["thin"]), help="只靠一篇文献撑，最容易被质疑")
    _m4.metric("说法相反", len(_g["cross"]), help="几篇文献说法打架，却还连成一条边")
    _m5.metric("确认了没用上", len(_g["lonely"]), help="有证据但没接进图谱，等于漏掉了")
    if _g["thin"]:
        with st.expander(f"只靠 1 篇文献撑着的（{len(_g['thin'])} 条）：去找第二篇，或别太信它"):
            for _e in _g["thin"]:
                st.markdown(f"- {_e['s_name']} —{ontology.REL_LABEL.get(_e['rel'], _e['rel'])}→ "
                            f"{_e['o_name']}　置信度 {round(float(_e.get('confidence') or 0), 2)}")
    if _g["cross"]:
        with st.expander(f"几篇文献说法打架的（{len(_g['cross'])} 组）：这是真正的矛盾，要人来判"):
            for _x in _g["cross"]:
                st.markdown(f"- {_x['subject']} —{ontology.REL_LABEL.get(_x['rel'], _x['rel'])}→ "
                            f"库里同时写着：{'、'.join(_x['objects'])}")
    if _g["lonely"]:
        with st.expander(f"确认过却没用上的（{len(_g['lonely'])} 条）：白确认了，接进图谱才行"):
            for _c2 in _g["lonely"]:
                st.markdown(f"- {_c2['s_name']} —{ontology.REL_LABEL.get(_c2['rel'], _c2['rel'])}→ {_c2['o_name']}")
    if _g["empty_claim"]:
        with st.expander(f"写成了关系、下面却一条证据都没有（{len(_g['empty_claim'])} 条）"):
            for _e in _g["empty_claim"]:
                st.markdown(f"- {_e['s_name']} —{ontology.REL_LABEL.get(_e['rel'], _e['rel'])}→ {_e['o_name']}")
    if _g["overclaim"]:
        with st.expander(f"证据偏弱、置信度却标很高的（{len(_g['overclaim'])} 条）：评分别虚高"):
            for _e in _g["overclaim"]:
                st.markdown(f"- {_e['s_name']} —{ontology.REL_LABEL.get(_e['rel'], _e['rel'])}→ "
                            f"{_e['o_name']}　置信度 {round(float(_e.get('confidence') or 0), 2)}")

    st.divider()
    st.markdown("### 第三步：正式体检（点一次，机器跑完）")
    st.caption("点一次，机器自己核原文、换模型重读、先考裁判再判条目。约两分钟、几毛钱，花你自己的 key。")
    if not CROSS_OK:
        st.warning("侧栏「② 第二个模型」还没填 key，第 2–4 件做不了。填一个**跟主模型不同**的（"
                   "现在填的是 DeepSeek，换成豆包方舟那串），再点体检。")

    if st.button("开始体检（一步跑完）", type="primary", use_container_width=True,
                 disabled=not CROSS_OK, key="health_run"):
        _pools = [x["doc_id"] for x in store.list_literature()
                  if x.get("verify_status") in ("verified", "user_uploaded")
                  and (store.list_chunks(x["doc_id"]) or [])][:3]
        _rep = {"hard": None, "cross": None, "cal": None, "judge": None}
        with st.status("正在体检，别关页面……", expanded=True) as _stt:
            _stt.write("① 核对全库每条证据的引用：原话到底在不在原文里")
            _rep["hard"] = audit.hard_audit(store)
            _h = _rep["hard"]
            _stt.write(f"　　完成：{_h['n_claim']} 条，原话搜不到 {_h['n_quote_missing']} 条，"
                       f"主语谓语搭不上 {_h['n_type_bad']} 条")
            _stt.write("② 让第二个模型独立重读前 3 篇的各 8 块原文（它看不到主模型的答案）")
            _rep["cross"] = audit.cross_stats(store, _pools, llm_mod.get_cross_llm(), 8)
            _c = _rep["cross"]
            _stt.write(f"　　完成：读 {_c['n_chunks']} 块，主模型 {_c['main_n']} 条，"
                       f"第二个模型 {_c['second_n']} 条，两边都认 {_c['both']} 条")
            _stt.write("③ 出 4 道已知答案的假题考裁判（把结论的宾语换成明显不搭的东西）")
            _rep["cal"] = audit.judge_calibration(store, llm_mod.get_cross_llm(), 4)
            _stt.write(f"　　完成：抓住 {_rep['cal']['caught']}/{_rep['cal']['n']} 条假题")
            if _rep["cal"]["n"] and _rep["cal"]["rate"] >= 0.75:
                _stt.write("④ 裁判合格，开始判 10 条真条目（每条判两次取一致）")
                _rep["judge"] = audit.judge_library(store, _pools, llm_mod.get_cross_llm(), 10)
                _stt.write(f"　　完成：核 {_rep['judge']['n']} 条，"
                           f"原文支持 {_rep['judge']['ok']} 条，不支持 {_rep['judge']['bad']} 条")
            else:
                _stt.write("④ 裁判没考过，跳过判真条目（免得用它瞎判）")
            _stt.update(label="体检完成", state="complete", expanded=False)
        st.session_state["health"] = _rep

    _r = st.session_state.get("health")
    if _r and _r.get("hard"):
        _h, _c, _cal, _j = _r["hard"], _r["cross"], _r["cal"], _r["judge"]

        def _grade(rate, good, warn):
            return "good" if rate >= good else ("warn" if rate >= warn else "bad")

        # (名字, 现在, 等级, 及格线, 这是什么, 不改会怎样, 怎么改)
        _rows = []
        _rows.append(("引用对得上原文", f"{_h['quote_rate'] * 100:.1f}%",
                      _grade(_h["quote_rate"], 0.98, 0.90), "98%",
                      "每条证据抄的那句原话，能在原文里一个字一个字地找到",
                      "找不到就是编的，等于假证据，写进报告会被当场拆穿",
                      "往下翻到「一键整改」，机器把这些搜不到的直接作废"))
        _rows.append(("数字没被改", f"{_h['num_rate'] * 100:.1f}%" if (_h["n_num_ok"] + _h["n_num_bad"]) else "没有数字",
                      _grade(_h["num_rate"], 0.99, 0.95) if (_h["n_num_ok"] + _h["n_num_bad"]) else "good", "99%",
                      "原话里的数字（比如 52%、780 米），原文里也是这个数",
                      "数字被顺手改了，结论直接错，而且看不出来",
                      "下面会点名叫出哪几条，回到上面第一步那张卡片里把数字改回去；改不动就作废"))
        _rows.append(("主语谓语搭得上", f"{_h['type_rate'] * 100:.1f}%",
                      _grade(_h["type_rate"], 0.95, 0.85), "95%",
                      "主语和宾语该不该出现在这个关系里（「封山育林」不能「分布于」某地）",
                      "类型串了，图谱连出来的线就是错的，别人一查就发现",
                      "下面点名叫出串了的几条，回到上面第一步那张卡片里改关系或改宾语；改不动就作废"))
        _rows.append(("每条都盖了等级章", f"{_h['level_rate'] * 100:.1f}%",
                      _grade(_h["level_rate"], 0.98, 0.80), "98%",
                      "每条都有「很稳／含糊／废」里的一个，没有空着的",
                      "空着的在统计和报告里会被漏掉，等于白抽",
                      "点「一键整改」，空的统一补成「含糊」，一条不落"))
        if _c:
            _rows.append(("换模型重读也读到", f"{_c['precision'] * 100:.1f}%",
                          _grade(_c["precision"], 0.80, 0.60), "80%",
                          "主模型抽出来的结论里，另一个模型不看答案也抽到的比例",
                          "比例低＝主模型贪多，把普通描述也当结论，图谱里多出假边",
                          "下面列出「只有主模型读到」的条目，在本页卡片上直接核对、不成立的作废；"
                          "整批重抽在「文献管理」勾上“连抽过的也重新抽一遍”再跑"))
            _rows.append(("该读的没漏", f"{_c['recall'] * 100:.1f}%",
                          _grade(_c["recall"], 0.70, 0.50), "70%",
                          "另一个模型读出来的结论里，主模型也读到的比例",
                          "比例低＝主模型漏读，图谱缺东西，问它答不上来",
                          "下面列出「另一个模型读到、你库里没有」的条目，回到上面第一步手工补上；"
                          "或到「文献管理」把那篇重抽一遍"))
        if _cal and _cal["n"]:
            _rows.append(("裁判判得准", f"{_cal['rate'] * 100:.0f}%（{_cal['caught']}/{_cal['n']} 道假题）",
                          _grade(_cal["rate"], 0.75, 0.5), "75%",
                          "拿几道故意改错的假题考它，它能不能判「不支持」",
                          "抓不住假题，说明它判卷是瞎给，用它判等于没判",
                          "侧栏「② 第二个模型」换另一家的模型（现在填 DeepSeek，就换豆包方舟），再体检"))
        if _j and _j["n"]:
            _badr = _j["bad"] / _j["n"]
            _rows.append(("原文没被读反", f"不支持 {_j['bad']}／支持 {_j['ok']}／拿不准 {_j['meh']}",
                          "good" if _badr <= 0.05 else ("warn" if _badr <= 0.15 else "bad"),
                          "不支持 ≤5%",
                          "裁判拿原文逐条核，明确说「原文不支持」的越少越好",
                          "有「不支持」就是把原文读反了，这种必须删",
                          "点「一键整改」，把判「不支持」的直接作废"))

        _bad = [r for r in _rows if r[2] == "bad"]
        _warn = [r for r in _rows if r[2] == "warn"]
        _icon = {"good": "🟢", "warn": "🟡", "bad": "🔴"}

        if _bad:
            st.error("**结论：现在还别拿去用。** 这几项红灯：" + "、".join(r[0] for r in _bad)
                     + "。能一键改的，往下点「一键整改」；改不了的那几项，按下面每一条写的去点。"
                     "改完再体检一次，灯变绿再写进论文。")
        elif _warn:
            st.warning("**结论：能用，但有小毛病。** 黄灯：" + "、".join(r[0] for r in _warn)
                       + "。不改也能跑，但答辩时很可能被问到，改了更稳。")
        else:
            st.success("**结论：这张图谱可以当正式结果用。** 原话对得上、没有编造、换个模型读也一致、裁判判得准。"
                       "这一段可以原样写进论文的「系统测试」，数字都带样本量。")

        st.dataframe(
            [{"灯": _icon[r[2]], "查什么": r[0], "现在": r[1], "及格线": r[3]} for r in _rows],
            use_container_width=True, hide_index=True)

        st.caption("上面这张表就是各项分数；下面列出具体哪几条不对，一条一条改。")
        # ---- 哪几条不对：一条一条摆出来，每条都能当场处理
        _doclab = {}
        _seq = {}
        _full = {}
        for _d in store.list_literature():
            _t = (_d.get("title_zh") or _d.get("title") or _d["doc_id"])
            _doclab[_d["doc_id"]] = "《" + _t[:32] + "》"
            try:
                _ci = cite.doc_cite(store, _d["doc_id"])
                _au = (_ci.get("authors") or "")
                _au = [x.strip() for x in re.split(r"[,;、]", _au) if x.strip()]
                _au = "、".join(_au[:3]) + ("等" if len(_au) > 3 else "")
                _nm = _ci.get("venue") or ""
                _yr = _ci.get("year") or ""
                _bits = [x for x in [_au, _t[:40], _nm, str(_yr) if _yr else ""] if x]
                _full[_d["doc_id"]] = "，".join(_bits) + (f"　doi.org/{_ci['doi']}" if _ci.get("doi") else "（库里没有 DOI）")
            except Exception:  # noqa: BLE001
                _full[_d["doc_id"]] = _t[:40]
            for _ch in (store.list_chunks(_d["doc_id"]) or []):
                _seq[_ch["chunk_id"]] = _ch.get("seq")

        def _brief(c, why, kind, quote=""):
            return {"cid": c.get("claim_id"), "kind": kind, "why": why,
                    "line": "%s —%s→ %s" % (c.get("s_name"), ontology.REL_LABEL.get(c.get("rel"), c.get("rel")),
                                            c.get("o_name")),
                    "doc": _doclab.get(c.get("doc_id"), ""),
                    "doc_id": c.get("doc_id"),
                    "seq": _seq.get(c.get("chunk_id")),
                    "chunk_id": c.get("chunk_id"),
                    "quote": (quote or c.get("quote") or "").strip()}

        _why_of = {"quote": "原话在原文里搜不到", "judge": "裁判说原文不支持",
                   "num": "数字跟原文对不上", "type": "主语和谓语搭不上",
                   "level": "等级空着，没盖章"}
        _prob_items = []
        for _x in _h["bad_quote"]:
            _c0 = store.get_claim(_x["claim_id"]) or {}
            if (_c0.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            _prob_items.append(_brief(_c0, _x["why"], "quote", _x.get("quote", "")))
        for _jj in (_j["judged"] if _j else []):
            if _jj["verdict"] != "不支持":
                continue
            _c0 = store.get_claim(_jj["claim_id"]) or {}
            if (_c0.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            _prob_items.append(_brief(_c0, "裁判说原文不支持", "judge"))
        for _x in _h["bad_num"]:
            _c0 = store.get_claim(_x["claim_id"]) or {}
            if (_c0.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            _prob_items.append(_brief(_c0, _x["why"], "num", _x.get("quote", "")))
        for _x in _h["bad_type"]:
            _c0 = store.get_claim(_x["claim_id"]) or {}
            if (_c0.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            _prob_items.append(_brief(_c0, _x["why"], "type"))
        for _x in _h["bad_level"]:
            _c0 = store.get_claim(_x["claim_id"]) or {}
            if (_c0.get("review_status") or "") in ("rejected", "expert_rejected"):
                continue
            _prob_items.append(_brief(_c0, _x["why"], "level"))

        _seen = {}
        for x in _prob_items:
            if x["cid"] in _seen:
                _seen[x["cid"]]["why"] += "；" + x["why"]
            else:
                _seen[x["cid"]] = x
        _prob_items = list(_seen.values())

        _msg = st.session_state.pop("health_msg", None)
        if _msg:
            st.success(_msg)

        if _prob_items:
            st.markdown(f"## 哪几条不对：一共 {len(_prob_items)} 条")
            st.caption("每一行就是图谱里真实的一条关系；后面写着它出自哪篇文献的第几段。"
                       "右边按钮点一下就当场处理，不用你去别的页面翻。")
            _groups = [("quote", "① 原话在原文里搜不到（等于编的）"),
                       ("judge", "② 裁判说原文不支持（等于把原文读反了）"),
                       ("num", "③ 数字跟原文对不上"),
                       ("type", "④ 主语和谓语搭不上"),
                       ("level", "⑤ 等级空着（统计和报告里会被漏掉）")]
            _hint_of = {"quote": "这句话在原文里一个字也搜不到，等于编的",
                        "judge": "裁判拿着原文读完，说原文不支持这句",
                        "num": "它抄的数字，原文里不是这个数",
                        "type": "「封山育林」不能「分布于」某地——类型串了",
                        "level": "没盖「很稳／含糊／废」的章，统计时会被漏掉"}
            for _k, _title in _groups:
                _sub = [x for x in _prob_items if x["kind"] == _k]
                if not _sub:
                    continue
                st.markdown(f"**{_title}：{len(_sub)} 条**")
                st.caption(_hint_of[_k])
                for _n, x in enumerate(_sub[:8], 1):
                    with st.container(border=True):
                        st.markdown(f"**{_n}. {x['line']}**")
                        _where = (x["doc"] or "找不到出处") + (f"　·　第 {x['seq']} 段" if x["seq"] else "")
                        st.caption(f"出自：{_where}")
                        if x["quote"]:
                            st.caption(f"它引的原话：“{x['quote'][:70]}”")
                        _ws = re.split(r"主语类型|宾语类型|定义域|值域", x["why"])[0].strip("（ 　；")
                        if _k == "type" or not _ws:
                            _ws = _hint_of[_k]
                        st.caption(f"为什么不行：{_ws}")
                        _b1, _b2, _b3 = st.columns([0.28, 0.28, 0.44])
                        with _b1:
                            if _k == "level":
                                if st.button("补成「含糊」", key=f"one_{_k}_{x['cid']}",
                                             use_container_width=True):
                                    store.update_claim(x["cid"], evidence_level="L2")
                                    flush_store()
                                    _r["hard"] = audit.hard_audit(store)
                                    st.session_state["health"] = _r
                                    st.session_state["health_msg"] = "把这条的等级补成了「含糊」，其他地方一个字没动。"
                                    st.rerun()
                            else:
                                if st.button("作废这条", key=f"one_{_k}_{x['cid']}",
                                             use_container_width=True):
                                    store.set_claim_status(x["cid"], "expert_rejected", "体检逐条：" + _why_of[_k])
                                    _ne = pipeline.rebuild_edges(store)
                                    flush_store()
                                    _r["hard"] = audit.hard_audit(store)
                                    st.session_state["health"] = _r
                                    st.session_state["health_msg"] = (
                                        f"作废了这条：{x['line']}。图谱已按剩下的证据重建，"
                                        f"现在一共 {_ne} 条边——去「知识图谱」刷新就能看到它没了。")
                                    st.rerun()
                        with _b2:
                            if x["chunk_id"]:
                                with st.popover("看这段原文"):
                                    _p = cite.passage(store, x["chunk_id"], None, None, x["quote"])
                                    if _p.get("section") or _p.get("page"):
                                        st.caption(f"位置：{_p.get('section') or ''} 第 {_p.get('page') or '?'} 页")
                                    st.markdown(f"……{_p['before']}**{_p['hit'] or '（原文里找不到这句）'}**{_p['after']}……")
                        with _b3:
                            _fulltxt = _full.get(x.get("doc_id"), "")
                            if _fulltxt:
                                st.caption(f"出处：{_fulltxt}")
                if len(_sub) > 8:
                    st.caption(f"还有 {len(_sub) - 8} 条同类没逐条列出，用下面「一键整改」一次处理完。")
        elif _h["n_claim"]:
            st.success("没有一条不对：原话全对得上、数字没被改、主谓搭得上、等级都盖了章。")

        with st.expander("换模型重读：两边对不上的条目（机器判不了，需你看原文）",
                       expanded=False):
            # ---- 换模型重读的两项：差在具体哪几条，也给出来
            if _c and (_c.get("only_main") or _c.get("only_second")):
                st.markdown("## 换模型重读：两边对不上的具体条目")
                st.info("**为什么这里没有「一键整改」**：这些条目不是机器能判对错的，是两个模型读法不同。"
                        "谁对要看原文——你点「看这段原文」扫一眼，站不住的当场作废。\n\n"
                        "**作废 ≠ 删除**：文献、原文一个字都不删；只是把这条标成「不成立」，"
                        "它从此不进图谱、不进统计、不进报告。反悔也简单——在第一步的审核清单里点一下「确认」就回来了。")
                for _tt, _kk, _tip in [
                    ("只有主模型读到，另一个模型没读到", "only_main", "多半是抽多了：核对原文，站不住就作废。"),
                    ("另一个模型读到，你库里还没有", "only_second", "这是漏的：核对原文后，到「图谱审核」手工补上，或重抽这一篇。")]:
                    _sub2 = _c.get(_kk) or []
                    if not _sub2:
                        continue
                    st.markdown(f"**{_tt}：{len(_sub2)} 条**　{_tip}")
                    for _n2, x in enumerate(_sub2[:8], 1):
                        with st.container(border=True):
                            _wd = (x.get("doc") or "找不到出处") + (f"　·　第 {x['seq']} 段" if x.get("seq") else "")
                            st.markdown(f"**{_n2}. {x['line']}**")
                            st.caption(f"出自：{_wd}")
                            _q1, _q2 = st.columns([0.3, 0.7])
                            with _q1:
                                if _kk == "only_main" and x.get("claim_id"):
                                    if st.button("作废这条", key=f"cm_{x['claim_id']}", use_container_width=True):
                                        store.set_claim_status(x["claim_id"], "expert_rejected", "体检：换模型重读时另一边没读到")
                                        _ne = pipeline.rebuild_edges(store)
                                        flush_store()
                                        _c["only_main"] = [y for y in _c["only_main"] if y.get("claim_id") != x["claim_id"]]
                                        _c["main_n"] = max(0, _c.get("main_n", 1) - 1)
                                        _c["precision"] = _c["both"] / _c["main_n"] if _c["main_n"] else 0.0
                                        _r["cross"] = _c
                                        _r["hard"] = audit.hard_audit(store)
                                        st.session_state["health"] = _r
                                        st.session_state["health_msg"] = (
                                            f"作废了这条：{x['line']}（不是删除，文献和原文都在）。"
                                            f"图谱已重建，现在 {_ne} 条边；想反悔在第一步的审核清单里点「确认」就能恢复。")
                                        st.rerun()
                                elif _kk == "only_second":
                                    st.caption("补这条：回到上面第一步的待审清单，按文献找到它所在位置手工加。")
                            with _q2:
                                if x.get("chunk_id"):
                                    with st.popover("看这段原文"):
                                        _pp = cite.passage(store, x["chunk_id"], None, None, "")
                                        st.caption("这是这段原文的开头，对照着看它到底说没说：")
                                        st.markdown(f"……{_pp['before'][:900]}……")
                    if len(_sub2) > 8:
                        st.caption(f"还有 {len(_sub2) - 8} 条没列出，分别是第 9 条往后，可回到上面第一步的待审清单按文献翻。")

        with st.expander("懒得一条条点？按类型一次改完", expanded=False):
            # ---- 一键整改：只做机器能确定的事
            _ids_q = [x["claim_id"] for x in _h["bad_quote"] if x["why"] == "引用在原文里搜不到"]
            _ids_l = [x["claim_id"] for x in _h["bad_level"]]
            _ids_j = [j["claim_id"] for j in (_j["judged"] if _j else []) if j["verdict"] == "不支持"]
            _n_auto = len(_ids_q) + len(_ids_l) + len(set(_ids_j))
            if _n_auto:
                _acts = []
                if _ids_q:
                    _acts.append(f"- 作废 **{len(_ids_q)} 条**：原话在原文里搜不到，等于编的")
                if _ids_l:
                    _acts.append(f"- 补 **{len(_ids_l)} 条**：等级空着，统一补成「含糊」，只补不改结论")
                if set(_ids_j):
                    _acts.append(f"- 作废 **{len(set(_ids_j))} 条**：裁判判「原文不支持」，等于把原文读反了")
                st.markdown("**一键整改**：下面这些是机器百分之百能确定的，不用你判断——")
                st.markdown("\n".join(_acts))
                st.caption("注意：作废会让图谱少几条边，这是正常的——宁可少，不要假。")
                if st.button(f"就改这 {_n_auto} 处", key="health_fix", type="primary"):
                    for cid in _ids_q:
                        store.set_claim_status(cid, "expert_rejected", "体检：引用在原文中搜不到")
                    for cid in _ids_l:
                        store.update_claim(cid, evidence_level="L2")
                    for cid in set(_ids_j):
                        store.set_claim_status(cid, "expert_rejected", "体检：裁判判原文不支持")
                    _ne = pipeline.rebuild_edges(store)
                    flush_store()
                    _done = len(set(_ids_j))
                    if _j:
                        _j["judged"] = [x for x in _j["judged"] if x["claim_id"] not in set(_ids_j)]
                        _j["bad"] = max(0, _j["bad"] - _done)
                        _j["n"] = max(0, _j["n"] - _done)
                        _r["judge"] = _j
                    _r["hard"] = audit.hard_audit(store)
                    st.session_state["health"] = _r
                    st.session_state["health_msg"] = (
                        f"改完了 {_n_auto} 处（作废 {len(_ids_q)} 条编的、补 {len(_ids_l)} 条等级、"
                        f"作废 {_done} 条读反的）。上面这些条目已经从清单里消失了；"
                        f"图谱已按剩下的证据重建，现在 {_ne} 条边。"
                        "要重算换模型重读那几项，再点一次「开始体检」。")
                    st.rerun()
            else:
                st.caption("没有能自动改的项（原话都对得上、等级都填了）。")

            _manual = [r for r in _rows if r[2] != "good" and r[0] in
                       ("换模型重读也读到", "该读的没漏", "裁判判得准", "数字没被改", "主语谓语搭得上")]
            if _manual:
                st.markdown("**这几项机器不能一键改，按下面的字去点：**")
                for r in _manual:
                    st.caption(f"{_icon[r[2]]} {r[0]}　→　{r[6]}")

        with st.expander("为什么查这六项（答辩可以直接照这段讲）"):
            st.markdown(
                "**查出处**：机器判不了“这条知识在自然界对不对”，但判得了“这话是不是从这篇论文里读出来的”。"
                "原话搜不到就是编的，这一类必须删，没什么可讨论的。\n\n"
                "**换人读**：一个人抽、一个人判，永远觉得自己对。换另一个模型从零读同一段，"
                "两边都读到的才叫稳；只有一边读到的，说明这段文字本身难读，不是“谁错了”。\n\n"
                "**先考裁判**：裁判也会瞎说“支持”。所以先给它几道已知答案的假题（把宾语换成明显不搭的东西），"
                "它抓不住就没资格判真条目。这是让自动判卷可信的唯一办法。\n\n"
                "**为什么报区间不报一个数**：抽十几条估出来的比例本身带误差；只报 56% 会让人以为精确到个位。\n\n"
                "**整套一共几道关**：论文真不真（Crossref、OpenAlex 双查）→ 原话在不在原文（逐字搜）→ "
                "关系合不合本体（类型检查）→ 换模型读是否一致 → 裁判判原文是否支持 → 决策时再加“该不该花钱”的规则。")


# ---------------------------------------------------------------- 收尾：英文自动中文
zh_flush()





