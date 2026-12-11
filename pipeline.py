"""八步流水线。三道校验是这条线上的三个硬闸门，不通过就停在这一步，不往下走。

INGEST -> LIT_VERIFY -> EXTRACT -> ONTOLOGY_CHECK -> TRIPLE_VERIFY
       -> CONFLICT_CHECK -> COMMIT -> REPORT_CHECK

每一步都把结果写进运行日志，并落一个 checkpoint。中途中断后重跑，
已完成的步骤会跳过，不会重复烧模型费用，也不会重复写入。
"""
from __future__ import annotations

import argparse
import pathlib
import time
import uuid

import config
import extract
import graph
import llm as llm_mod
import ontology
import report
import survey as survey_mod
import verify

STAGES = ["INGEST", "LIT_VERIFY", "EXTRACT", "ONTOLOGY_CHECK",
          "TRIPLE_VERIFY", "CONFLICT_CHECK", "COMMIT", "REPORT_CHECK"]

STAGE_ZH = {
    "INGEST": "读正文、切段落",
    "LIT_VERIFY": "核对文献真伪",
    "EXTRACT": "抽取「谁—关系—谁」",
    "ONTOLOGY_CHECK": "按本体白名单核对",
    "TRIPLE_VERIFY": "逐条回原文核查并打分",
    "CONFLICT_CHECK": "查说法矛盾",
    "COMMIT": "写进知识层",
}

QUALIFIED = {"verified", "user_uploaded"}


def _short(s, n: int = 36) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[:n] + "…"


def _say(ctx: dict, msg: str) -> None:
    """往界面那口“直播窗”里写一行。没有回调就什么也不做。"""
    cb = ctx.get("log")
    if cb:
        try:
            cb(msg)
        except Exception:  # noqa: BLE001  界面挂了不能拖垮流水线
            pass


_SEC_ZH = {"abstract": "摘要", "introduction": "引言", "intro": "引言",
           "methods": "方法", "method": "方法", "results": "结果",
           "discussion": "讨论", "conclusion": "结论", "body": "正文"}


def _sec(s) -> str:
    s = (s or "body").strip().lower()
    return _SEC_ZH.get(s, s)


def _paper(ctx: dict, doc_id: str, cache: dict) -> str:
    """这篇文献叫什么。缓存一下，别每条证据都去查一次库。"""
    if doc_id not in cache:
        lit = ctx["store"].get_literature(doc_id) or {}
        cache[doc_id] = _short(lit.get("title") or doc_id, 22)
    return cache[doc_id]


class PipelineCancelled(Exception):
    """用户点了“立即停止”。抛出来一路冲到 run_pipeline，把已经干的活留住。"""


def _check_stop(ctx: dict) -> None:
    f = ctx.get("should_stop")
    if f and f():
        raise PipelineCancelled("用户手动停止")


def new_run_id() -> str:
    return time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:4]


# ------------------------------------------------------------------ 各阶段

def _stage_ingest(ctx: dict) -> tuple[str, int]:
    """把文献正文切块入库。已有块就跳过，避免重复。"""
    store, count = ctx["store"], 0
    for doc_id in ctx["doc_ids"]:
        _check_stop(ctx)
        lit0 = store.get_literature(doc_id) or {}
        name = _short(lit0.get("title") or doc_id)
        if store.list_chunks(doc_id):
            _say(ctx, f"《{name}》：之前已经切过块，这一步跳过")
            continue
        lit = lit0
        path = lit.get("path")
        if not path:
            _say(ctx, f"《{name}》：没有正文文件（只有题录），跳过")
            continue
        try:
            text = verify.read_document_text(path)
        except Exception as e:
            store.log_stage(ctx["run_id"], "INGEST", "failed", f"{doc_id} 读取失败：{e}")
            _say(ctx, f"《{name}》：正文读不出来（{type(e).__name__}），跳过")
            continue
        made = 0
        for chunk in extract.split_into_chunks(doc_id, text):
            store.add_chunk(chunk)
            made += 1
        count += made
        _say(ctx, f"《{name}》：正文 {len(text)} 字 → 切成 {made} 块"
                  f"（文件 {pathlib.Path(path).name}），可以拿去抽了")
    return "ok", count


