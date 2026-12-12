"""大模型调用层。

两种模式：
  mock   —— 完全离线。用本体里的别名表和触发词做规则抽取，用来跑通全流程、写单元测试。
           它的输出不精确，但结构和大模型一致，所以流程逻辑可以在没有 API 的情况下验证。
  openai —— 任意 OpenAI 兼容接口（豆包方舟 / DeepSeek / 本地 vLLM 都行），改 base_url 即可。

对外只暴露两个动作：extract_triples（从一段文本抽三元组）、judge_nli（判断一段原文是否支持某条断言）。
"""
from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request

import config
import ontology

# 访客自带的 key / 接口地址 / 模型名。
# 放在线程局部里：Streamlit 每个浏览器会话各跑各的线程，所以 A 填的 key 不会串给 B 用，
# 也不落盘、不写进代码库。没填就一律用站长配在 secrets 里的那把。
_TLS = threading.local()


def set_runtime(key: str = "", base: str = "", model: str = "") -> None:
    """登记这次会话要用的 key。传空字符串就等于改回站长的配置。"""
    _TLS.key = (key or "").strip()
    _TLS.base = (base or "").strip()
    _TLS.model = (model or "").strip()
    # 单例缓存里存着旧的 mode，配置一变就得丢掉，否则填了 key 还在走 mock
    globals()["_default"] = None


def _rt(name: str, default: str = "") -> str:
    return getattr(_TLS, name, "") or default


def runtime_active() -> bool:
    """这次会话是不是在用访客自己的 key。"""
    return bool(_rt("key"))


def set_cross(key: str = "", base: str = "", model: str = "") -> None:
    """登记“第二个模型”（交叉验证用）。和主模型分开存，互不覆盖。"""
    _TLS.key2 = (key or "").strip()
    _TLS.base2 = (base or "").strip()
    _TLS.model2 = (model or "").strip()
    globals()["_cross"] = None


def cross_active() -> bool:
    return bool(getattr(_TLS, "key2", ""))


def _rt2(name: str, default: str = "") -> str:
    return getattr(_TLS, name + "2", "") or default


# ------------------------------------------------------------------ 工具

def _post_json(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # 服务端会说明到底哪里不对（模型没开通、key 不对、地址写错），原样带出来，
        # 否则界面上只剩一个 404，人根本不知道改什么。
        try:
            body = exc.read().decode("utf-8", "replace")[:500]
        except Exception:  # noqa: BLE001
            body = ""
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}｜地址 {url}｜模型 {payload.get('model')}"
                           f"｜服务端原话：{body or '（没有返回内容）'}") from exc



def _extract_json_array(text: str) -> list:
    """模型经常在 JSON 外面裹一层解释或代码块，这里做容错提取。"""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        out = json.loads(text)
        if isinstance(out, dict):
            out = out.get("triples") or out.get("data") or []
        return out if isinstance(out, list) else []
    except json.JSONDecodeError:
        pass
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            out = json.loads(text[start:end + 1])
            return out if isinstance(out, list) else []
        except json.JSONDecodeError:
            return []
    return []


def split_sentences(text: str) -> list[str]:
    """中英混合切句。只按强标点切，尽量保留完整语义。"""
    parts = re.split(r"(?<=[。！？；.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p and len(p.strip()) >= 8]


# ------------------------------------------------------------------ mock 实现

def _scan_entities(sentence: str) -> list[dict]:
    """在句子里扫出本体收录的实体，同一位置只保留最长的那个别名。"""
    hits: list[dict] = []
    lowered = sentence.lower()
    for alias, (etype, canonical) in ontology.ALIAS_INDEX.items():
        if len(alias) < 2:
            continue
        start = lowered.find(alias)
        if start == -1:
            continue
        hits.append({"start": start, "end": start + len(alias),
                     "type": etype, "name": canonical, "alias": alias})
    hits.sort(key=lambda h: (-(h["end"] - h["start"]), h["start"]))
    kept: list[dict] = []
    for h in hits:
        if all(h["end"] <= k["start"] or h["start"] >= k["end"] for k in kept):
            kept.append(h)
    kept.sort(key=lambda h: h["start"])
    return kept


def _mock_extract(text: str) -> list[dict]:
    triples: list[dict] = []
    for sent in split_sentences(text):
        ents = _scan_entities(sent)
        if len(ents) < 2:
            continue
        for rel, spec in ontology.RELATIONS.items():
            trig = spec.get("triggers", [])
            if not any(t in sent for t in trig):
                continue
            s_cand = next((e for e in ents if e["type"] in spec["domain"]), None)
            o_cand = next((e for e in ents if e["type"] in spec["range"] and (not s_cand or e["name"] != s_cand["name"])), None)
            if not s_cand or not o_cand:
                continue
            triples.append({
                "s_name": s_cand["name"], "s_type": s_cand["type"],
                "rel": rel,
                "o_name": o_cand["name"], "o_type": o_cand["type"],
                "quote": sent,
            })
    return triples


def _mock_nli(premise: str, hypothesis: str) -> str:
    """粗略的蕴含判断：断言里的主语和宾语都在原文出现才算支持，出现否定词判为矛盾。"""
    p = premise.lower()
    words = re.findall(r"[\u4e00-\u9fa5A-Za-z]+", hypothesis)
    key_terms = [w for w in words if len(w) >= 2][:6]
    found = [w for w in key_terms if w.lower() in p]
    neg = re.search(r"不|非|未|没有|无法|without|\bnot\b", p)
    if neg and len(key_terms) >= 4 and len(found) >= 4:
        return "contradict"
    if key_terms and len(found) >= max(2, int(len(key_terms) * 0.6)):
        return "entail"
    return "neutral"


# ------------------------------------------------------------------ openai 实现

_EXTRACT_SYSTEM = """你是生物多样性保护领域的知识抽取器。你的任务是从给定的文献片段中，抽取符合指定本体的三元组。

严格要求：
1. 只能使用给定的实体类型和关系类型，不得自造。
2. 每条三元组的 quote 必须是原文逐字片段，不得改写、缩写或翻译。
3. 原文没有明确说出来的关系，不要抽。推测性的表述可以抽，但要在 quote 中保留原文措辞。
4. 只输出 JSON 数组，不要任何解释文字。

实体类型：{entity_types}
关系及其定义域/值域：{relations}"""

_NLI_SYSTEM = """你是事实核查器。给定一段原文（前提）和一条断言（假设），判断原文是否支持该断言。
只输出一个单词：entail（原文明确支持）、neutral（原文提到但没说清）、contradict（原文与之矛盾）。"""


# 调用计量。每调一次接口就累加，跑完能算出这次花了多少 token。
USAGE = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}


