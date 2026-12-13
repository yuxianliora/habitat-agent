r"""冒烟测试：不开浏览器，直接验证核心逻辑和页面能否跑起来。

跑法：
    $env:PYTHONPATH='E:\pylibs'
    python v2\smoke_test.py
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import config, decide, gate, report   # noqa: E402
from core.schema import EvidenceCard, compute_grade, validate_card   # noqa: E402
from core.store import get_store                # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + name + (f"｜{detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def test_schema() -> None:
    card = EvidenceCard(doc_id="d", quote="这是一句足够长的原话用于测试。",
                        subject="海南长臂猿", measure="猿食植物补植",
                        outcome="食源植物相对多度", site="斧头岭",
                        source_type="journal", title="测试", year=2024,
                        confidence_label="已证实", identity_status="verified",
                        availability="fulltext", has_control=True,
                        sample_size=30, years=2, effect_value="1%→3%")
    ok, errs = validate_card(card)
    check("合法卡通过校验", ok, str(errs))
    bad = EvidenceCard(quote="短")
    ok2, errs2 = validate_card(bad)
    check("缺字段被拒", not ok2 and len(errs2) >= 5, f"{len(errs2)} 个错误")

    card.migration_level = 0
    grade, reasons = compute_grade(card)
    check("全条件满足给高", grade == "高", f"{grade}｜{'；'.join(reasons)}")
    card.availability = "abstract"
    grade2, _ = compute_grade(card)
    check("只有摘要最高给低", grade2 == "低", grade2)


def test_gate() -> None:
    card = EvidenceCard(subject="海南长臂猿", measure="猿食植物补植",
                        outcome="食源植物相对多度", site="斧头岭",
                        availability="fulltext", has_control=True,
                        sample_size=30, years=2, effect_value="1%→3%")
    patch = {"uid": "patch:BWL-01", "name": "斧头岭", "forest_type": "低地雨林"}
    g3 = gate.gate3_applicability(card, patch)
    check("同斑块迁移距离为 0", g3["migration_level"] == 0, str(g3["migration_level"]))
    check("PECO 三项都对上", g3["peco_subject_ok"] and g3["peco_measure_ok"] and g3["peco_outcome_ok"])

    other = {"uid": "patch:BWL-02", "name": "东崩岭", "forest_type": "山地雨林"}
    card2 = EvidenceCard(subject="菲氏叶猴", measure="猿食植物补植",
                         outcome="食源植物相对多度", site="云南")
    g3b = gate.gate3_applicability(card2, other)
    check("其他物种不算可用", not g3b["usable"], str(g3b["migration_level"]))

    g2 = gate.gate2_evidence("不存在的句子内容", "原文里没有这句话")
    check("原话找不到直接退回", g2["passed"] is False)


def test_decide() -> None:
    rows = decide.load_survey()
    row = next(r for r in rows if r["patch_id"] == "BWL-01")
    problems = decide.diagnose(row)
    check("BWL-01 判出 6 个问题", len(problems) == 6, str([p["name"] for p in problems]))
    row2 = next(r for r in rows if r["patch_id"] == "BWL-02")
    check("BWL-02 无问题", len(decide.diagnose(row2)) == 0)


def test_store_and_report() -> None:
    store = get_store()
    cov = store.coverage()
    check("覆盖统计有本地证据", cov["local"] >= 1, str(cov))
    patch = store.get_patch("patch:BWL-01")
    row = next(r for r in decide.load_survey() if r["patch_id"] == "BWL-01")
    problems = decide.diagnose(row)
    items = decide.build_items(store, patch, problems)
    md = report.render(patch, row, problems, items, cov, decide.gaps_of(items), "smoke",
                       doc_stats={"total": 4, "fulltext": 1, "abstract": 3, "record": 0})
    for kw in ("PECO", "适用条件", "效果量", "见效时间", "成本", "风险", "把握度", "反证", "缺口清单"):
        check(f"报告含“{kw}”", kw in md)
    store.close()


def test_app() -> None:
    try:
        from streamlit.testing.v1 import AppTest
    except Exception as e:
        check("Streamlit AppTest 可用", False, str(e))
        return
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.run()
    check("页面首次渲染无异常", not at.exception, str(at.exception))
    if at.button:
        at.button[0].click().run()
        check("点“生成修复方案”无异常", not at.exception, str(at.exception))
        check("页面出现结论区", any("结论" in str(x.value) for x in at.header))


if __name__ == "__main__":
    print(config.describe())
    for fn in (test_schema, test_gate, test_decide, test_store_and_report, test_app):
        print(f"\n== {fn.__name__} ==")
        try:
            fn()
        except Exception as e:
            check(fn.__name__ + " 抛异常", False, repr(e))
    print("\n结果：" + ("全部通过" if not FAILS else f"{len(FAILS)} 项失败：{FAILS}"))
    sys.exit(1 if FAILS else 0)