def _stage_lit_verify(ctx: dict) -> tuple[str, int]:
    """第一道校验：文献是否真实存在。网络失败单独归类，不退化成"编造"。"""
    store, count = ctx["store"], 0
    for doc_id in ctx["doc_ids"]:
        _check_stop(ctx)
        lit = store.get_literature(doc_id)
        if not lit:
            continue
        name = _short(lit.get("title") or doc_id)
        if lit.get("verify_status") in QUALIFIED:
            _say(ctx, f"《{name}》：已经是 {lit.get('verify_status')}，不用再核")
            continue
        result = verify.verify_literature({
            "title": lit.get("title"), "doi": lit.get("doi"), "year": lit.get("year")})
        store.upsert_literature({
            **lit, "verify_status": result["status"],
            "verify_reason": result.get("reason"),
            "title_sim": result.get("title_sim")})
        if result["status"] == "network_failed":
            store.log_stage(ctx["run_id"], "LIT_VERIFY", "warn",
                            f"{lit.get('title')} 网络不可达，请稍后重试或手工上传")
        _say(ctx, f"《{name}》：判定 {result['status']} —— {_short(result.get('reason') or '', 60)}")
        count += 1
    return "ok", count


def _stage_extract(ctx: dict) -> tuple[str, int]:
    """抽取候选三元组，全部先写进证据层，一条都不直接进知识层。"""
    store, llm, count = ctx["store"], ctx["llm"], 0
    cache: dict = {}
    for n_doc, doc_id in enumerate(ctx["doc_ids"], 1):
        _check_stop(ctx)
        lit = store.get_literature(doc_id) or {}
        name = _short(lit.get("title") or doc_id)
        if lit.get("verify_status") not in QUALIFIED:
            _say(ctx, f"《{name}》：没通过文献校验（{lit.get('verify_status')}），不抽")
            continue
        chunks = store.list_chunks(doc_id)
        _say(ctx, f"开始抽第 {n_doc}/{len(ctx['doc_ids'])} 篇《{name}》，共 {len(chunks)} 块，"
                  f"每块调一次模型")
        got_doc = 0
        for i, chunk in enumerate(chunks, 1):
            _check_stop(ctx)
            where = f"{_sec(chunk.get('section'))}·第{i}/{len(chunks)}块·p{chunk.get('page') or '?'}"
            got = 0
            for t in extract.extract_from_chunk(chunk, llm, ctx["run_id"]):
                store.add_claim(t)
                got += 1
                head = f"{t['s_name']} —{t['rel']}→ {t['o_name']}"
                if t.get("review_status") == "expert_rejected":
                    _say(ctx, f"　✗ {head}｜《{name}》{where}｜引文在原文里找不到，丢弃")
                else:
                    _say(ctx, f"　✓ {head}｜《{name}》{where}"
                              f"｜原文“{_short(t.get('quote'), 48)}”")
            count += got
            got_doc += got
            if got == 0:
                raw = _short(getattr(ctx["llm"], "last_raw", "") or "", 100)
                _say(ctx, f"　　{where} 这块 0 条。模型原样返回：“{raw or '（空）'}”")
            else:
                _say(ctx, f"　　{where} 这块共抽出 {got} 条（这篇累计 {got_doc} 条）")
        _say(ctx, f"《{name}》抽完：{got_doc} 条三元组进证据池")
    return "ok", count


def _stage_ontology(ctx: dict) -> tuple[str, int]:
    """本体硬校验：类型和关系不在白名单，直接驳回，不给入库机会。"""
    store = ctx["store"]
    claims = store.list_claims(run_id=ctx["run_id"], status="pending")
    rejected = 0
    checked = 0
    cache: dict = {}
    for c in claims:
        if float(c.get("confidence") or 0) > 0:
            continue                      # 已打过分的不重复判定
        _check_stop(ctx)
        checked += 1
        ok, why = ontology.validate_claim(c)
        if not ok:
            store.update_claim(c["claim_id"], review_status="expert_rejected", reject_reason=why)
            rejected += 1
            _say(ctx, f"　✗ 驳回 {c['s_name']} —{c['rel']}→ {c['o_name']}"
                      f"｜《{_paper(ctx, c.get('doc_id') or '', cache)}》｜{_short(why, 40)}")
    _say(ctx, f"本体校验：查了 {checked} 条，白名单驳回 {rejected} 条，"
              f"其余 {checked - rejected} 条进下一步核查")
    return "ok", rejected