def get_usage() -> dict:
    return dict(USAGE)


def json_chat(system: str, user: str, max_tokens: int = 800) -> dict:
    """让模型返回一个 JSON 对象。用于把自然语言描述整理成结构化字段。

    没有配置模型时返回空字典，由调用方退回规则解析，不在这里硬报错。
    """
    if get_llm().mode != "openai":
        return {}
    raw = _openai_chat([{"role": "system", "content": system},
                        {"role": "user", "content": user}], max_tokens=max_tokens)
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise ValueError("模型没有返回可解析的 JSON")
    return json.loads(m.group(0))


def reset_usage() -> None:
    USAGE.update({"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})


def _openai_chat(messages: list[dict], max_tokens: int = 1200, slot: str = "main") -> str:
    # 硬闸门：要求自带 key 的时候，访客没填就一步都不许调，免得拿站长的余额埋单
    if config.REQUIRE_OWN_KEY:
        if slot == "main" and not runtime_active():
            raise RuntimeError("本站不代付模型费用：请在左侧「用我自己的 API Key」里填上你自己的 key，"
                               "填完再点一次。")
        if slot == "cross" and not cross_active():
            raise RuntimeError("交叉验证要用第二个模型的 key：请在左侧「第二个模型（可选）」里填上。")
    key = _rt("key", config.LLM_API_KEY) if slot == "main" else _rt2("key", "")
    base = _rt("base", config.LLM_BASE_URL) if slot == "main" else _rt2("base", "")
    model = _rt("model", config.LLM_MODEL) if slot == "main" else _rt2("model", "")
    payload = {
        "model": model,
        "messages": messages,
        "temperature": config.LLM_TEMPERATURE,
        "max_tokens": max_tokens,
    }
    # 豆包 Seed 系列默认开着“深度思考”，会把输出预算先花在推理上，
    # 抽取那种要 JSON 的调用会被截断、结果变空；这里明确关掉。别的厂商不认这个字段，只有方舟才加。
    if "volces.com" in base:
        payload["thinking"] = {"type": "disabled"}
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
    }
    try:
        resp = _post_json(f"{base.rstrip('/')}/chat/completions",
                          payload, headers, config.LLM_TIMEOUT)
    except RuntimeError:
        # 万一这个模型不认 thinking 参数，去掉再试一次，别为一句话让人整个功能用不了
        if "thinking" in payload:
            payload.pop("thinking")
            resp = _post_json(f"{base.rstrip('/')}/chat/completions",
                              payload, headers, config.LLM_TIMEOUT)
        else:
            raise
    usage = resp.get("usage") or {}
    USAGE["calls"] += 1
    USAGE["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
    USAGE["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    return resp["choices"][0]["message"]["content"]


def _entity_desc() -> str:
    return "；".join(f"{k}（{v.get('label','')}）: {v.get('aliases', [])[:6]}"
                    for k, v in ontology.ENTITY_TYPES.items())


def _relation_desc() -> str:
    return "；".join(
        f"{rel}（{spec.get('label','')}）主语:{spec['domain']} 宾语:{spec['range']} 触发词:{spec.get('triggers', [])}"
        for rel, spec in ontology.RELATIONS.items())


# ------------------------------------------------------------------ 对外接口

class LLM:
    def __init__(self, mode: str | None = None, slot: str = "main"):
        self.slot = slot
        # 访客自己填了 key，就必须走真实接口，不能因为站长配的是 mock 就把他按在 mock 上
        if slot == "cross":
            self.mode = "openai" if cross_active() else (mode or "mock").lower()
        else:
            self.mode = "openai" if runtime_active() else (mode or config.LLM_MODE).lower()
        self.last_raw = ""       # 上一次模型原始返回，抽空时用来查“为什么一条都没抽到”

    def extract_triples(self, text: str, context: str = "") -> list[dict]:
        if self.mode == "mock":
            return _mock_extract(text)
        system = _EXTRACT_SYSTEM.format(entity_types=_entity_desc(), relations=_relation_desc())
        user = f"文献片段：\n{text}\n\n上下文：{context or '无'}\n\n请输出三元组 JSON 数组。"
        raw = _openai_chat([{"role": "system", "content": system},
                            {"role": "user", "content": user}], slot=self.slot)
        self.last_raw = raw or ""
        out = _extract_json_array(raw)
        cleaned = []
        for t in out:
            if not isinstance(t, dict):
                continue
            # 不同模型给字段起的名不一样：s_name/rel/o_name、subject/predicate/object、甚至中文键，
            # 都收。不然模型答对了、只是键名叫 predicate，我们这边就当成 0 条，白花钱还看不出原因。
            s = t.get("s_name") or t.get("subject") or t.get("主语") or t.get("s")
            o = t.get("o_name") or t.get("object") or t.get("宾语") or t.get("o")
            rel = (t.get("rel") or t.get("relation") or t.get("predicate")
                   or t.get("关系") or t.get("p"))
            if not (s and o and rel):
                continue
            rel = str(rel).strip()
            rel = ontology.REL_LABEL_REV.get(rel, rel).strip().upper()
            if not rel:
                continue
            s_type, s_can = ontology.canonical_of(s)
            o_type, o_can = ontology.canonical_of(o)
            cleaned.append({"s_name": s_can, "s_type": s_type, "rel": rel,
                            "o_name": o_can, "o_type": o_type,
                            "quote": (t.get("quote") or t.get("依据") or "").strip()})
        return cleaned

    _JUDGE_SYSTEM = """你是严格的审稿人，只做一件事：判断一条三元组（主语—关系—宾语）是不是被这段原文明确支持。

规则：
- 只有这段原文的句子能直接读出这层关系，才算“支持”；靠常识、靠推测、靠别处的段落都不算。
- 原文说的是相反的、或者指的是别的对象，算“不支持”。
- 原文根本没同时提到这个主语和这个宾语，算“看不出”。
- 宁可判“看不出”，也不要替作者猜。

只输出一个 JSON 对象，不要任何解释文字：
{"verdict":"支持"或"不支持"或"看不出","quote":"原文中最相关的一句原话，没有就填空字符串"}"""

    def judge_claim(self, text: str, s_name: str, rel: str, o_name: str) -> dict:
        """拿原文当唯一证据，判这条三元组站不站得住。花钱很小，但能替人看原文。"""
        if self.mode == "mock":
            return {"verdict": "看不出", "quote": ""}
        rel_label = ontology.REL_LABEL.get((rel or "").upper(), rel)
        user = (f"原文：\n{text}\n\n"
                f"待判三元组：{s_name} —{rel}（{rel_label}）→ {o_name}")
        raw = _openai_chat([{"role": "system", "content": self._JUDGE_SYSTEM},
                            {"role": "user", "content": user}],
                           max_tokens=200, slot=self.slot)
        self.last_raw = raw or ""
        try:
            m = re.search(r"\{[\s\S]*\}", raw or "")
            obj = json.loads(m.group(0)) if m else {}
        except Exception:  # noqa: BLE001
            obj = {}
        v = str(obj.get("verdict") or "").strip()
        if v not in ("支持", "不支持", "看不出"):
            v = "看不出"
        return {"verdict": v, "quote": str(obj.get("quote") or "").strip()[:200]}

    def judge_nli(self, premise: str, hypothesis: str) -> str:
        if self.mode == "mock":
            return _mock_nli(premise, hypothesis)
        raw = _openai_chat([{"role": "system", "content": _NLI_SYSTEM},
                            {"role": "user", "content": f"原文：{premise}\n\n断言：{hypothesis}"}],
                           max_tokens=16, slot=self.slot)
        low = raw.strip().lower()
        for label in ("contradict", "entail", "neutral"):
            if label in low:
                return label
        return "neutral"


_default: LLM | None = None


def get_llm(mode: str | None = None) -> LLM:
    """默认返回全局单例。传 mode 时返回一个临时实例，不影响全局配置。"""
    global _default
    if mode:
        return LLM(mode=mode)
    if _default is None:
        _default = LLM()
    return _default


_cross: LLM | None = None


def get_cross_llm() -> LLM:
    """第二个模型（交叉验证用）。没填它的 key 时 mode 是 mock，界面上会提示。"""
    global _cross
    if _cross is None:
        _cross = LLM(slot="cross")
    return _cross
