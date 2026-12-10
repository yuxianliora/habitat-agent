"""自动验收脚本：逐条验证三道校验是否真的生效。

跑法：python tests.py
全部通过打印 ALL PASS 并返回 0，任何一条不过返回 1。
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import traceback

import config
import ask
import expert
import extract
import graph
import graph_view
import llm as llm_mod
import ontology
import pipeline
import report
import survey as survey_mod
import survey_nl
import verify

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=2)}"
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}\n      {detail}")


def _temp_store():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="habitat_test_"))
    return graph.SQLiteStore(str(tmp / "t.db"))


DEMO_TITLE = "测试用合成文献"
DEMO_TEXT = (config.DATA_DIR / "sample_doc.txt").read_text(encoding="utf-8")


def _prepare(store):
    """把演示文献登记成一个"人工上传"文献。"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="habitat_doc_"))
    p = tmp / "demo.txt"
    p.write_text(DEMO_TEXT, encoding="utf-8")
    return store.upsert_literature({
        "title": DEMO_TITLE, "source": "user_upload", "verify_status": "user_uploaded",
        "verify_reason": "测试用", "path": str(p), "file_hash": verify.file_sha256(p)})


# ------------------------------------------------------------------ 用例

def t_ontology_reject_fake_relation():
    ok, why = ontology.validate_claim({
        "s_name": "海南长臂猿", "s_type": "Species", "rel": "EATS",
        "o_name": "榕属", "o_type": "FoodPlant"})
    return (not ok), f"驳回原因：{why}"


def t_ontology_reject_wrong_domain():
    ok, why = ontology.validate_claim({
        "s_name": "低地雨林", "s_type": "HabitatPatch", "rel": "FEEDS_ON",
        "o_name": "榕属", "o_type": "FoodPlant"})
    return (not ok), f"驳回原因：{why}"


def t_ontology_accept_normal():
    ok, why = ontology.validate_claim({
        "s_name": "海南长臂猿", "s_type": "Species", "rel": "FEEDS_ON",
        "o_name": "榕属", "o_type": "FoodPlant"})
    return ok, f"通过：{why or '合法三元组'}"


def t_quote_must_exist():
    text = "封山育林有助于修复退化的山地雨林。"
    good, _, _ = verify.check_quote_in_chunk("封山育林有助于修复退化的山地雨林。", text)
    bad, _, _ = verify.check_quote_in_chunk("封山育林能彻底治好所有退化林地。", text)
    return (good and not bad), f"原文命中={good}，改写内容命中={bad}（应为 True/False）"


def t_weak_evidence_goes_L2():
    claim = {"s_name": "封山育林", "rel": "MITIGATES", "o_name": "放牧"}
    quote = "讨论：封山育林可能缓解放牧干扰。"
    conf, level = verify.score_claim(claim, quote, "discussion", llm_mod.get_llm())
    return level == "L2", f"分数 {conf}，等级 {level}（弱化词 -0.25、讨论段 -0.15）"


def t_strong_evidence_goes_L1():
    claim = {"s_name": "封山育林", "rel": "RESTORES", "o_name": "山地雨林"}
    quote = "封山育林有助于修复退化的山地雨林。"
    conf, level = verify.score_claim(claim, quote, "body", llm_mod.get_llm())
    return level == "L1", f"分数 {conf}，等级 {level}"


def t_no_title_is_hallucinated():
    r = verify.verify_literature({"title": "", "doi": "", "year": 0})
    return r["status"] == "hallucinated", f"判定：{r['status']}"


def t_short_file_rejected():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="habitat_short_"))
    p = tmp / "short.txt"
    p.write_text("太短。", encoding="utf-8")
    r = verify.verify_uploaded_file(p)
    return r["status"] == "invalid", f"判定：{r['status']}，原因：{r['reason']}"


