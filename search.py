"""文献自动检索（OpenAlex，免费，不需要 key）。

流程：按主题检索 → 拿候选清单（标题/DOI/年份/开放获取 PDF 地址）
      → 逐条过真伪校验（Crossref）→ 通过才下载全文 → 登记入库。
不通过的候选直接丢弃，绝不让编造的文献进库。
"""
from __future__ import annotations

import json
import pathlib
import urllib.error
import urllib.parse
import urllib.request

import config
import verify

OPENALEX = "https://api.openalex.org/works"
UA = "habitat-agent/1.0 (mailto:research@example.org)"


def _get(url: str, timeout: int = 25) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _abstract_from_inverted(inv: dict | None) -> str:
    """OpenAlex 的摘要用倒排索引存，这里还原成一段文字。"""
    if not inv:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        for i in idxs:
            positions.append((i, word))
    return " ".join(w for _, w in sorted(positions))[:2000]


def search_works(query: str, limit: int = 10, from_year: int | None = None,
                 only_open_access: bool = True, page: int = 1,
                 per_page: int | None = None,
                 only_journal: bool = True, sort_by_cited: bool = False) -> list[dict]:
    """按主题检索，返回候选清单。

    page 从 1 开始，用来往后翻：同一个检索词第 1 页永远是同一批，
    第 2、3 页才是新的，所以想持续拿到没见过的文献就得翻页。

    only_journal=True 时只要期刊论文（正文 article 和综述 review），
    预印本、会议摘要、学位论文、数据集、书籍章节一律不取——这些东西
    没经过期刊同行评审，拿来当证据会被评委追着问。
    sort_by_cited=True 时按被引次数从高到低取，先捞学界认可度高的。
    """
    filters = []
    if from_year:
        filters.append(f"from_publication_date:{from_year}-01-01")
    if only_open_access:
        filters.append("is_oa:true")
    if only_journal:
        filters.append("type:article|review")
    params = {
        "search": query,
        "per-page": str(per_page or max(1, min(limit, 25))),
        "page": str(max(1, page)),
        "select": "id,doi,title,publication_year,authorships,open_access,"
                  "best_oa_location,primary_location,type,cited_by_count,"
                  "abstract_inverted_index",
    }
    if sort_by_cited:
        params["sort"] = "cited_by_count:desc"
    if filters:
        params["filter"] = ",".join(filters)
    url = f"{OPENALEX}?{urllib.parse.urlencode(params)}"
    data = _get(url)
    if not data:
        return []

    out = []
    for w in data.get("results", []):
        oa = w.get("open_access") or {}
        best = w.get("best_oa_location") or {}
        src = (w.get("primary_location") or {}).get("source") or {}
        doi = (w.get("doi") or "").replace("https://doi.org/", "")
        out.append({
            "title": (w.get("title") or "").strip(),
            "doi": doi,
            "year": w.get("publication_year") or 0,
            "journal": src.get("display_name") or "",
            "publisher": src.get("host_organization_name") or "",
            "issn": (src.get("issn_l") or ""),
            "authors": [a.get("author", {}).get("display_name", "")
                        for a in (w.get("authorships") or [])][:5],
            "cited_by": w.get("cited_by_count") or 0,
            "type": w.get("type") or "",
            "pdf_url": best.get("pdf_url") or "",
            "landing": best.get("landing_page_url") or "",
            "is_oa": bool(oa.get("is_oa")),
            "abstract": _abstract_from_inverted(w.get("abstract_inverted_index")),
        })
    return out


