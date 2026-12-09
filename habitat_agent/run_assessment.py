"""决策线入口：一片林子的指标 -> 一份诊断决策报告。

用法（在 E:\\graph-rag-agent 下）：
    .venv\\Scripts\\python.exe -m habitat_agent.run_assessment --patch habitat_agent\\samples\\BW-01_低海拔次生林.json
    .venv\\Scripts\\python.exe -m habitat_agent.run_assessment --demo
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from habitat_agent import config
from habitat_agent.graph_evidence import fetch_measure_evidence, fetch_threats, graph_stats, rank_threats
from habitat_agent.report import collect_gaps, generate_markdown, write_reports
from habitat_agent.rules_engine import check_traps, diagnose, evaluate_measures


def assess(patch: dict, driver, rules: dict, out_dir: Path | None, tag: str = "") -> dict:
    t0 = time.time()

    diag = diagnose(patch, rules)
    traps = check_traps(patch, diag, rules)
    measures = evaluate_measures(patch, diag, rules, traps)

    threats_all = fetch_threats(driver)
    # 没诊断出退化就不排"主导威胁"，避免无病找因
    threats = rank_threats(threats_all, diag["degradation_names"], top=3) if diag["triggered"] else []

    evidence_map = {}
    for m in measures:
        if m["status"] == "不推荐":
            continue
        evidence_map[m["id"]] = fetch_measure_evidence(driver, m["aliases"])

    stats = graph_stats(driver)
    stats_text = (
        f"实体 {stats.get('__Entity__', 0)} 个 / 文本块 {stats.get('__Chunk__', 0)} 个 / 文献 {stats.get('__Document__', 0)} 篇"
        if stats.get("__Entity__")
        else "未连接图谱（纯规则模式）"
    )

    gaps = collect_gaps(patch, diag, measures, evidence_map, stats_text)

    meta = {
        "rules_version": rules["version"],
        "graph_stats_text": stats_text,
        "query_count": 1 + 1 + len(evidence_map),
        "elapsed": time.time() - t0,
        "gaps": gaps,
    }

    markdown = generate_markdown(patch, diag, traps, measures, threats, evidence_map, meta)

    payload = {
        "patch": patch,
        "elevation": diag["elevation"],
        "diagnosis": diag,
        "traps": traps,
        "threats": threats,
        "measures": measures,
        "evidence_map": evidence_map,
        "meta": meta,
    }

    files = {}
    if out_dir is not None:
        files = write_reports(patch, markdown, payload, out_dir, tag=tag)

    payload["files"] = files
    payload["markdown"] = markdown
    return payload


def _print_summary(result: dict) -> None:
    patch = result["patch"]
    diag = result["diagnosis"]
    print("\n" + "=" * 72)
    print(f"【{patch.get('patch_id')}】{patch.get('patch_name', '')}")
    print("-" * 72)
    print(f"海拔带：{diag['elevation']['label']}")
    if diag["triggered"]:
        print("诊断：" + "、".join(f"{t['name']}({t['severity']})" for t in diag["triggered"]))
    else:
        print("诊断：未触发退化判据")
    if result["traps"]:
        print("认知陷阱：" + "、".join(t["name"] for t in result["traps"]))
    print("-" * 72)
    for m in result["measures"]:
        icon = {"推荐": "OK  ", "需现场核实": "CHECK", "不推荐": "NO  "}[m["status"]]
        print(f"  [{icon}] {m['name']}")
    print("-" * 72)
    for f in result.get("files", {}).values():
        print(f"  已写出：{f}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="海南长臂猿生境修复 · 决策线")
    parser.add_argument("--patch", help="单个斑块指标 JSON 文件")
    parser.add_argument("--demo", action="store_true", help="跑 samples 里的全部样例")
    parser.add_argument("--ask", action="store_true", help="问答式录入（不懂 JSON 用这个）")
    parser.add_argument("--no-graph", action="store_true", help="不连图数据库，只用规则")
    parser.add_argument("--out", default=str(config.REPORTS_DIR), help="报告输出目录")
    args = parser.parse_args(argv)

    rules = config.load_rules()
    driver = None if args.no_graph else config.neo4j_driver()
    out_dir = Path(args.out)

    if args.ask:
        from habitat_agent.ask import interactive_patch
        patch = interactive_patch()
        result = assess(patch, driver, rules, out_dir, tag="问诊")
        _print_summary(result)
        if driver:
            driver.close()
        print("\n报告正文预览（前 40 行）：\n")
        print("\n".join(result["markdown"].splitlines()[:40]))
        return 0

    if args.demo:
        files = sorted(config.SAMPLES_DIR.glob("BW-*.json"))
        if not files:
            print("samples 目录里没有样例文件")
            return 1
        for f in files:
            patch = json.loads(f.read_text(encoding="utf-8"))
            result = assess(patch, driver, rules, out_dir, tag="demo")
            _print_summary(result)
        if driver:
            driver.close()
        print(f"\n全部完成，报告在：{out_dir}")
        return 0

    if not args.patch:
        parser.print_help()
        return 1

    path = Path(args.patch)
    if not path.exists():
        print(f"找不到文件：{path}")
        return 1
    patch = json.loads(path.read_text(encoding="utf-8"))
    result = assess(patch, driver, rules, out_dir)
    _print_summary(result)
    if driver:
        driver.close()
    print("\n报告正文预览（前 40 行）：\n")
    print("\n".join(result["markdown"].splitlines()[:40]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