def t_pipeline_full():
    store = _temp_store()
    doc_id = _prepare(store)
    res = pipeline.run_pipeline([doc_id], run_id="test_run", store=store, llm=llm_mod.get_llm())
    st = store.stats()
    ok = (st["claim"] > 0 and st["edge"] > 0)
    return ok, (f"抽取 {st['claim']} 条证据，强证据 {st['claim_L1']} 条，"
                f"冲突 {st['claim_conflict']} 条，写入关系边 {st['edge']} 条。"
                "注：霸王岭与白沙是上下级行政区，按层级归并后不再计为冲突")


def t_checkpoint_resume():
    store = _temp_store()
    doc_id = _prepare(store)
    first = pipeline.run_pipeline([doc_id], run_id="resume_run", store=store, llm=llm_mod.get_llm())
    before = store.stats()["claim"]
    second = pipeline.run_pipeline([doc_id], run_id="resume_run", store=store, llm=llm_mod.get_llm())
    after = store.stats()["claim"]
    logs = [x for x in store.list_logs("resume_run") if x["status"] == "skipped"]
    ok = (before == after and len(second["summary"]) == 0 and len(logs) >= 7)
    return ok, f"首次抽取 {first['summary']}，续跑新增阶段 {len(second['summary'])}，证据数 {before}->{after}，跳过 {len(logs)} 步"


def _seed_claim(store, run_id, obj, o_type="Location", conf=1.0, level="L1"):
    return store.add_claim({
        "doc_id": _prepare(store), "chunk_id": "C1", "page": 1, "run_id": run_id,
        "s_name": "海南长臂猿", "s_type": "Species", "rel": "DISTRIBUTED_IN",
        "o_name": obj, "o_type": o_type,
        "quote": f"海南长臂猿分布于{obj}。", "confidence": conf,
        "evidence_level": level, "review_status": "pending"})


def t_conflict_blocks_commit():
    """同级且互不包含的两个地点仍然是冲突，且不许入库。"""
    store = _temp_store()
    run_id = "conflict_run2"
    _seed_claim(store, run_id, "霸王岭")
    _seed_claim(store, run_id, "东方")
    pipeline._stage_conflict({"store": store, "run_id": run_id})
    pipeline._stage_commit({"store": store, "run_id": run_id})
    dist = [c for c in store.list_claims() if c["rel"] == "DISTRIBUTED_IN"]
    edges = store.list_edges(rel="DISTRIBUTED_IN", s_name="海南长臂猿")
    ok = (len(dist) == 2 and all(c["review_status"] == "conflict" for c in dist) and not edges)
    return ok, f"两条断言状态：{[c['review_status'] for c in dist]}，知识层边数 {len(edges)}（应为 0）"


def t_hierarchy_merges_ancestor():
    """上下级行政区不再算冲突：只留最细一级，上级证据并进同一条边。"""
    store = _temp_store()
    run_id = "hier_run"
    _seed_claim(store, run_id, "霸王岭")
    _seed_claim(store, run_id, "海南热带雨林国家公园")
    _seed_claim(store, run_id, "白沙")
    pipeline._stage_conflict({"store": store, "run_id": run_id})
    pipeline._stage_commit({"store": store, "run_id": run_id})
    edges = store.list_edges(rel="DISTRIBUTED_IN", s_name="海南长臂猿")
    st = store.stats()
    ok = (len(edges) == 1 and edges[0]["o_name"] == "霸王岭"
          and len(edges[0]["claim_ids"]) == 3 and st["claim_conflict"] == 0)
    return ok, (f"关系边 {len(edges)} 条，宾语 {[e['o_name'] for e in edges]}，"
                f"边上证据 {len(edges[0]['claim_ids']) if edges else 0} 条，冲突 {st['claim_conflict']} 条")


def t_conflict_respects_dimension():
    """行政区与生境类型是两个维度，不互相判冲突。"""
    store = _temp_store()
    run_id = "dim_run"
    _seed_claim(store, run_id, "霸王岭")
    _seed_claim(store, run_id, "山地雨林", o_type="HabitatPatch", conf=0.55, level="L2")
    pipeline._stage_conflict({"store": store, "run_id": run_id})
    st = store.stats()
    return st["claim_conflict"] == 0, f"跨维度取值，冲突数 {st['claim_conflict']}（应为 0）"


