"""服务器替人下 PDF。

为什么要有这个模块：出版社的 PDF 链接在国内打浏览器直接点，经常下到一半断，
浏览器只报一句「下载失败」，评审现场就卡住了。同一个链接，服务器（在境外）去取
基本都能成，所以让服务器下、下完在本站直接发给用户，人就不用跟出版社的网络较劲。

本模块只做两件事：
1. fetch_pdf(url)：把这个网址的 PDF 取回来（带浏览器的身份头，跟随跳转，
   校验取到的确实是 PDF 而不是错误页）。
2. grab_for(doi)：先问 Unpaywall 这篇有没有合法的免费版本，有就去取。
取不到就老实返回原因，不静默失败、不装作成功。
"""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 40 * 1024 * 1024  # 单篇上限 40MB，防止误抓到超大文件把内存吃满

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def fetch_pdf(url: str, timeout: int = 45) -> tuple[bytes | None, str]:
    """把网址上的 PDF 取回来。成功返回 (字节, "")，失败返回 (None, 原因)。"""
    url = (url or "").strip()
    if not url:
        return None, "没有可用的下载网址"
    parts = urllib.parse.urlsplit(url)
    headers = {
        "User-Agent": UA,
        "Accept": "application/pdf,*/*",
        # 出版社普遍查来源：带上它自己的站点当来源，就不会被当成盗链拒掉
        "Referer": f"{parts.scheme}://{parts.netloc}/",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return None, "出版社拒绝了（要订阅或校园网才能下）"
        if e.code == 404:
            return None, "这个网址上没有文件了（404）"
        return None, f"出版社那边报错（HTTP {e.code}）"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, f"网络没连上：{type(e).__name__}"

    if len(data) > MAX_BYTES:
        return None, "文件太大（超过 40MB），没有取"
    if not data[:5].startswith(b"%PDF"):
        if "html" in ctype or data[:200].lower().lstrip().startswith(b"<!doctype"):
            return None, "拿回来的是网页不是 PDF（这个链接是预览页，需要再点一次下载）"
        return None, "取回来的不是 PDF 文件"
    return data, ""


def _all_pdf_urls(doi: str, email: str = "openaccess@hainanu.edu.cn") -> list[str]:
    """问 Unpaywall 要全部免费位置，按可靠度排好。

    best_oa_location 只给一个，有时候正好是空的（比如 PMC 只有仓库版、
    没有直接 PDF 链接），所以把 oa_locations 全过一遍，宁多试几个。
    """
    url = f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi)}?email={email}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = __import__("json").loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return []

    out: list[str] = []
    locs = list(data.get("oa_locations") or [])
    best = data.get("best_oa_location")
    if best:
        locs.insert(0, best)
    for loc in locs:
        for key in ("url_for_pdf", "url"):
            u = (loc or {}).get(key) or ""
            if not u:
                continue
            # 期刊主页只有预览，别拿它当 PDF 试
            if key == "url" and not u.lower().endswith(".pdf"):
                continue
            if u not in out:
                out.append(u)
    return out


def _resolve_pmc_dir(url: str) -> str:
    """PMC 的 /articles/PMCxxxx/pdf/ 是个目录页，里面才是真正的 .pdf。"""
    if "/pmc" not in url.lower() or not url.rstrip("/").endswith("/pdf"):
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read(400000).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return ""
    import re
    m = re.search(r'name="citation_pdf_url"\s+content="([^"]+)"', html)
    if not m:
        m = re.search(r'href="([^"]+\.pdf)"', html)
    if not m:
        return ""
    # 相对地址必须相对当前页拼，不能直接挂到域名根上
    return urllib.parse.urljoin(url, m.group(1))


def fetch_epmc_text(doi: str) -> tuple[str, str]:
    """Europe PMC 的全文 XML。出版社挡机器、PMC 要人机校验时，这条路能走通。

    返回 (正文, 用的网址)。同时把 PMID/PMCID 一起查出来，正文取不到就返回空。
    """
    import json
    import re

    doi = (doi or "").strip()
    if not doi:
        return "", ""
    q = urllib.parse.quote(f'DOI:"{doi}"')
    api = ("https://www.ebi.ac.uk/europepmc/webservices/rest/search?query="
           + q + "&format=json&resultType=core")
    try:
        req = urllib.request.Request(api, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=40) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return "", ""
    res = (data.get("resultList") or {}).get("result") or []
    pmcid = ""
    for it in res:
        if it.get("pmcid"):
            pmcid = it["pmcid"]
            break
    if not pmcid:
        return "", ""

    xml_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
    try:
        req = urllib.request.Request(xml_url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            xml = r.read().decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return "", ""

    t = re.search(r"<article-title>(.*?)</article-title>", xml, re.S)
    title = re.sub(r"<[^>]+>", "", t.group(1)).strip() if t else ""
    body = re.search(r"<body>(.*?)</body>", xml, re.S)
    src = body.group(1) if body else xml
    src = re.sub(r"<title>(.*?)</title>",
                 lambda m: "\n\n## " + re.sub(r"<[^>]+>", "", m.group(1)) + "\n",
                 src, flags=re.S)
    src = re.sub(r"</(p|sec|fig|table-wrap|list-item|abstract)>", "\n\n", src)
    text = re.sub(r"<[^>]+>", " ", src)
    text = html.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if len(text) < 2000:
        return "", ""
    return f"{html.unescape(title)}\n\n{text}", xml_url


def grab_for(doi: str, fallback_url: str = "") -> tuple[bytes | None, str, str]:
    """按论文编号找合法的免费正文并取回来。

    顺序：先按 Unpaywall 给的免费 PDF 位置逐个试；都不行再走 Europe PMC 的
    全文 XML（这条路没有人机校验，PMC 收录的论文基本都能拿到纯文本）。
    返回 (内容, 实际用的网址, 失败原因)。
    """
    doi = (doi or "").strip()
    last = "库里没记论文编号，找不到确定的免费版本"
    if doi:
        urls = _all_pdf_urls(doi)
        urls.append(f"https://doi.org/{doi}")
        last = "这篇出版社没开放免费版本"
        for u in urls:
            target = _resolve_pmc_dir(u) or u
            if target != u:
                u = target
            if not u.lower().endswith(".pdf") and "/pdf" not in u.lower() \
                    and not u.startswith("https://doi.org/"):
                continue
            data, err = fetch_pdf(u)
            if data:
                return data, u, ""
            last = err

        text, used = fetch_epmc_text(doi)
        if text:
            return text.encode("utf-8"), used, ""

    if fallback_url:
        data, err = fetch_pdf(fallback_url)
        if data:
            return data, fallback_url, ""
        last = err
    return None, "", last