def search_europepmc(query: str, limit: int = 10) -> list[dict]:
    """Europe PMC：欧洲生物信息研究所的生命科学文献库，动物学、生态学、保护生物学都收。

    和 OpenAlex 互补：长臂猿、灵长类这类论文在这里的覆盖更全。
    接口挂了就返回空清单，不影响别的来源。
    """
    url = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
           + urllib.parse.urlencode({"query": query, "format": "json",
                                     "pageSize": max(1, min(limit, 25)),
                                     "resultType": "lite"}))
    data = _get(url)
    out: list[dict] = []
    for x in ((data or {}).get("resultList") or {}).get("result", []):
        doi = (x.get("doi") or "").strip()
        title = (x.get("title") or "").strip()
        if not title:
            continue
        out.append({
            "title": title,
            "doi": doi,
            "year": int(x["pubYear"]) if str(x.get("pubYear") or "").isdigit() else 0,
            "journal": x.get("journalTitle") or "",
            "publisher": "Europe PMC",
            "cited_by": 0,
            "is_oa": (x.get("isOpenAccess") or "").upper() == "Y",
            "pdf_url": "",
            "source": "Europe PMC",
            "url": ("https://doi.org/" + doi) if doi else
                   ("https://europepmc.org/article/" + (x.get("source") or "MED")
                    + "/" + (x.get("id") or "")),
        })
    return out


def search_semantic(query: str, limit: int = 10, offset: int = 0) -> list[dict]:
    """Semantic Scholar：艾伦人工智能研究所的学术搜索，带一句机器摘要。

    免费但不带钥匙时限制很严，被限流就返回空清单，不影响别的来源。
    offset 用来往后翻页，同一关键词的第 1 批永远是同一批。
    """
    url = ("https://api.semanticscholar.org/graph/v1/paper/search?"
           + urllib.parse.urlencode({"query": query,
                                     "limit": max(1, min(limit, 20)),
                                     "offset": max(0, offset),
                                     "fields": "title,year,venue,citationCount,"
                                               "externalIds,openAccessPdf"}))
    data = _get(url)
    out: list[dict] = []
    for x in (data or {}).get("papers", []):
        ids = x.get("externalIds") or {}
        doi = (ids.get("DOI") or "").strip()
        pdf = ((x.get("openAccessPdf") or {}) or {}).get("url") or ""
        out.append({
            "title": (x.get("title") or "").strip(),
            "doi": doi,
            "year": x.get("year") or 0,
            "journal": x.get("venue") or "",
            "publisher": "Semantic Scholar",
            "cited_by": x.get("citationCount") or 0,
            "is_oa": bool(pdf),
            "pdf_url": pdf,
            "source": "Semantic Scholar",
            "url": ("https://doi.org/" + doi) if doi
                   else f"https://www.semanticscholar.org/paper/{x.get('paperId') or ''}",
        })
    return out


def unpaywall(doi: str, email: str = "openaccess@hainanu.edu.cn") -> dict:
    """Unpaywall：拿论文编号问一句「这篇有没有合法的免费版本」。

    返回 {"is_oa": bool, "pdf": 直链, "landing": 落地页, "host": 托管方}。
    查不到或接口不通就返回空字典，不抛异常。
    """
    doi = (doi or "").strip()
    if not doi:
        return {}
    url = f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi)}?email={email}"
    data = _get(url)
    if not data:
        return {}
    best = data.get("best_oa_location") or {}
    return {
        "is_oa": bool(data.get("is_oa")),
        "pdf": best.get("url_for_pdf") or "",
        "landing": best.get("url_for_landing_page") or best.get("url") or "",
        "host": best.get("host_type") or "",
        "version": best.get("version") or "",
    }


def search_doaj(query: str, limit: int = 10) -> list[dict]:
    """到 DOAJ（开放获取期刊目录）里再搜一遍，专补中文期刊。

    为什么加这一步：OpenAlex 以英文文献为主，中文刊基本收不进去；
    DOAJ 收录的全是开放获取期刊，里面有《野生动物学报》这类中文刊，
    而且文章本身就是免费公开的，点进去能直接下 PDF。
    它对中文关键词是真能匹配的，实测「海南长臂猿」能搜到 11 篇。
    """
    url = ("https://doaj.org/api/search/articles/"
           + urllib.parse.quote(query) + f"?pageSize={max(1, min(limit, 50))}")
    data = _get(url)
    out: list[dict] = []
    for x in (data or {}).get("results", []):
        b = x.get("bibjson") or {}
        doi = ""
        for ident in (b.get("identifier") or []):
            if (ident.get("type") or "").lower() == "doi" and ident.get("id"):
                doi = str(ident["id"]).replace("https://doi.org/", "").strip()
                break
        link = ""
        for lk in (b.get("link") or []):
            if lk.get("url"):
                link = lk["url"]
                if (lk.get("type") or "").lower() == "fulltext":
                    break
        if not doi and not link:
            continue
        out.append({
            "title": (b.get("title") or "").strip(),
            "year": b.get("year") or 0,
            "journal": ((b.get("journal") or {}).get("title") or ""),
            "doi": doi,
            "url": ("https://doi.org/" + doi) if doi else link,
            "lang": (b.get("journal") or {}).get("language") or [],
        })
    return out


