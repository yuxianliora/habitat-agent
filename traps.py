"""认知陷阱判据：把"本来不差、不该花钱"的判断写成可执行规则。

导师提的核心风险是：把本来优质的斑块判成退化，做完工程才发现白花钱。
这类错误在自由文本生成的报告里几乎抓不住，因为它读起来永远很合理。
所以这里不靠模型判断，靠对监测数值的固定比对，每条判据都必须指回具体字段和数值，
专家看报告时能一眼核对，也能直接改阈值。

判据分四类：
  TRAP-1 达标误判     各项指标本来都达标，却因为规则或图谱里有措施就上了工程
  TRAP-2 边缘冒进     只比阈值差一点，且其他指标健康，应当先复测再决策
  TRAP-3 生境错配     措施要求的海拔/降水条件与斑块不符，做了也活不了
  TRAP-4 无的放矢     措施针对的问题在这个斑块根本没有数据支持
  TRAP-5 高成本无收益 食源已经很充足还去补植，投入大、边际收益接近零
"""
from __future__ import annotations

import ontology
import rule_engine

MARGINAL_BAND = 0.10          # 与阈值相差 10% 以内算"边缘"
HEALTHY_FIG_DENSITY = 5.0     # 榕属密度到这个水平，补植基本没有增量
HEALTHY_CANOPY = 80.0         # 郁闭度到这个水平，结构已经很好

# 每条措施"什么时候才值得做"：字段、比较方向、门槛。
# 这些门槛是项目组经验值，写在代码里就是为了让专家能看见、能改、能争论。
MEASURE_PRECONDITION: dict[str, list[tuple[str, str, float]]] = {
    "食源植物补植": [("fig_density_per_ha", "<", 2.0)],
    "廊道建设": [("patch_isolation_km", ">", 3.0)],
    "封山育林": [("canopy_cover_pct", "<", 60.0)],
    "生境改造": [("canopy_cover_pct", "<", 60.0)],
    "限制放牧": [("human_disturbance_index", ">=", 0.5)],
    "巡护监测": [("human_disturbance_index", ">=", 0.3), ("road_distance_m", "<", 2000.0)],
}

ENGINEERING = {"食源植物补植", "廊道建设", "封山育林", "生境改造", "限制放牧"}


def _fmt(v) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def _threshold_map() -> dict[str, tuple[str, float]]:
    """从本体读出"指标 -> (方向, 阈值)"，避免在代码里再抄一遍数字。"""
    out: dict[str, tuple[str, float]] = {}
    for spec in ontology.PROBLEMS.values():
        out[spec["indicator"]] = (spec["op"], float(spec["threshold"]))
    return out


def _healthy_items(survey: dict) -> tuple[list[str], list[str]]:
    """把四项核心指标逐条判达标/不达标，返回 (达标说明, 不达标字段)。"""
    tm = _threshold_map()
    ok, bad = [], []
    for ind, (op, thr) in tm.items():
        v = survey.get(ind)
        if v is None:
            continue
        good = (v >= thr) if op == "<" else (v <= thr)
        text = f"{ind}={_fmt(v)}（{op}{_fmt(thr)}）"
        (ok if good else bad).append(text)
    return ok, bad