def _stage_triple_verify(ctx: dict) -> tuple[str, int]:
    """第二道校验：原文一致性 + 可信度打分。低于弱证据线直接丢弃。"""
    store, llm = ctx["store"], ctx["llm"]
    claims = [c for c in store.list_claims(run_id=ctx["run_id"], status="pending")
              if float(c.get("confidence") or 0) == 0]
    scored = 0
    total = len(claims)
    cache: dict = {}
    _say(ctx, f"要逐条核查 {total} 条（每条一次模型调用，这一步最慢）")
    for i, c in enumerate(claims, 1):
        _check_stop(ctx)
        quote = c.get("quote") or ""
        chunk = store.get_chunk(c["chunk_id"]) or {}
        tag = f"{c['s_name']} —{c['rel']}→ {c['o_name']}"
        src = (f"《{_paper(ctx, c.get('doc_id') or '', cache)}》"
               f"{_sec(c.get('section'))}·p{c.get('page') or '?'}")
        ok, _, _ = verify.check_quote_in_chunk(quote, chunk.get("text", ""))
        if not ok:
            store.update_claim(c["claim_id"], review_status="expert_rejected",
                               reject_reason="引文无法在原文定位")
            _say(ctx, f"　✗ {i}/{total} {tag}｜{src}｜原文里定位不到引文，作废")
            continue
        conf, level = verify.score_claim(c, quote, c.get("section", "body"), llm)
        if level == "reject":
            store.update_claim(c["claim_id"], confidence=conf, evidence_level="reject",
                               review_status="expert_rejected", reject_reason="证据强度不足")
            _say(ctx, f"　✗ {i}/{total} {tag}｜{src}｜{conf:.2f} 分，证据太弱，作废"
                      f"｜原文“{_short(quote, 40)}”")
        else:
            store.update_claim(c["claim_id"], confidence=conf, evidence_level=level)
            scored += 1
            _say(ctx, f"　✓ {i}/{total} {tag}｜{src}｜{conf:.2f} 分，留作 {level}"
                      f"｜原文“{_short(quote, 40)}”")
        if i % 20 == 0:
            _say(ctx, f"进度：核完 {i}/{total}，已留 {scored} 条")
    _say(ctx, f"核查结束：{total} 条里留下 {scored} 条，作废 {total - scored} 条")
    return "ok", scored


def _stage_conflict(ctx: dict) -> tuple[str, int]:
    """冲突检测：单值关系出现两个不同宾语就标冲突，谁也不许自动覆盖谁。

    两个例外要先排除，否则队列里全是假冲突：
      1. 宾语类型不同（行政区 vs 生境类型），说的根本不是同一个维度；
      2. 宾语互为上下位（霸王岭 ⊂ 国家公园），是粒度差异，不是矛盾。
    """
    store = ctx["store"]
    claims = store.list_claims(run_id=ctx["run_id"], status="pending")
    groups: dict[tuple, dict] = {}
    for c in claims:
        if not ontology.is_single_valued(c["rel"]):
            continue
        groups.setdefault((c["s_name"], c["rel"], c.get("o_type")), {}).setdefault(
            c["o_name"], []).append(c)
    conflicts = 0
    for (s, rel, o_type), objs in groups.items():
        _check_stop(ctx)
        flat = [c for lst in objs.values() for c in lst]
        kept, _folded = ontology.collapse_by_hierarchy(flat)
        remaining = {ontology.normalize_name(c["o_name"]) for c in kept}
        if len(remaining) < 2:
            continue
        for c in flat:
            store.set_claim_status(
                c["claim_id"], "conflict",
                f"{s} 的 {rel} 在同一维度（{o_type}）存在多个取值：{sorted(objs)}")
            conflicts += 1
        _say(ctx, f"　发现矛盾：{s} 的 {rel} 同时被说成 {sorted(objs)}，"
                  f"{len(flat)} 条先挂起，等人来裁决")
    _say(ctx, f"矛盾检查：{len(groups)} 个单值关系组，标出 {conflicts} 条待裁决")
    return "ok", conflicts