def _pdf_link_from_html(html: str, base: str) -> str:
    """很多出版商把 PDF 藏在落地页里，用 citation_pdf_url 元标签指出来。"""
    import re
    m = re.search(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)',
                  html, re.I)
    if not m:
        m = re.search(r'href=["\']([^"\']+\.pdf(?:[?#][^"\']*)?)["\']', html, re.I)
    if not m:
        return ""
    return urllib.parse.urljoin(base, m.group(1))


def download_pdf(url: str, dest: pathlib.Path, max_mb: int = 25) -> tuple[pathlib.Path | None, str]:
    """下载 PDF。限制体积，校验确实是 PDF 再落盘，避免下回一堆 HTML 错误页。

    返回 (路径或 None, 失败原因)，失败原因要给用户看得懂，不能假装成功。
    """
    if not url:
        return None, "无开放获取链接"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            ctype = r.headers.get("Content-Type", "").lower()
            if "pdf" in ctype:
                data = r.read(max_mb * 1024 * 1024)
                if not data.startswith(b"%PDF"):
                    return None, "返回内容不是 PDF"
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                return dest, ""
            if "html" in ctype:
                html = r.read(400 * 1024).decode("utf-8", "ignore")
                link = _pdf_link_from_html(html, r.geturl())
                if not link:
                    return None, "落地页里找不到 PDF 链接（可能要付费或要登录）"
                return download_pdf(link, dest, max_mb)
            return None, f"返回类型是 {ctype or '未知'}"
    except urllib.error.HTTPError as e:
        return None, f"服务器拒绝 {e.code}（多数是出版社反爬或需订阅）"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"网络失败：{e}"


_QUOTE_SYSTEM = """你是学术文献句子翻译助手。把用户给的英文原文句子逐条译成通顺、准确的中文。
要求：
1) 忠实原意，不增不减，不要概括；
2) 物种中文名用通行叫法（Hainan gibbon→海南长臂猿，Nomascus hainanus→海南长臂猿）；
3) 地名用通行中文（Hainan→海南，Bawangling→霸王岭，Limu Mountain→黎母山）；
4) 专业术语用国内文献常用译法（canopy cover→郁闭度，habitat restoration→生境修复，
   food plant→食源植物，corridor→廊道，home range→家域）；
5) 保留数字、单位、年份；
6) 只输出 JSON，不要任何解释。
输出格式：{"translations":[{"i":0,"zh":"中文句子"},{"i":1,"zh":"中文句子"}]}"""


def translate_lines_dbg(lines: list[str]) -> tuple[dict[int, str], str]:
    """把若干条原文句子译成中文，返回 {序号: 中文} 和失败原因。批量一次调用。"""
    if not lines:
        return {}, ""
    try:
        import llm
        if llm.get_llm().mode != "openai":
            return {}, f"当前抽取模式是 {llm.get_llm().mode}，没配模型就不翻译"
        user = "句子列表：\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(lines))
        data = llm.json_chat(_QUOTE_SYSTEM, user, max_tokens=160 + 120 * len(lines))
    except Exception as e:  # noqa: BLE001
        return {}, f"{type(e).__name__}: {e}"
    if not isinstance(data, dict) or not data.get("translations"):
        return {}, f"模型返回里没有 translations 字段：{str(data)[:160]}"
    out: dict[int, str] = {}
    for it in (data.get("translations") or []):
        try:
            i = int(it.get("i"))
            zh = (it.get("zh") or "").strip()
        except (TypeError, ValueError, AttributeError):
            continue
        if zh:
            out[i] = zh
    return out, "" if out else "解析后一条都没拿到"


