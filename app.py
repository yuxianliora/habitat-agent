"""海南长臂猿生境修复智能体 · 云端版入口。

与本地开发版同源：判定逻辑、规则表、证据库全部来自 habitat_agent，
唯一差别是图数据来自打包进仓库的 SQLite（data/habitat_graph.db），
因此不需要 Neo4j、不需要后端服务、不需要模型 key，可部署在免费托管平台。

运行：streamlit run app.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:  # 保证任何工作目录下都能 import 到 habitat_agent
    sys.path.insert(0, str(ROOT))

from habitat_agent import config
from habitat_agent.graph_view import GraphStore, case_subgraph, neighborhood, render
from habitat_agent.nlu import merge_patch, parse_question
from habitat_agent.run_assessment import assess

st.set_page_config(
    page_title="海南长臂猿生境修复智能体",
    page_icon="🐒",
    layout="wide",
)

_INTRO = (
    "输入一片林地的指标，我给出：退化诊断 → 主导威胁（带证据句与出处）→ "
    "该做 / 先核实 / 别做 → 依据 → 数据缺口。\n\n"
    "全程离线规则判定，**不调用大模型、每轮零费用**；数字全部来自规则引擎，不由模型生成。"
)

EXAMPLES = [
    (
        "低海拔次生林（易误判）",
        "霸王岭东侧一片海拔650米的次生林，连通性0.4，郁闭度0.35，食源密度是基线的一半，"
        "每年干扰8次，长臂猿经常在里面活动，距家域0.5公里，旁边斑块间距400米，该怎么办？",
    ),
    (
        "高海拔原生林（不该修）",
        "有一片海拔1350米的原生林，郁闭度0.85，食源密度0.95，连通性0.85，每年干扰2次，"
        "很少见到长臂猿，要不要修复？",
    ),
    (
        "人工林（重度退化）",
        "720米的人工林，面积45公顷，连通性0.28，郁闭度0.2，食源0.35，每年盗猎盗伐25次，"
        "没有长臂猿活动，里面有村屯和商品林，与最近斑块间距300米。",
    ),
]

_CORE_LABELS = {
    "elevation_m": "海拔（多少米）",
    "vegetation_type": "植被型（原生林/次生林/人工林/退化地/灌丛）",
}
_STATUS_ICON = {"推荐": "✅", "需现场核实": "⚠️", "不推荐": "❌"}


# ---------------------------------------------------------------- 资源与状态

@st.cache_resource
def _rules() -> Dict[str, Any]:
    return config.load_rules()


@st.cache_resource
def _driver():
    return config.neo4j_driver()


@st.cache_resource
def _store() -> GraphStore | None:
    """把导出的实体关系读进内存，供图谱视图使用。"""
    if not config.LOCAL_GRAPH_DB.exists():
        return None
    try:
        return GraphStore(config.LOCAL_GRAPH_DB)
    except Exception:
        return None


_LEGEND = (
    "节点：蓝＝你输入的斑块 · 橙＝退化类型 · 深绿＝物种 · 红＝威胁因素 · "
    "绿＝推荐措施 · 橙框＝需核实措施 · 其他颜色＝措施在图谱里真正作用/影响的对象（按本体类别上色）"
)


@st.cache_resource
def _graph_badge() -> str:
    driver = _driver()
    if driver is None:
        return "未加载图谱（纯规则模式）"
    try:
        with driver.session() as s:
            n = s.run("MATCH (e:__Entity__) RETURN count(e) AS c").single()["c"]
            d = s.run("MATCH (x:__Document__) RETURN count(x) AS c").single()["c"]
        return f"证据库已加载：实体 {n} 个、文献 {d} 篇"
    except Exception:
        return "证据库读取异常（降级为纯规则模式）"


def _init_state() -> None:
    for key, value in (("patch", {}), ("history", []), ("turns", 0)):
        if key not in st.session_state:
            st.session_state[key] = value


def _core_missing(patch: Dict[str, Any]) -> List[str]:
    miss = [v for k, v in _CORE_LABELS.items() if patch.get(k) is None]
    if not any(
        patch.get(k) is not None
        for k in ("connectivity", "canopy_closure", "food_tree_density_ratio", "human_disturbance_per_year")
    ):
        miss.append("至少一项现状指标（连通性 / 郁闭度 / 食源密度 / 干扰次数）")
    return miss


def _read_back(patch: Dict[str, Any]) -> str:
    """把我读到的指标回显出来，便于用户当场纠错。"""
    lab = [
        ("elevation_m", "海拔", "米"), ("vegetation_type", "植被型", ""),
        ("area_ha", "面积", "公顷"), ("connectivity", "连通性", ""),
        ("canopy_closure", "郁闭度", ""), ("food_tree_density_ratio", "食源密度", ""),
        ("human_disturbance_per_year", "年干扰", "次"), ("patch_gap_m", "斑块间距", "米"),
        ("distance_to_home_range_km", "距家域", "公里"),
    ]
    use = {"high": "高频利用", "medium": "偶尔利用", "low": "很少利用", "none": "无活动"}
    got = []
    for field, name, unit in lab:
        v = patch.get(field)
        if v is None:
            continue
        num = f"{v:g}" if isinstance(v, (int, float)) else str(v)
        got.append(f"{name} {num}{unit}")
    if patch.get("gibbon_use_intensity") in use:
        got.append(use[patch["gibbon_use_intensity"]])
    if patch.get("has_residents_or_plantation") is True:
        got.append("有居民/商品林")
    return "、".join(got)


# ---------------------------------------------------------------- 报告卡片

def _card(result: Dict[str, Any]) -> str:
    patch = result["patch"]
    diag = result["diagnosis"]
    traps = result["traps"]
    measures = result["measures"]
    threats = result["threats"]
    meta = result.get("meta") or {}
    name = patch.get("patch_name") or patch.get("patch_id") or "该斑块"
    elev = diag["elevation"]
    L: List[str] = []

    if diag["triggered"]:
        types = "、".join(f"{t['name']}（{t['severity']}）" for t in diag["triggered"])
        L.append(f"**结论**：{name} 位于{elev['label']}，判为 **{types}**。")
    elif diag.get("not_evaluated"):
        L.append(
            f"**结论**：暂不下结论。位于{elev['label']}，"
            f"有 {len(diag['not_evaluated'])} 项判据缺数据，补齐后才能判是否退化。"
        )
    else:
        L.append(f"**结论**：位于{elev['label']}，各项指标均未触发退化判据，暂不需要修复工程。")
    L.append("")

    if diag["triggered"] and threats:
        L.append("**主导威胁（来自证据库，按相关度与证据强度排序）**")
        for i, t in enumerate(threats[:3], 1):
            ev = (t.get("evidence") or "").strip()
            src = (t.get("source_file") or "").replace(".txt", "").replace(".md", "")
            L.append(f"{i}. **{t['threat']}**" + (f" —— {ev}" if ev else "") + (f"（出处：{src}）" if src else ""))
        L.append("")
    elif diag["triggered"]:
        L.append("**主导威胁**：证据库里没检索到与本次退化类型匹配的威胁证据（可能是覆盖不足，不代表没有威胁）。")
        L.append("")

    ok = [m for m in measures if m["status"] == "推荐"]
    chk = [m for m in measures if m["status"] == "需现场核实"]
    no = [m for m in measures if m["status"] == "不推荐"]
    if diag["triggered"]:
        for group, title in ((ok, f"该做（{len(ok)} 条）"), (chk, f"先核实再做（{len(chk)} 条）"), (no, f"别做（{len(no)} 条）")):
            if not group:
                continue
            L.append(f"**{title}**")
            for m in group:
                icon = _STATUS_ICON[m["status"]]
                L.append(f"{icon} **{m['name']}**：{m['one_line'] if m['status'] == '推荐' else ('；'.join(m['reasons']) or '条件不满足')}")
                if m["status"] == "推荐":
                    if m.get("reasons"):
                        L.append(f"　- 依据：{m['reasons'][0]}")
                    if m.get("scale_hint"):
                        L.append(f"　- 规模：{m['scale_hint']}")
            L.append("")

    for t in traps:
        L.append(f"**⚠️ 先别动手：{t['name']}**")
        L.append(t["alert"])
        L.append(f"处置：{t['consequence']}")
        L.append("")

    gaps = meta.get("gaps") or []
    if gaps:
        L.append("**还缺这些数据（补齐后判断会更准）**")
        for g in gaps[:5]:
            L.append(f"- {g}")
        L.append("")

    L.append(
        f"*规则引擎判定 · 零模型调用 · 耗时 {meta.get('elapsed', 0):.2f} 秒 · "
        f"{meta.get('rules_version', '')} · 图谱查询 {meta.get('query_count', 0)} 次*"
    )
    return "\n".join(L)


# ---------------------------------------------------------------- 单轮处理

def _handle(text: str) -> None:
    st.session_state["turns"] += 1
    parsed, _ = parse_question(text)
    st.session_state["patch"] = merge_patch(st.session_state.get("patch") or {}, parsed)
    patch = dict(st.session_state["patch"])
    patch.setdefault("patch_id", f"CHAT-{st.session_state['turns']}")
    patch.setdefault("patch_name", "对话录入的斑块")

    miss = _core_missing(patch)
    read_back = _read_back(patch)
    if miss and not read_back:
        msg = "先说这几点我就能判（不用一次说全）：\n\n" + "\n".join(f"- {m}" for m in miss)
        st.session_state["history"].append({"role": "user", "text": text})
        st.session_state["history"].append({"role": "assistant", "text": msg})
        return

    result = assess(patch, _driver(), _rules(), out_dir=None, tag="云端")
    head = f"_我从这句话读到：{read_back}。读错了直接告诉我正确数值。_\n\n" if read_back else ""
    if miss:
        head += f"_还缺 {'、'.join(miss)}，先给能判的部分。_\n\n"

    st.session_state["history"].append({"role": "user", "text": text})
    st.session_state["history"].append(
        {"role": "assistant", "text": head + _card(result), "result": result, "markdown": result["markdown"]}
    )


# ---------------------------------------------------------------- 界面

def _sidebar() -> None:
    with st.sidebar:
        st.subheader("运行状态")
        st.caption(_graph_badge())
        st.caption(f"规则版本：{_rules()['version']}")
        st.caption("判定链路：退化判据 → 海拔带 → 主导威胁 → 8 条措施适用性 → 四类认知陷阱")

        if st.button("清空对话与已录指标"):
            st.session_state["patch"] = {}
            st.session_state["history"] = []
            st.session_state["turns"] = 0
            st.rerun()

        with st.expander("适用边界与已知短板"):
            st.markdown(
                "- 输出是**决策参考**，不是施工方案；措施落地前必须现场核实\n"
                "- 关系溯源目前到文献级，未到句级的字符位置\n"
                "- 食源匮乏、人为干扰两条阈值为课题组暂定值，尚无文献支撑\n"
                "- 图谱里措施存在同义重复（廊桥/生态廊桥/廊道等），待实体归并\n"
                "- 指标缺失时降级回答，并明确列出缺口，不臆造数字"
            )
        st.caption("Streamlit 免费版：12 小时无访问会休眠，打开时点“唤醒”即可。")


def _use_example(text: str) -> None:
    """示例按钮的回调：把样例写进待发送区，避免在脚本里直接 st.rerun 造成重复运行。"""
    st.session_state["draft"] = text


def main() -> None:
    _init_state()
    _sidebar()

    st.title("🐒 海南长臂猿生境修复智能体")
    st.markdown(_INTRO)

    st.markdown("**示例（点一下直接提问）**")
    cols = st.columns(3)
    for i, (label, example) in enumerate(EXAMPLES):
        cols[i].button(label, use_container_width=True, on_click=_use_example, args=(example,))

    with st.expander("为什么它能给结论（六步固定流程）"):
        st.markdown(
            "1. **判退化**：指标对阈值表，判退化类型与等级（不调模型）\n"
            "2. **定海拔带**：600 米以下 / 600–800 / 800–1300 / 1300 以上，决定该不该投入\n"
            "3. **查主导威胁**：按退化类型从证据库取威胁证据句，按相关度+权重排序\n"
            "4. **挑措施**：8 条候选，逐条核对海拔、植被型、连通性、间距、干扰频次等适用条件\n"
            "5. **判三态**：每条措施只给 ✅推荐 / ⚠️需现场核实 / ❌不推荐\n"
            "6. **查认知陷阱**：T1 低质量误判 / T2 高海拔无效投入 / T3 低于适宜带 / T4 无病勿修"
        )

    with st.expander("🕸 图谱浏览器：选一个实体，看它在图谱里连着什么"):
        store = _store()
        if store is None:
            st.caption("证据库未加载，图谱视图不可用（纯规则模式）")
        else:
            key_nodes = store.top_nodes(k=16)
            opts = ["海南长臂猿"] + [n for n, _, _ in key_nodes if n != "海南长臂猿"]
            display = [f"{n}（{store.type_of.get(n, '未知')} · {store.degree(n)} 条）" for n in opts]
            picked = st.selectbox("中心实体（括号里是它的本体类别和关系条数）", display, index=0)
            center = opts[display.index(picked)]
            typed = st.text_input("也可以直接输入实体名，例如：霸王岭地区、绳索树冠廊道、盗猎", "")
            if typed.strip():
                if typed.strip() in store.type_of:
                    center = typed.strip()
                else:
                    st.caption(f"图谱里没有「{typed.strip()}」，下面显示的是「{center}」")
            depth = st.radio("展开几跳（越大节点越多，3 跳约 90 个节点）", [1, 2, 3], index=2, horizontal=True)
            cap, branch = {1: (40, 8), 2: (60, 7), 3: (95, 5)}[depth]
            data = neighborhood(store, center, depth=depth, cap=cap, branch=branch)
            components.html(render(data, height=520), height=540)
            st.caption(f"当前 {len(data['nodes'])} 个节点、{len(data['edges'])} 条关系（按权重取最相关邻居）。{_LEGEND}")

    text = st.chat_input("说一片林子的情况，例如：海拔 650 米的次生林，连通性 0.4，郁闭度 0.35…")
    if not text and st.session_state.get("draft"):
        text = st.session_state.pop("draft")
    if text:
        _handle(text)  # 先处理再渲染，界面里立刻能看到这轮结果，不需要 rerun

    for idx, item in enumerate(st.session_state["history"]):
        with st.chat_message(item["role"]):
            st.markdown(item["text"])
            if item.get("result"):
                store = _store()
                st.markdown("**🕸 本次诊断的知识图谱**")
                if store is None:
                    st.caption("证据库未加载，无法画图（纯规则模式）")
                else:
                    data = case_subgraph(store, item["result"])
                    st.caption(_LEGEND + "（真实关系均带箭头，虚线＝推断出来的诊断关系）")
                    components.html(render(data, height=540), height=560)
                    labels = {n["id"]: n["label"].replace("\n", " ") for n in data["nodes"]}
                    lines = [
                        f"{labels.get(e['from'], e['from'])} —{e['label']}→ {labels.get(e['to'], e['to'])}"
                        for e in data["edges"]
                    ]
                    with st.expander(f"关系明细（{len(lines)} 条，可对着图逐条讲）"):
                        st.markdown("\n".join(f"- {x}" for x in lines))
            if item.get("markdown"):
                with st.expander("看完整报告（含证据句、逐条条件表、审计信息）"):
                    st.markdown(item["markdown"])
                st.download_button(
                    "下载这份报告（Markdown）",
                    data=item["markdown"],
                    file_name="诊断报告.md",
                    mime="text/markdown",
                    key=f"dl_{idx}",
                )


if __name__ == "__main__":
    main()