def t_english_weak_words():
    """英文弱化表述必须被识别，且只按整词匹配。

    这里用固定返回 entail 的判别器，只考弱化词这一条规则。
    mock 的蕴含判别按字面词匹配，看不懂"中文断言 vs 英文原文"，
    让它参与会把规则分混在一起，测不出弱化词到底有没有生效。
    """
    class _Entail:
        def judge_nli(self, premise, hypothesis):
            return "entail"

    claim = {"s_name": "食源植物补植", "rel": "REQUIRES", "o_name": "榕属"}
    q1 = "introducing native species can promote key food plant growth"
    q2 = "this likely represents the minimum home range size"
    q3 = "the groups occupied tropical montane rainforests"
    c1, l1 = verify.score_claim(claim, q1, "discussion", _Entail())
    c2, l2 = verify.score_claim(claim, q2, "discussion", _Entail())
    c3, l3 = verify.score_claim(claim, q3, "body", _Entail())
    hits = verify.weak_word_hits(q1 + " " + q2)
    ok = (l1 == "L2" and l2 == "L2" and l3 == "L1"
          and "can promote" in hits and "likely" in hits)
    return ok, (f"can promote -> {c1}/{l1}；likely -> {c2}/{l2}；"
                f"无弱化词 -> {c3}/{l3}；命中词 {hits}")


def t_duplicate_literature_detected():
    """同一个文件再传一次，必须能按文件指纹认出来。"""
    store = _temp_store()
    doc_id = _prepare(store)
    lit = store.get_literature(doc_id)
    by_hash = store.find_literature(file_hash=lit["file_hash"])
    by_title = store.find_literature(title=DEMO_TITLE)
    by_doi = store.find_literature(doi="10.1111/1749-4877.12684")
    ok = (by_hash and by_hash["doc_id"] == doc_id
          and by_title and by_title["doc_id"] == doc_id and by_doi is None)
    return ok, f"按指纹找到={bool(by_hash)}，按标题找到={bool(by_title)}，按不存在的 DOI 找到={bool(by_doi)}"


def t_pipeline_skips_processed_doc():
    """已抽过的文献再跑一次，默认跳过；强制重抽也不会把同一条证据复制成两份。

    证据编号由"文献 + 段落 + 主语 + 关系 + 宾语"算出来，同一个事实永远是同一个编号，
    重抽只会更新运行编号，不会覆盖已经打好的分数，也不会新增一行。
    """
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="dup_run", store=store, llm=llm_mod.get_llm())
    before = store.stats()["claim"]
    second = pipeline.run_pipeline([doc_id], store=store, llm=llm_mod.get_llm())
    after_skip = store.stats()["claim"]
    third = pipeline.run_pipeline([doc_id], store=store, llm=llm_mod.get_llm(), force=True)
    after_force = store.stats()["claim"]
    ok = (len(second["skipped_docs"]) == 1 and not second["summary"]
          and before == after_skip and after_force == after_skip
          and third["summary"].get("EXTRACT", 0) > 0)
    return ok, (f"首次 {before} 条；重复跑跳过 {len(second['skipped_docs'])} 篇、证据 {after_skip} 条（不变）；"
                f"强制重抽后 {after_force} 条（仍不重复）")