_PASSAGE_SYSTEM = """你是学术文献段落翻译助手。用户会给若干段英文原文，可能是“前文”“依据句”“后文”三段。
把每一段分别译成通顺、准确、能直接读的中文。
要求：
1) 忠实原意，不增不减不概括，不要合并段落，不要加标题；
2) 逐段对应输出，段的序号不能错；
3) 物种中文名用通行叫法（Hainan gibbon→海南长臂猿，Nomascus hainanus→海南长臂猿，
   gibbon→长臂猿）；
4) 地名用通行中文（Hainan→海南，Bawangling→霸王岭，Changjiang→昌江，Baisha→白沙，
   Dongfang→东方，Limu Mountain→黎母山，Hainan Tropical Rainforest National Park→
   海南热带雨林国家公园）；
5) 专业术语用国内文献常用译法（canopy→林冠层，canopy cover→郁闭度，brachiation→臂行，
   positional behavior→姿势行为，substrate→支撑物，home range→家域，
   food plant→食源植物，corridor→廊道，habitat restoration→生境修复，
   secondary forest→次生林）；
6) 保留数字、单位、年份、经纬度、图表编号；
7) 必须逐句译完：原文有几句话，译文就有几句话，不许省略、不许概括、不许合并句子，
   连“Materials and methods / Study area”这类小标题也要译出来，漏译视为错误；
8) 只输出 JSON，不要任何解释。
输出格式：{"translations":[{"i":0,"zh":"第一段中文"},{"i":1,"zh":"第二段中文"}]}"""


def _split_long(t: str, n: int = 2200) -> list[str]:
    """太长的段落先按句号切开，避免一次请求超出模型输出上限。"""
    t = t or ""
    if len(t) <= n:
        return [t]
    out, buf = [], ""
    for piece in t.replace("? ", "?|").replace("! ", "!|").replace(". ", ".|").split("|"):
        if len(buf) + len(piece) > n and buf:
            out.append(buf)
            buf = piece
        else:
            buf += piece
    if buf:
        out.append(buf)
    return out


def translate_passage_dbg(parts: list[str]) -> tuple[dict[int, str], str]:
    """把“前文/依据句/后文”三段原文各译成中文，一次调用。返回 {序号: 中文} 和失败原因。
    单段过长时内部切块，译文按原顺序拼回去，对外仍是三段。"""
    if not any((p or "").strip() for p in parts):
        return {}, ""
    groups: list[list[str]] = [_split_long(p) for p in parts]
    flat: list[str] = [x for g in groups for x in g if x.strip()]
    if not flat:
        return {}, ""
    try:
        import llm
        if llm.get_llm().mode != "openai":
            return {}, f"当前抽取模式是 {llm.get_llm().mode}，没配模型就不翻译"
        user = "段落列表：\n" + "\n\n".join(f"【{i}】{t}" for i, t in enumerate(flat))
        budget = 400 + int(sum(len(t) for t in flat) * 1.6)
        data = llm.json_chat(_PASSAGE_SYSTEM, user, max_tokens=min(8000, budget))
    except Exception as e:  # noqa: BLE001
        return {}, f"{type(e).__name__}: {e}"
    if not isinstance(data, dict) or not data.get("translations"):
        return {}, f"模型返回里没有 translations 字段：{str(data)[:160]}"
    got: dict[int, str] = {}
    for it in (data.get("translations") or []):
        try:
            i = int(it.get("i"))
            zh = (it.get("zh") or "").strip()
        except (TypeError, ValueError, AttributeError):
            continue
        if zh:
            got[i] = zh
    if not got:
        return {}, "解析后一条都没拿到（可能被输出长度截断，去掉“整块全文”再试一次）"
    out: dict[int, str] = {}
    pos = 0
    for gi, g in enumerate(groups):
        seg = [got.get(pos + k, "") for k in range(len(g))]
        pos += len(g)
        out[gi] = "".join(seg)
    return out, ""