def scan(survey: dict, measures: list[dict], problems: list[dict]) -> list[dict]:
    """对一份监测记录 + 一份候选措施清单跑全部判据。

    measures 里每项至少要有 measure 字段。返回命中的陷阱清单，未命中的不返回。
    """
    alerts: list[dict] = []
    names = [m["measure"] for m in measures]
    eng = [n for n in names if n in ENGINEERING]
    ok_items, bad_items = _healthy_items(survey)

    # TRAP-1 达标误判
    if not bad_items and eng:
        alerts.append({
            "code": "TRAP-1", "title": "达标误判：各项指标已达标，仍安排了工程措施",
            "severity": "高",
            "evidence": "；".join(ok_items) + f"；待上工程：{'、'.join(eng)}",
            "action": "不做工程干预。保留巡护监测，把预算挪给真正退化的斑块。",
            "demote": eng,
        })

    # TRAP-2 边缘冒进
    if len(problems) == 1 and len(bad_items) == 1 and problems:
        p = problems[0]
        thr = float(p["threshold"])
        gap = abs(float(p["value"]) - thr) / thr if thr else 1.0
        if gap <= MARGINAL_BAND:
            alerts.append({
                "code": "TRAP-2", "title": "边缘冒进：只差一点，不宜立即上工程",
                "severity": "中",
                "evidence": f"{p['indicator']}={_fmt(p['value'])}，阈值 {p['op']} {_fmt(thr)}，"
                            f"相差 {gap * 100:.1f}%；其余指标：{'；'.join(ok_items) or '无'}",
                "action": "先追加一次复测（建议隔一个生长季），确认是趋势性退化还是年际波动，再决定是否动工。",
                "demote": [],
            })

    # TRAP-3 生境错配
    seen3: set[str] = set()
    for m in measures:
        if m["measure"] in seen3:
            continue
        seen3.add(m["measure"])
        verdict, note = rule_engine.suitability(m["measure"], survey)
        if verdict == "not_ok":
            alerts.append({
                "code": "TRAP-3", "title": f"生境错配：{m['measure']} 在该斑块不适宜",
                "severity": "高",
                "evidence": note,
                "action": "该措施在本斑块落地存活率低，不列入正式方案；改选与本地条件匹配的措施。",
                "demote": [m["measure"]],
            })

    # TRAP-4 无的放矢
    for name in names:
        pre = MEASURE_PRECONDITION.get(name)
        if not pre or name == "巡护监测":
            continue          # 巡护监测是兜底动作，任何斑块都值得做，不能降级
        hit_any = False
        detail = []
        for field, op, thr in pre:
            v = survey.get(field)
            if v is None:
                continue
            hit = (v < thr) if op == "<" else (v > thr if op == ">" else v >= thr)
            detail.append(f"{field}={_fmt(v)}，要求 {op}{_fmt(thr)}：{'满足' if hit else '不满足'}")
            hit_any = hit_any or hit
        if not hit_any:
            alerts.append({
                "code": "TRAP-4", "title": f"无的放矢：{name} 针对的问题在本斑块不存在",
                "severity": "中",
                "evidence": "；".join(detail),
                "action": "该措施缺少数据支撑，降为参考，不作为正式投入。",
                "demote": [name],
            })

    # TRAP-5 高成本无收益
    fig = survey.get("fig_density_per_ha")
    canopy = survey.get("canopy_cover_pct")
    if "食源植物补植" in names and fig is not None and float(fig) >= HEALTHY_FIG_DENSITY \
            and canopy is not None and float(canopy) >= HEALTHY_CANOPY:
        alerts.append({
            "code": "TRAP-5", "title": "高成本无收益：食源已充足仍安排补植",
            "severity": "中",
            "evidence": f"榕属密度={_fmt(fig)} 株每公顷（≥{_fmt(HEALTHY_FIG_DENSITY)}）、"
                        f"郁闭度={_fmt(canopy)}%（≥{_fmt(HEALTHY_CANOPY)}）",
            "action": "补植边际收益接近零。若要花钱，优先花在隔离度高、食源缺口明确的斑块。",
            "demote": ["食源植物补植"],
        })

    return alerts


def apply_to_measures(alerts: list[dict], formal: list[dict], reference: list[dict]) -> int:
    """把命中陷阱的正式措施降级成参考意见，原地修改两个列表，返回降级条数。

    只降不升：判据的作用是拦住花钱的冲动，不是替专家拍板该做什么。
    """
    demote_names: set[str] = set()
    for a in alerts:
        for n in a.get("demote", []):
            demote_names.add(n)
    moved = 0
    for m in list(formal):
        if m["measure"] in demote_names:
            hit = [a for a in alerts if m["measure"] in a.get("demote", [])]
            m.setdefault("fail_reasons", []).append(
                "认知陷阱判据：" + "；".join(f"{a['code']} {a['title']}" for a in hit))
            m["trap_codes"] = [a["code"] for a in hit]
            formal.remove(m)
            reference.append(m)
            moved += 1
    return moved
