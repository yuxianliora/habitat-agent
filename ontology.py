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
# 反过来：模型有时直接给中文关系名（“分布于”），这里能认回来
REL_LABEL_REV: dict[str, str] = {v: k for k, v in REL_LABEL.items()}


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


# ---------------------------------------------------------------- 同义组
# 同一件事的不同叫法：学名/俗名/中英文/缩写。只用于"比较两条是不是同一条"，
# 不改变库里存的原文写法，也不改图谱节点名。
# 为什么要它：主模型写 Nomascus hainanus、第二个模型写 Hainan gibbon，
# 严格按字符串比会判成两条不同的结论，一致率变成 0，看着像两个模型全打架，
# 其实说的是同一件事。这张表就是"谁和谁是同一个东西"的清单，可以逐行审。
SYNONYM_GROUPS: list[list[str]] = [
    ["海南长臂猿", "Nomascus hainanus", "Hainan gibbon", "Hainan black crested gibbon",
     "Hainan black-crested gibbon", "Hainan gibbon (Nomascus hainanus)"],
    ["霸王岭", "Bawangling", "Bawangling region", "Bawangling National Nature Reserve"],
    ["海南热带雨林国家公园", "Hainan Tropical Rainforest National Park",
     "Hainan Tropical Rainforest National Park (HTRNP)", "Hainan national park"],
    ["昌江", "Changjiang"], ["白沙", "Baisha"], ["东方", "Dongfang"],
    ["栖息地", "生境", "habitat", "habitats"], ["生态廊道", "廊道", "corridor", "corridors"],
    ["生境斑块", "habitat patch", "habitat patches"],
    ["栖息地破碎化", "生境破碎化", "habitat fragmentation", "habitat loss"],
    ["食源植物补植", "补植", "food plant supplementation", "food plant planting"],
    ["封山育林", "forest closure", "forest enclosure"], ["廊道建设", "corridor construction"],
    ["巡护监测", "巡逻监测", "patrol", "patrolling", "anti-poaching patrol",
     "law enforcement patrol"], ["盗猎", "poaching", "hunting"],
    ["放牧", "livestock grazing", "grazing"], ["限制放牧", "grazing restriction",
     "livestock exclusion", "fencing"],
    ["郁闭度", "冠层覆盖度", "canopy cover", "canopy density", "canopy openness"],
    ["食源植物密度", "food plant density"], ["种群数量", "population size"],
    ["道路建设", "公路", "road construction", "roads"], ["台风", "typhoon", "typhoons"],
]


def _build_syn_index() -> dict[str, str]:
    idx: dict[str, str] = {}
    for group in SYNONYM_GROUPS:
        canon = normalize_name(group[0])
        for word in group:
            idx[normalize_name(word)] = canon
    return idx


SYN_INDEX = _build_syn_index()


def same_key(name: str) -> str:
    """比较用的键：把同一个东西的几种叫法压成同一个词。"""
    key = normalize_name(name)
    return SYN_INDEX.get(key, key)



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