def t_nl_rule_parse():
    """大白话描述必须能整理成和 CSV 一样的字段，并过同一套校验。"""
    text = ("霸王岭这块地面积110公顷，郁闭度45%，海拔950米，坡度18度，隔离度3.4公里，"
            "榕属每公顷2.6株，有4群长臂猿，距道路600米，干扰指数0.8，年降雨2400毫米。")
    row, notes, method = survey_nl.parse_free_text(text)
    cleaned, errs = survey_nl.confirm_row(row)
    ok = (cleaned is not None and not errs
          and cleaned["canopy_cover_pct"] == 45.0 and cleaned["elevation_m"] == 950.0
          and cleaned["fig_density_per_ha"] == 2.6 and cleaned["group_count"] == 4.0
          and cleaned["human_disturbance_index"] == 0.8)
    return ok, (f"解析方式 {method}；校验错误 {errs}；"
                f"郁闭度 {row.get('canopy_cover_pct')}，海拔 {row.get('elevation_m')}，"
                f"隔离度 {row.get('patch_isolation_km')}")


def t_nl_missing_fields_flagged():
    """只说一句"郁闭度45"时，缺的必填项必须被点出来，不能直接出报告。"""
    row, notes, method = survey_nl.parse_free_text("郁闭度45%")
    cleaned, errs = survey_nl.confirm_row(row)
    ok = cleaned is None and len(errs) >= 5 and any("缺" in n for n in notes)
    return ok, f"提示 {len(notes)} 条，校验报错 {len(errs)} 条（缺项不许出报告）"


def t_expert_reject_changes_report():
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="reject_run", store=store, llm=llm_mod.get_llm())
    surveys, _ = survey_mod.load_survey_csv(config.DATA_DIR / "sample_survey.csv")
    target = surveys[0]
    before = report.assemble(store, target, llm_mod.get_llm(), "reject_run")
    has_before = any(m["measure"] == "廊道建设" for m in before["formal"])

    claims = [c for c in store.list_claims() if c["s_name"] == "廊道建设"
              and c["review_status"] == "expert_approved"]
    for c in claims:
        store.set_claim_status(c["claim_id"], "expert_rejected", "测试驳回")
    pipeline.rebuild_edges(store)
    after = report.assemble(store, target, llm_mod.get_llm(), "reject_run")
    has_after = any(m["measure"] == "廊道建设" for m in after["formal"])
    ok = has_before and not has_after
    return ok, f"驳回前正式含廊道建设={has_before}，驳回后={has_after}，剩余边 {len(store.list_edges())}"


def t_survey_field_validation():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="habitat_csv_"))
    good = tmp / "good.csv"
    good.write_text((config.DATA_DIR / "sample_survey.csv").read_text(encoding="utf-8"),
                    encoding="utf-8")
    header = good.read_text(encoding="utf-8").splitlines()[0]

    bad_value = tmp / "bad_value.csv"
    bad_value.write_text(header + "\nBAD-1,2026-01-01,霸王岭,100,120,700,10,2.0,,3,5,20,0.3,1500\n",
                         encoding="utf-8")     # 郁闭度 120 越界 + 榕属密度缺失

    bad_header = tmp / "bad_header.csv"
    bad_header.write_text("patch_id,survey_date,canopy_cover_pct\nX-1,2026-01-01,120\n",
                          encoding="utf-8")     # 缺必填列

    s1, e1 = survey_mod.load_survey_csv(bad_value)
    s2, e2 = survey_mod.load_survey_csv(bad_header)
    s3, e3 = survey_mod.load_survey_csv(good)
    ok = (not s1 and len(e1) >= 2 and not s2 and len(e2) >= 1 and len(s3) == 3 and not e3)
    return ok, (f"越界+缺字段：采纳 {len(s1)} 行/报错 {len(e1)} 条；"
                f"缺列：采纳 {len(s2)} 行/报错 {len(e2)} 条；正常文件采纳 {len(s3)} 行")


def t_suitability_gate():
    tmp = _temp_store()
    surveys, _ = survey_mod.load_survey_csv(config.DATA_DIR / "sample_survey.csv")
    verdict, note = "ok", ""
    for s in surveys:
        if s["patch_id"] == "BWL-03":
            verdict, note = __import__("rule_engine").suitability("封山育林", s)
    return verdict == "not_ok", f"BWL-03 判定 {verdict}：{note}"


