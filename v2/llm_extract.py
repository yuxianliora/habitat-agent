r"""模型抽卡：按 PECO 从原文抽候选，程序逐字校验，原文没有的句子直接丢。

跑法：
    python v2\llm_extract.py zoag072.json --dry     只抽不入图，看质量
    python v2\llm_extract.py zoag072.json           校验通过的入图，状态 pending
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"


def load_env() -> dict:
    out = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


_ENV = load_env()
os.environ.setdefault("HABITAT_V2_LLM_MODE", "openai")
os.environ.setdefault("HABITAT_V2_LLM_API_KEY", _ENV.get("DEEPSEEK_API_KEY", ""))
os.environ.setdefault("HABITAT_V2_LLM_BASE_URL", _ENV.get("DEEPSEEK_BASE", "https://api.deepseek.com"))
os.environ.setdefault("HABITAT_V2_LLM_MODEL", _ENV.get("DEEPSEEK_MODEL", "deepseek-chat"))

sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import config, gate, llm_client                # noqa: E402
from core.schema import EvidenceCard, normalize, quote_in_text  # noqa: E402
from core.store import get_store                          # noqa: E402

DOC_DIR = ROOT / "docs"
MAX_CHARS = 3200

MEASURES = [m["name"] for m in config.MEASURES]
OUTCOMES = sorted({p["target_indicator"] for p in config.PROBLEM_RULES} | {
    "适宜栖息地面积", "食源群系面积", "种群规模", "遗传多样性"})

SYSTEM = f"""你是科研证据抽取员。只从给定文本里抽证据，不补充任何外部知识。

硬规则：
1. quote 必须是原文的逐字复制，一个标点都不能改，不能跨句拼接，不能翻译。
2. measure 只能从这些里选；不是就直接填空字符串：
{MEASURES}
3. outcome 只能从这些里选；不是就填空字符串：
{OUTCOMES}
4. role 三选一：
   problem = 描述现状/问题，没有做措施
   recommendation = 作者提出的建议，没有实施效果数据
   effect = 真的实施了措施，并报告了效果
5. effect 只抄原文里的数字或比较结论；原文没写就填空字符串。禁止推算。
6. page 用文本里标注的页码。
7. 一段最多抽 5 张，宁少不滥。抽不出就返回空数组。

只输出 JSON：{{"cards":[{{"page":1,"quote":"...","measure":"","outcome":"","role":"problem","effect":"","site":"","years":null,"sample_size":null,"has_control":null,"note":"为什么这句算证据"}}]}}"""


def chunks(pages: list[dict]) -> list[tuple[str, str]]:
    """把页文本拼成段，每段带页码标记，返回 (说明, 文本)。"""
    blocks, buf, size, span = [], [], 0, []

    def flush():
        nonlocal buf, size, span
        if buf:
            blocks.append((f"p{span[0]}-p{span[-1]}", "".join(buf)))
        buf, size, span = [], 0, []

    for p in pages:
        mark = f"\n【第 {p['page']} 页】\n"
        text = p["text"]
        if size + len(text) > MAX_CHARS and buf:
            flush()
        buf.append(mark + text)
        size += len(text) + len(mark)
        span.append(p["page"])
    flush()
    return blocks


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python v2\\llm_extract.py <docs里的文件名.json> [--dry]")
        return
    name = sys.argv[1]
    dry = "--dry" in sys.argv
    path = DOC_DIR / name
    if not path.exists():
        print(f"[缺文件] {path}")
        return
    if not llm_client.available():
        print("[不可用] 模型配置没生效")
        return

    pages = json.loads(path.read_text(encoding="utf-8"))
    full = "\n".join(p["text"] for p in pages)
    stem = re.sub(r"\W+", "_", path.stem)[:28]
    doc_uid = f"doc:llm_{stem}"

    print(f"文献：{name}｜{len(pages)} 页｜{len(full)} 字｜分 {len(chunks(pages))} 段")

    kept, dropped = [], []
    for i, (label, text) in enumerate(chunks(pages), 1):
        data = llm_client.chat_json(SYSTEM, text, max_tokens=2600)
        if not data:
            print(f"  [{i}] {label} 模型无返回")
            continue
        cards = data.get("cards") or []
        print(f"  [{i}] {label} 抽 {len(cards)} 张")
        for c in cards:
            q = (c.get("quote") or "").strip()
            ok, _ = quote_in_text(q, full)
            if not ok:
                dropped.append(("原句不在原文", q[:60]))
                continue
            if c.get("measure") and c["measure"] not in MEASURES:
                dropped.append(("措施不在清单", c["measure"]))
                continue
            if c.get("outcome") and c["outcome"] not in OUTCOMES:
                dropped.append(("指标不在清单", c["outcome"]))
                continue
            if not c.get("measure") and not c.get("outcome"):
                dropped.append(("既无措施也无指标", q[:60]))
                continue
            kept.append(c)

    print(f"\n通过校验：{len(kept)} 张｜丢弃：{len(dropped)} 张")
    for reason, snippet in dropped[:8]:
        print(f"  丢 [{reason}] {snippet}")
    for c in kept[:10]:
        print(f"  ✓ p{c.get('page')} {c.get('role')}｜{c.get('measure') or '-'}/{c.get('outcome') or '-'}｜{c.get('quote','')[:70]}")

    if dry or not kept:
        print("\n[dry] 未写库")
        return

    store = get_store()
    store.upsert_document({
        "uid": doc_uid, "title": path.stem, "year": 0, "doi": "",
        "source_type": "journal", "identity_status": "pending",
        "availability": "fulltext", "file": name,
    })
    n = 0
    for c in kept:
        card = EvidenceCard(
            doc_id=doc_uid, quote=c["quote"], page=int(c.get("page") or 0),
            locator=f"第 {c.get('page')} 页",
            subject="海南长臂猿", measure=c.get("measure", ""),
            comparator="未报告", outcome=c.get("outcome", ""),
            evidence_role=c.get("role", "problem"),
            effect_value=c.get("effect", ""), effect_metric=c.get("outcome", ""),
            site=c.get("site") or "待核",
            years=c.get("years"), sample_size=c.get("sample_size"),
            has_control=c.get("has_control"),
            study_type="模型抽取（待人工确认）",
            source_type="journal", title=path.stem, year=0,
            plot_id="", data_window="",
            confidence_label="合理推测",
            identity_status="pending", identity_reason="模型抽取，题录待核",
            availability="fulltext", status="pending", reviewer="",
            review_note=c.get("note", ""),
        )
        g3 = gate.gate3_applicability(card, store.get_patch("patch:BWL-01"))
        if not g3["usable"]:
            continue
        store.upsert_evidence(card)
        n += 1
    print(f"\n入图：{n} 张（pending，等你确认）")
    store.close()


if __name__ == "__main__":
    main()