_ZH_SYSTEM = """你是学术文献标题翻译助手。把用户给的英文论文标题逐条译成简洁、准确的中文标题。
要求：
1) 物种中文名用通行叫法（Hainan gibbon→海南长臂猿，Nomascus hainanus→海南长臂猿）；
2) 地名用通行中文（Hainan→海南，Bawangling→霸王岭）；
3) 专业术语用国内文献常用译法（canopy cover→郁闭度，habitat restoration→生境修复，
   food plant→食源植物，corridor→廊道，home range→家域）；
4) 不保留参考文献编号、期刊名；
5) 只输出 JSON，不要任何解释。
输出格式：{"translations":[{"i":0,"zh":"中文标题"},{"i":1,"zh":"中文标题"}]}"""


def translate_titles_dbg(titles: list[str]) -> tuple[dict[int, str], str]:
    """同 translate_titles，但把失败原因一起返回，方便页面上直接告诉用户。"""
    if not titles:
        return {}, ""
    try:
        import llm
        if llm.get_llm().mode != "openai":
            return {}, f"当前抽取模式是 {llm.get_llm().mode}，没配模型就不翻译"
        user = "标题列表：\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
        data = llm.json_chat(_ZH_SYSTEM, user, max_tokens=120 + 90 * len(titles))
    except Exception as e:  # noqa: BLE001
        return {}, f"{type(e).__name__}: {e}"
    if not isinstance(data, dict) or not data.get("translations"):
        return {}, f"模型返回里没有 translations 字段：{str(data)[:160]}"
    out: dict[int, str] = {}
    for it in (data.get("translations") or []):
        try:
            i = int(it.get("i"))
            zh = (it.get("zh") or "").strip()
        except (TypeError, ValueError, AttributeError):
            continue
        if zh:
            out[i] = zh
    return out, "" if out else "解析后一条都没拿到"


def translate_titles(titles: list[str]) -> dict[int, str]:
    """把一批英文标题翻成中文，一次模型调用搞定整批。

    翻译失败不影响入库，只是列表里少个中文名，所以这里吞掉异常。
    """
    return translate_titles_dbg(titles)[0]