def t_ignore_after_reject():
    """被驳回的证据不能重新进入知识层。"""
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="ig_run", store=store, llm=llm_mod.get_llm())
    claim = next(c for c in store.list_claims() if c["s_name"] == "食源植物补植")
    store.set_claim_status(claim["claim_id"], "expert_rejected", "手动驳回")
    pipeline.rebuild_edges(store)
    left = [c for c in store.list_claims(status="expert_approved") if c["claim_id"] == claim["claim_id"]]
    return not left, f"驳回后仍在 approved 列表的条数 {len(left)}"


def t_split_one_paragraph_one_chunk():
    chunks = extract.split_into_chunks("d1", DEMO_TEXT)
    pages = [c["page"] for c in chunks]
    ok = len(chunks) > 5 and pages == list(range(1, len(chunks) + 1))
    return ok, f"切出 {len(chunks)} 块，页码 {pages[:6]}..."

def t_traps_healthy_patch_no_dig():
    """本来达标的斑块，专家提了工程方案，必须被判据拦下。"""
    import traps
    s = {"patch_id": "T-OK", "canopy_cover_pct": 88.0, "fig_density_per_ha": 6.5,
         "patch_isolation_km": 1.0, "human_disturbance_index": 0.2,
         "elevation_m": 950.0, "annual_rain_mm": 2100.0, "group_count": 6.0}
    alerts = traps.scan(s, [{"measure": "封山育林"}, {"measure": "食源植物补植"}], [])
    codes = {a["code"] for a in alerts}
    return {"TRAP-1", "TRAP-4"} <= codes, f"命中 {sorted(codes)}"


def t_traps_marginal_delay():
    """只差 2% 就到阈值，且其他指标健康，应当先复测。"""
    import traps
    s = {"patch_id": "T-EDGE", "canopy_cover_pct": 58.0, "fig_density_per_ha": 3.2,
         "patch_isolation_km": 1.5, "human_disturbance_index": 0.3,
         "elevation_m": 800.0, "annual_rain_mm": 2000.0, "group_count": 4.0}
    probs = [{"code": "canopy_deficit", "label": "郁闭度不足",
              "indicator": "canopy_cover_pct", "value": 58.0, "threshold": 60.0, "op": "<"}]
    alerts = traps.scan(s, [{"measure": "封山育林"}], probs)
    return any(a["code"] == "TRAP-2" for a in alerts), f"命中 {[a['code'] for a in alerts]}"


def t_traps_demote_formal():
    """命中判据的正式措施必须真的被移出正式清单。"""
    import traps
    formal = [{"measure": "封山育林"}, {"measure": "巡护监测"}]
    reference = []
    alerts = [{"code": "TRAP-1", "title": "x", "demote": ["封山育林", "巡护监测"]}]
    moved = traps.apply_to_measures(alerts, formal, reference)
    return moved == 2 and not formal, f"降级 {moved} 条，剩余正式 {len(formal)} 条"

# ------------------------------------------------------------------ 主程序

def t_expert_override() -> tuple[bool, str]:
    """专家改值：改完自动采纳、留痕有旧值新值、理由必填。"""
    store = _temp_store()
    doc = store.upsert_literature({"title": DEMO_TITLE, "path": "", "verify_status": "verified",
                                   "source": "synthetic"})
    cid = store.add_claim({"claim_id": "CLM-OVR", "doc_id": doc, "chunk_id": "C1", "page": 1,
                           "s_name": "海南长臂猿",
                           "s_type": "Species", "rel": "DISTRIBUTED_IN", "o_name": "尖峰岭",
                           "o_type": "Mountain", "quote": "海南长臂猿栖息于尖峰岭。",
                           "confidence": 0.9, "evidence_level": "L1", "review_status": "pending"})
    try:
        expert.override_claim(store, cid, obj="霸王岭", reason="")
        blank_rejected = False
    except ValueError:
        blank_rejected = True
    expert.override_claim(store, cid, obj="霸王岭", reason="分布记录以霸王岭为准")
    c = store.get_claim(cid)
    edits = store.list_expert_edits()
    ok = (blank_rejected and c["o_name"] == "霸王岭"
          and c["review_status"] == "expert_approved"
          and any(e["action"] == "override" and "尖峰岭" in (e["old_value"] or "") for e in edits))
    return ok, (f"无理由被拒={blank_rejected}，改后宾语={c['o_name']}，"
                f"状态={c['review_status']}，留痕 {len(edits)} 条")