def _stage_commit(ctx: dict) -> tuple[str, int]:
    """只有强证据、且没有冲突在身的三元组，才允许写成知识层的边。

    互为上下位的证据不重复建边：保留最细一级，上级的引文并进同一条边的证据列表，
    这样"霸王岭"这条边上能同时看到三篇文献对它的支持。
    """
    store = ctx["store"]
    claims = [c for c in store.list_claims(run_id=ctx["run_id"], status="pending")
              if c.get("evidence_level") == "L1"]
    groups: dict[tuple, list[dict]] = {}
    for c in claims:
        groups.setdefault((c["s_name"], c["rel"], c.get("o_type")), []).append(c)

    committed = 0
    cache: dict = {}
    for _key, items in groups.items():
        _check_stop(ctx)
        kept, folded = ontology.collapse_by_hierarchy(items)
        for c in kept:
            store.upsert_entity(c["s_name"], c["s_type"])
            store.upsert_entity(c["o_name"], c["o_type"])
            store.materialize(c)
            store.set_claim_status(c["claim_id"], "expert_approved")
            committed += 1
            _say(ctx, f"　＋ 建边 {c['s_name']} —{c['rel']}→ {c['o_name']}"
                      f"｜证据来自《{_paper(ctx, c.get('doc_id') or '', cache)}》"
                      f"（{c.get('confidence') or 0:.2f} 分）")
        for anc, target in folded:
            # 上级概念不单独成边，把它的证据挂到最细那一级上
            store.materialize({**anc, "o_name": target["o_name"], "o_type": target["o_type"]})
            store.set_claim_status(anc["claim_id"], "expert_approved",
                                   f"与 {target['o_name']} 互为上下位，已归并为同一条边的证据")
            committed += 1
            _say(ctx, f"　＋ 归并 {anc['s_name']} —{anc['rel']}→ {anc['o_name']}"
                      f" 到更细的 {target['o_name']} 那条边上")
    _say(ctx, f"写进知识层：{committed} 条强证据变成关系边")
    return "ok", committed


STAGE_FN = {
    "INGEST": _stage_ingest,
    "LIT_VERIFY": _stage_lit_verify,
    "EXTRACT": _stage_extract,
    "ONTOLOGY_CHECK": _stage_ontology,
    "TRIPLE_VERIFY": _stage_triple_verify,
    "CONFLICT_CHECK": _stage_conflict,
    "COMMIT": _stage_commit,
}


# ------------------------------------------------------------------ 调度