def harvest(query: str, limit: int = 10, download: bool = False,
            from_year: int | None = None, store=None, log=print,
            start_page: int = 1, max_pages: int = 6,
            per_page: int = 25, translate: bool = True,
            only_journal: bool = True, sort_by_cited: bool = False) -> dict:
    """检索 + 校验 + 可选下载，返回汇总。

    同一个检索词的第一页结果永远相同，所以这里会一直往后翻页，
    把"库里已经有"的跳过，直到凑够 limit 篇新文献或翻页穷尽为止。
    只有校验通过的条目才会被登记进库；判为编造的直接拒收。
    """
    import graph
    store = store or graph.get_store()
    stats = {"candidates": 0, "scanned": 0, "pages": 0, "verified": 0,
             "suspicious": 0, "hallucinated": 0, "network_failed": 0,
             "downloaded": 0, "download_failed": 0, "abstract_only": 0,
             "duplicate": 0}
    accepted: list[str] = []
    items: list[dict] = []
    dups: list[dict] = []

    # 第一步：翻页，捞出没入库过的新候选
    fresh: list[dict] = []
    seen: set[str] = set()
    for p in range(max(1, start_page), max(1, start_page) + max(1, max_pages)):
        batch = search_works(query, limit=per_page, from_year=from_year,
                             page=p, per_page=per_page,
                             only_journal=only_journal, sort_by_cited=sort_by_cited)
        stats["pages"] += 1
        if not batch:
            log(f"第 {p} 页没有更多结果，停止翻页")
            break
        stats["scanned"] += len(batch)
        log(f"第 {p} 页返回 {len(batch)} 条")
        for c in batch:
            key = (c["doi"].lower() or c["title"].lower().strip())
            if key in seen:
                continue
            seen.add(key)
            existing = store.find_literature(doi=c["doi"], title=c["title"])
            if existing:
                stats["duplicate"] += 1
                dups.append({"title": c["title"], "year": c["year"], "doi": c["doi"],
                             "status": "duplicate", "duplicate_of": existing["doc_id"],
                             "note": f"库里已有（{existing['doc_id']}），跳过，不重复入库"})
                continue
            fresh.append(c)
            if len(fresh) >= limit:
                break
        if len(fresh) >= limit:
            break
    stats["candidates"] = len(fresh)
    log(f"扫过 {stats['scanned']} 条，跳过库里已有 {stats['duplicate']} 条，"
        f"新候选 {len(fresh)} 条")

    # 第二步：把这批新标题翻成中文（一次调用），失败就不翻译，不影响入库
    zh_map: dict[int, str] = {}
    if translate and fresh:
        zh_map = translate_titles([c["title"] for c in fresh])
        stats["translated"] = len(zh_map)
        log(f"标题翻译：{len(zh_map)}/{len(fresh)} 条拿到中文名")

    # 第三步：逐条校验真伪，通过的下载并入库
    for idx, c in enumerate(fresh):
        v = verify.verify_literature({"title": c["title"], "doi": c["doi"], "year": c["year"]})
        status = v["status"]
        stats[status] = stats.get(status, 0) + 1
        item = {"title": c["title"], "title_zh": zh_map.get(idx, ""),
                "year": c["year"], "doi": c["doi"],
                "status": status, "reason": v.get("reason"),
                "title_sim": v.get("title_sim"), "path": "", "note": ""}
        log(f"  [{status}] {c['title'][:60]}（{c['year']}）" + (f" 相似度 {v.get('title_sim')}" if v.get("title_sim") else ""))

        if status not in ("verified", "suspicious"):
            items.append(item)
            continue

        path, fail_reason = None, ""

        if download and status == "verified":
            name = (c["doi"].replace("/", "_") or "auto") + ".pdf"
            dest = pathlib.Path(config.DOC_DIR) / name
            path, fail_reason = download_pdf(c["pdf_url"] or c["landing"], dest)
            if path:
                stats["downloaded"] += 1
                log(f"    已下载 {path.name}")
            else:
                stats["download_failed"] = stats.get("download_failed", 0) + 1
                log(f"    全文取不到：{fail_reason}")
                if c.get("abstract"):
                    base = (c["doi"].replace("/", "_") or "auto")
                    abs_path = pathlib.Path(config.DOC_DIR) / f"{base}.abstract.txt"
                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    head = f"标题：{c['title']}\n年份：{c['year']}\nDOI：{c['doi']}\n来源：OpenAlex 摘要（非全文）\n\n"
                    abs_path.write_text(head + c["abstract"], encoding="utf-8")
                    path = abs_path
                    stats["abstract_only"] = stats.get("abstract_only", 0) + 1
                    log(f"    已入库摘要（摘要级证据，证据强度上限 L2）")

        doc_id = store.upsert_literature({
            "title": c["title"], "title_zh": zh_map.get(idx, ""),
            "doi": c["doi"], "year": c["year"],
            "source": "auto_search", "verify_status": status,
            "verify_reason": v.get("reason"), "title_sim": v.get("title_sim"),
            "path": str(path) if path else None,
        })
        accepted.append(doc_id)
        item["doc_id"] = doc_id
        item["path"] = str(path) if path else ""
        item["note"] = fail_reason or ("已下载全文" if path and str(path).endswith(".pdf") else "")
        items.append(item)

    items.extend(dups)

    log(f"结果：扫过 {stats['scanned']} 条（{stats['pages']} 页），新候选 {stats['candidates']}，"
        f"通过 {stats['verified']}，存疑 {stats['suspicious']}，判为编造 {stats['hallucinated']}，"
        f"重复跳过 {stats['duplicate']}，下载 {stats['downloaded']}，"
        f"取不到全文 {stats['download_failed']}")
    return {"stats": stats, "doc_ids": accepted, "candidates": fresh, "items": items}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="按主题自动检索文献并校验")
    ap.add_argument("--query", required=True)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--from-year", type=int, default=None)
    ap.add_argument("--download", action="store_true", help="对校验通过的开放获取文献下载 PDF")
    a = ap.parse_args()
    harvest(a.query, a.limit, a.download, a.from_year)