def t_numeric_ranges() -> tuple[bool, str]:
    """数值区间：覆盖 / 部分重叠 / 真矛盾 / 非数值 四种判定要分开。"""
    contained = expert.compare_ranges("800-1200 m", "900-1100")["verdict"]
    overlap = expert.compare_ranges("800-1200 m", "1100-1500")["verdict"]
    disjoint = expert.compare_ranges("800-1200 m", "1500-1800")["verdict"]
    unknown = expert.compare_ranges("霸王岭", "1650")["verdict"]
    ok = (contained == "contained" and overlap == "overlapping"
          and disjoint == "disjoint" and unknown == "unknown")
    return ok, f"{contained} / {overlap} / {disjoint} / {unknown}"

def t_ask_retrieval():
    """图谱问答：问"分布在哪"，要能认出实体、捞到分布证据、并画出用到的子图。"""
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="ask_run", store=store, llm=llm_mod.get_llm())
    ret = ask.retrieve(store, "海南长臂猿分布在哪些地方？")
    facts = ret["facts"]
    nodes = (ret["sub"].get("stats") or {}).get("nodes", 0)
    ok = ("海南长臂猿" in ret["seeds"] and len(facts) >= 2
          and any(f["rel"] == "DISTRIBUTED_IN" for f in facts) and nodes >= 3)
    return ok, f"命中实体 {ret['seeds']}；事实 {len(facts)} 条；子图 {nodes} 个点"


def t_ask_refuses_offtopic():
    """问图谱不认识的领域，必须明说没有，不许拿图谱里别的东西凑答案。"""
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="ask_run2", store=store, llm=llm_mod.get_llm())
    r = ask.answer(store, "今天海口天气怎么样", llm_mod.get_llm())
    ok = r["mode"] == "empty" and not r["facts"]
    return ok, f"模式 {r['mode']}，事实 {len(r['facts'])} 条"


def t_graph_includes_pending():
    """知识图谱要连待审证据一起画（灰虚线），并全部算出坐标，不能漏点。"""
    store = _temp_store()
    doc_id = _prepare(store)
    pipeline.run_pipeline([doc_id], run_id="graph_run", store=store, llm=llm_mod.get_llm())
    full = graph_view.build_payload(store, include_pending=True)
    only = graph_view.build_payload(store, include_pending=False)
    diff = full["stats"]["edges"] - only["stats"]["edges"]
    ok = (diff == full["stats"]["pending"]
          and all(isinstance(n.get("x"), float) and isinstance(n.get("y"), float)
                  for n in full["nodes"]))
    return ok, (f"含待审 {full['stats']['edges']} 条（待审 {full['stats']['pending']}），"
                f"只画已采信 {only['stats']['edges']} 条")


def t_title_zh_kept():
    """中文标题：能单独改写，且后续 upsert 不会把它清空。"""
    store = _temp_store()
    doc_id = store.upsert_literature({"title": "Effects of ecological factors on food plants",
                                      "source": "auto_search", "verify_status": "verified"})
    store.set_title_zh(doc_id, "生态因子对食源植物的影响")
    first = store.get_literature(doc_id).get("title_zh")
    # 再登记一次（模拟重新检索命中同一条），没有带中文名，旧中文名必须还在
    store.upsert_literature({"doc_id": doc_id, "title": "Effects of ecological factors on food plants",
                             "source": "auto_search", "verify_status": "verified"})
    second = store.get_literature(doc_id).get("title_zh")
    ok = first == "生态因子对食源植物的影响" and second == first
    return ok, f"写入后={first}　重登记后={second}"