def run_pipeline(doc_ids: list[str], run_id: str | None = None,
                 store=None, llm=None, resume: bool = True, force: bool = False,
                 on_stage=None, on_log=None, should_stop=None) -> dict:
    store = store or graph.get_store()
    llm = llm or llm_mod.get_llm()
    run_id = run_id or new_run_id()

    # 重复喂同一篇：默认跳过，并且明确列出跳过了哪些。
    # 断点续跑只认"同一次运行"，换一个运行编号照样会把同一篇再抽一遍，
    # 于是同一个事实会在证据层出现两份，审核量翻倍，所以必须在这里挡。
    skipped: list[dict] = []
    resuming_same_run = resume and store.is_done(run_id, "EXTRACT")
    if not force and not resuming_same_run:
        fresh = []
        for did in doc_ids:
            if store.list_claims(doc_id=did):
                lit = store.get_literature(did) or {}
                skipped.append({"doc_id": did, "title": lit.get("title") or did})
            else:
                fresh.append(did)
        doc_ids = fresh

    _say({"log": on_log},
         f"本次要跑 {len(doc_ids)} 篇；另有 {len(skipped)} 篇之前抽过，自动跳过，不重复烧模型")

    ctx = {"store": store, "llm": llm, "doc_ids": doc_ids, "run_id": run_id,
           "log": on_log, "should_stop": should_stop}
    summary: dict[str, int] = {}
    if not doc_ids:
        store.log_stage(run_id, "INGEST", "skipped",
                        f"{len(skipped)} 篇文献都已抽取过，本次没有新文献，未重复抽取")
        _say(ctx, f"{len(skipped)} 篇都抽过了，这次没有新文献可跑")
        return {"run_id": run_id, "summary": summary, "store": store, "skipped_docs": skipped}

    steps = [s for s in STAGES if s != "REPORT_CHECK"]      # REPORT_CHECK 属于报告阶段
    for i, stage in enumerate(steps, 1):
        if resume and store.is_done(run_id, stage):
            store.log_stage(run_id, stage, "skipped", "checkpoint 已存在，跳过")
            _say(ctx, f"第 {i}/{len(steps)} 步 {STAGE_ZH[stage]}：本次运行的检查点里已经做完，跳过")
            if on_stage:
                try:
                    on_stage(stage, "skipped", -1)
                except Exception:   # noqa: BLE001
                    pass
            continue
        _say(ctx, f"—— 第 {i}/{len(steps)} 步开始：{STAGE_ZH[stage]} ——")
        try:
            _check_stop(ctx)
            status, cnt = STAGE_FN[stage](ctx)
            store.log_stage(run_id, stage, status, "", cnt)
            store.set_done(run_id, stage)
            summary[stage] = cnt
            if on_stage:            # 让界面能一步步显示，不然看起来像卡住了
                try:
                    on_stage(stage, status, cnt)
                except Exception:   # noqa: BLE001
                    pass
        except PipelineCancelled:
            store.log_stage(run_id, stage, "cancelled", "用户点了立即停止")
            summary[stage] = -2
            if on_stage:
                try:
                    on_stage(stage, "cancelled", -2)
                except Exception:   # noqa: BLE001
                    pass
            _say(ctx, "⏹ 已按你的要求停下。已经抽到、已经存好的东西都留着，下次接着跑会跳过它们。")
            return {"run_id": run_id, "summary": summary, "store": store,
                    "skipped_docs": skipped, "cancelled": True}
        except Exception as e:
            store.log_stage(run_id, stage, "failed", f"{type(e).__name__}: {e}")
            summary[stage] = -1
            if on_stage:
                try:
                    on_stage(stage, "failed", -1)
                except Exception:   # noqa: BLE001
                    pass
            break
    _say(ctx, f"流水线跑完，运行编号 {run_id}")
    return {"run_id": run_id, "summary": summary, "store": store, "skipped_docs": skipped}


def rebuild_edges(store=None) -> int:
    """专家改完证据后按当前状态重算知识层：先清空边，再把合格的证据重写一遍。

    必须先清空。否则一条证据被驳回之后，它先前写下的边还挂在那里，
    报告就会继续拿一条已经不成立的结论给出建议。
    上下位归并在这里同样生效，保证手动重建和流水线入库的结果一致。
    """
    store = store or graph.get_store()
    store.clear_edges()
    groups: dict[tuple, list[dict]] = {}
    for c in store.list_claims(status="expert_approved"):
        if c.get("evidence_level") == "L1":
            groups.setdefault((c["s_name"], c["rel"], c.get("o_type")), []).append(c)
    count = 0
    for _key, items in groups.items():
        kept, folded = ontology.collapse_by_hierarchy(items)
        for c in kept:
            store.upsert_entity(c["s_name"], c["s_type"])
            store.upsert_entity(c["o_name"], c["o_type"])
            store.materialize(c)
            count += 1
        for anc, target in folded:
            store.materialize({**anc, "o_name": target["o_name"], "o_type": target["o_type"]})
            count += 1
    return count


def reassess_conflicts(store=None) -> dict:
    """对历史数据重算一次冲突。

    层级归并是后加的，老库里已经有一批被误判成冲突的证据。这个函数把它们退回待审，
    用新规则重判一遍，再把合格的强证据写回知识层。L2 弱证据只重判状态，不会入库。
    传 run_id=None 让两个阶段作用于全库，而不是某一次运行。
    """
    store = store or graph.get_store()
    old = store.list_claims(status="conflict")
    for c in old:
        # 连旧的冲突说明一起清掉，否则页面上还挂着一句已经过期的警告
        store.update_claim(c["claim_id"], review_status="pending", reject_reason=None)
    ctx = {"store": store, "run_id": None}
    conflicts = _stage_conflict(ctx)[1]
    committed = _stage_commit(ctx)[1]
    edges = rebuild_edges(store)
    return {"released": len(old), "conflict": conflicts,
            "committed": committed, "edges": edges}


