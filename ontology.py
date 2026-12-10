"""本体加载与硬校验。抽取结果合不合法，这里说了算，不靠模型自觉。"""
from __future__ import annotations

import re
import pathlib

import yaml

BASE_DIR = pathlib.Path(__file__).resolve().parent
ONTOLOGY_PATH = BASE_DIR / "ontology.yaml"

_FULLWIDTH = str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
                           "（）［］｛｝，。：；、　",
                           "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ([]){},.:;、 ")


def normalize_name(s: str) -> str:
    """实体名称归一化：全角转半角、统一小写、去掉多余空白和首尾标点。
    目的只有一个：同一个实体不会因为写法差异在库里散成好几条。"""
    if not s:
        return ""
    s = str(s).translate(_FULLWIDTH)
    s = re.sub(r"\s+", "", s).strip().lower()
    s = s.strip("()[]{}<>《》\"'“”‘’,.:;、。")
    return s


def _load():
    with open(ONTOLOGY_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


_RAW = _load()

ENTITY_TYPES: dict = _RAW["entity_types"]
RELATIONS: dict = _RAW["relations"]
PROBLEMS: dict = _RAW["problems"]
MEASURE_BASELINE: list = _RAW.get("measure_baseline", [])

# rel -> (允许的主语类型集合, 允许的宾语类型集合)
REL_SCHEMA: dict[str, tuple[set, set]] = {
    rel: (set(spec["domain"]), set(spec["range"])) for rel, spec in RELATIONS.items()
}

REL_LABEL: dict[str, str] = {rel: spec.get("label", rel) for rel, spec in RELATIONS.items()}


def _build_alias_index() -> dict[str, tuple[str, str]]:
    """alias(归一化后) -> (实体类型, 展示名)。

    展示名用别名本身的写法，不用类型里的第一个词。
    原因很实际：低地雨林、山地雨林、生态廊道都是生境斑块，
    但如果都归成"生境斑块"一个节点，图谱上就再也分不清具体是哪个斑块了。
    """
    idx: dict[str, tuple[str, str]] = {}
    for etype, spec in ENTITY_TYPES.items():
        for a in spec.get("aliases", []):
            idx[normalize_name(a)] = (etype, str(a))
    return idx


ALIAS_INDEX = _build_alias_index()


def _build_canon_index() -> dict[str, str]:
    """写法 -> 规范名。只用于明确声明过"这是同一个东西"的别名。"""
    idx: dict[str, str] = {}
    for spec in ENTITY_TYPES.values():
        for alias, canon in (spec.get("canonical") or {}).items():
            idx[normalize_name(alias)] = str(canon)
    return idx


CANON_INDEX = _build_canon_index()


def canonical_of(name: str) -> tuple[str, str]:
    """任意写法 -> (实体类型, 展示名)；认不出来返回 ("Unknown", 原名)。"""
    key = normalize_name(name)
    if key in ALIAS_INDEX:
        etype, shown = ALIAS_INDEX[key]
        canon = CANON_INDEX.get(key)
        return etype, canon or shown
    for alias, hit in ALIAS_INDEX.items():
        if alias and (alias in key or key in alias) and len(alias) >= 2:
            etype, shown = hit
            canon = CANON_INDEX.get(alias)
            return etype, canon or shown
    return "Unknown", name


def validate_claim(claim: dict) -> tuple[bool, str]:
    """三元组本体校验。返回 (是否合法, 不合法原因)。"""
    s_type = claim.get("s_type") or canonical_of(claim.get("s_name", ""))[0]
    o_type = claim.get("o_type") or canonical_of(claim.get("o_name", ""))[0]
    rel = claim.get("rel", "")

    if s_type == "Unknown":
        return False, "主语不在本体实体白名单"
    if o_type == "Unknown":
        return False, "宾语不在本体实体白名单"
    if rel not in REL_SCHEMA:
        return False, "关系不在本体白名单"
    s_ok, o_ok = REL_SCHEMA[rel]
    if s_type not in s_ok:
        return False, f"主语类型 {s_type} 不满足 {rel} 的定义域 {sorted(s_ok)}"
    if o_type not in o_ok:
        return False, f"宾语类型 {o_type} 不满足 {rel} 的值域 {sorted(o_ok)}"
    if s_type == o_type and normalize_name(claim["s_name"]) == normalize_name(claim["o_name"]):
        return False, "主语与宾语相同"
    return True, ""


def is_single_valued(rel: str) -> bool:
    return RELATIONS.get(rel, {}).get("cardinality") == "single"


# ------------------------------------------------------------------ 上下位层级
# 为什么需要这张表：
# "海南长臂猿 分布于 霸王岭 / 海南热带雨林国家公园 / 白沙" 不是三条互相打架的结论，
# 而是同一件事在三种行政粒度上的说法。没有层级知识时，单值关系会把它们全标成冲突，
# 文献一多，冲突队列就被这种假冲突塞满，真冲突反而看不见。
_HIER = _RAW.get("hierarchy") or {}
PARENTS: dict[str, list[str]] = {
    normalize_name(child): [normalize_name(p) for p in (parents or [])]
    for child, parents in (_HIER.get("parents") or {}).items()
}


def ancestors_of(name: str) -> set[str]:
    """返回某个实体全部上级（归一化名字），含多级。没有层级信息就返回空集。"""
    start = normalize_name(name)
    seen: set[str] = set()
    stack = [start]
    while stack:
        cur = stack.pop()
        for p in PARENTS.get(cur, []):
            if p == start or p in seen:
                continue
            seen.add(p)
            stack.append(p)
    return seen


def collapse_by_hierarchy(claims: list[dict]) -> tuple[list[dict], list[tuple[dict, dict]]]:
    """把一组"同主语、同关系、同宾语类型"的证据按上下位归并。

    返回 (保留的证据, [(被折叠的证据, 折叠到的那条证据)])。
    被折叠的是上级概念，例如"国家公园"折进"霸王岭"；它的原文引文仍然保留在证据层，
    入库时作为同一条边的补充证据，不单独再画一条边。
    """
    if len(claims) < 2:
        return list(claims), []
    folded_to: dict[int, int] = {}      # 下标 -> 折叠目标下标
    for i, a in enumerate(claims):
        na = normalize_name(a.get("o_name", ""))
        for j, b in enumerate(claims):
            if i == j:
                continue
            nb = normalize_name(b.get("o_name", ""))
            if na != nb and na in ancestors_of(nb):
                folded_to[i] = j        # a 是 b 的上级，a 折进 b
                break
    kept = [c for i, c in enumerate(claims) if i not in folded_to]
    folded: list[tuple[dict, dict]] = []
    for i, target in folded_to.items():
        # 目标自己也可能被折进更细的一级，顺着找到最终保留的那条
        seen = {i}
        while target in folded_to and target not in seen:
            seen.add(target)
            target = folded_to[target]
        if target < len(claims) and target not in folded_to:
            folded.append((claims[i], claims[target]))
    return kept, folded


def triggers_of(rel: str) -> list[str]:
    return RELATIONS.get(rel, {}).get("triggers", [])


def baseline_measures() -> dict[str, dict]:
    return {m["name"]: m for m in MEASURE_BASELINE}


def describe() -> str:
    """给界面用的一句话摘要。"""
    return (f"实体类型 {len(ENTITY_TYPES)} 类，关系白名单 {len(RELATIONS)} 条，"
            f"问题规则 {len(PROBLEMS)} 条，专家种子措施 {len(MEASURE_BASELINE)} 条")