def t_upload_duplicate_fuzzy():
    """人工上传查重：同一篇换了文件名再传，靠标题相似度也要认出来。"""
    store = _temp_store()
    real_title = "Habitat restoration is the greatest challenge for population recovery of Hainan gibbons"
    doc = store.upsert_literature({"title": real_title, "source": "user_upload",
                                   "verify_status": "user_uploaded", "path": "x"})
    # 换文件名、内容略改（哈希不同），标题基本一致
    text = real_title + "\n\n" + DEMO_TEXT
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="habitat_dup_")) / "另一个文件名.txt"
    tmp.write_text(text, encoding="utf-8")
    guess = verify.guess_title(text)
    by_hash = store.find_literature(file_hash=verify.file_sha256(tmp))
    hit = store.find_literature_fuzzy(guess)
    ok = by_hash is None and hit is not None and hit["doc_id"] == doc
    return ok, f"按哈希={bool(by_hash)}　猜出的标题={guess[:40]}　按标题相似={bool(hit)}"


CASES = [
    ("本体：拒绝不存在的关系", t_ontology_reject_fake_relation),    ("本体：拒绝定义域不符", t_ontology_reject_wrong_domain),
    ("本体：放行合法三元组", t_ontology_accept_normal),
    ("第二道：引文必须能在原文定位", t_quote_must_exist),
    ("第二道：弱化表述降到 L2", t_weak_evidence_goes_L2),
    ("第二道：明确表述升到 L1", t_strong_evidence_goes_L1),
    ("第一道：无标题判为编造", t_no_title_is_hallucinated),
    ("第一道：过短文件判为不可用", t_short_file_rejected),
    ("流水线：抽取-校验-入库", t_pipeline_full),
    ("流水线：断点续跑不重复", t_checkpoint_resume),
    ("流水线：冲突阻断入库", t_conflict_blocks_commit),
    ("层级：上下级行政区归并", t_hierarchy_merges_ancestor),
    ("层级：不同维度不判冲突", t_conflict_respects_dimension),
    ("第二道：英文弱化词识别", t_english_weak_words),
    ("重复：同一文件按指纹识别", t_duplicate_literature_detected),
    ("重复：已抽文献默认跳过", t_pipeline_skips_processed_doc),
    ("自然语言：大白话转监测字段", t_nl_rule_parse),
    ("自然语言：缺必填项不许出报告", t_nl_missing_fields_flagged),
    ("流水线：专家驳回改变报告", t_expert_reject_changes_report),
    ("第三道：适宜性拦截", t_suitability_gate),
    ("监测数据：字段校验", t_survey_field_validation),
    ("证据：驳回后不可回魂", t_ignore_after_reject),
    ("分块：一段一块且页码连续", t_split_one_paragraph_one_chunk),
    ("判据：达标斑块不该上工程", t_traps_healthy_patch_no_dig),
    ("判据：边缘指标先复测", t_traps_marginal_delay),
    ("判据：命中即移出正式措施", t_traps_demote_formal),
    ("专家干预：改值并留痕", t_expert_override),
    ("专家干预：数值区间三态判定", t_numeric_ranges),
    ("图谱问答：认出实体并给出依据", t_ask_retrieval),
    ("图谱问答：无关问题不硬答", t_ask_refuses_offtopic),
    ("知识图谱：待审证据也上图", t_graph_includes_pending),
    ("文献：中文标题不被覆盖", t_title_zh_kept),
    ("文献：换名再传也能认出重复", t_upload_duplicate_fuzzy),
]

if __name__ == "__main__":
    for name, fn in CASES:
        check(name, fn)
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n共 {len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)} 项，失败 {len(failed)} 项")
    if failed:
        for name, _, detail in failed:
            print(f"  失败：{name} -> {detail}")
        sys.exit(1)
    print("ALL PASS")