# ------------------------------------------------------------------ 命令行

def _demo() -> None:
    store = graph.get_store()
    llm = llm_mod.get_llm()
    doc_path = config.DATA_DIR / "sample_doc.txt"
    text = doc_path.read_text(encoding="utf-8")
    doc_id = store.upsert_literature({
        "title": "海南长臂猿生境因子与修复措施（项目组演示合成文本）",
        "doi": "", "year": 2026, "source": "user_upload",
        "verify_status": "user_uploaded", "verify_reason": "人工上传，演示用合成文本",
        "path": str(doc_path), "file_hash": verify.file_sha256(doc_path),
    })
    print(f"[文献] 已登记 {doc_id}，正文 {len(text)} 字符")

    res = run_pipeline([doc_id], store=store, llm=llm)
    run_id = res["run_id"]
    print(f"[流水线] run_id={run_id}")
    for stage, cnt in res["summary"].items():
        print(f"  {stage:<16} {'失败' if cnt < 0 else cnt}")

    surveys, errors = survey_mod.load_survey_csv(config.DATA_DIR / "sample_survey.csv")
    if errors:
        print("[监测数据] 校验未通过：")
        for e in errors[:10]:
            print("  " + e)
    if not surveys:
        return
    for i, s in enumerate(surveys):
        store.add_survey(s)
        rpt = report.assemble(store, s, llm, run_id)
        path = report.save_report(rpt["markdown"], f"{run_id}_{s['patch_id']}")
        print(f"\n[报告] 斑块 {s['patch_id']}：正式措施 {len(rpt['formal'])} 条，"
              f"参考意见 {len(rpt['reference'])} 条 -> {path}")
        for m in rpt["formal"]:
            print(f"   正式｜{m['measure']}（针对 {'、'.join(m['problem_labels'])}）")
        for m in rpt["reference"]:
            print(f"   参考｜{m['measure']}：{'；'.join(m.get('fail_reasons', []))}")
        if i == 0:
            print("\n" + rpt["markdown"])
    if getattr(llm, "mode", "mock") != "mock":
        u = llm_mod.get_usage()
        print(f"\n[模型] 本次调用 {u['calls']} 次，输入 {u['prompt_tokens']} tokens，"
              f"输出 {u['completion_tokens']} tokens")
    print(f"\n[统计] {store.stats()}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="海南长臂猿生境修复智能体流水线")
    ap.add_argument("--demo", action="store_true", help="跑一遍内置演示数据")
    ap.add_argument("--docs", nargs="*", help="指定要处理的文献编号")
    ap.add_argument("--search", default=None,
                    help="按主题自动检索文献（OpenAlex 免费），校验通过的直接进入流水线")
    ap.add_argument("--limit", type=int, default=5, help="检索条数上限")
    ap.add_argument("--from-year", type=int, default=None)
    ap.add_argument("--real", action="store_true", help="本次使用真模型（会花钱），默认走 mock")
    args = ap.parse_args()
    if args.real:
        config.LLM_MODE = "openai"
    if args.search:
        import search
        h = search.harvest(args.search, args.limit, True, args.from_year)
        docs = [d for d in h["doc_ids"]]
        store = graph.get_store()
        usable = [d for d in docs
                  if any(x["doc_id"] == d and x.get("path") for x in store.list_literature())]
        print(f"[检索] 入库 {len(docs)} 条，其中 {len(usable)} 条有正文/摘要可抽取")
        if not usable:
            print("没有可抽取的正文：全部文献未取到全文，也没有摘要。请把这些文献手工发给智能体。")
        else:
            r = run_pipeline(usable, store=store)
            print(f"[流水线] run_id={r['run_id']} {r['summary']}")
    elif args.demo:
        _demo()
    elif args.docs:
        r = run_pipeline(args.docs)
        print(r["summary"])
    else:
        ap.print_help()
