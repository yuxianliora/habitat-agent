"""文献库页面：一篇一行，能点开看论文、能点开看原文、能删掉。

写这一页之前，文献列表只是一行行文字，点不开也删不掉。这里补上三件事：
1. 每篇都有一个「打开论文」按钮，点了直接到出版社页面——证明它确实存在。
   有 DOI（论文编号）就按编号直达，没有就用标题去百度学术搜。
2. 人工上传的 PDF / 正文，点「看原文」当场就能翻，不用去文件夹里找。
3. 每篇都能删，删完连带它的证据一起清掉，再按剩下的证据重建关系边。

界面上统一把 DOI 叫「论文编号」，因为"数字对象标识符"这种说法没人看得懂。
"""
from __future__ import annotations

import pathlib
import urllib.parse

import streamlit as st

import config
import docget
import pipeline
import verify

# 状态 → 徽章（全中文，不用 pending / suspicious 这类英文）
BADGE = {
    "verified": ("真实文献·已核实", "✅"),
    "user_uploaded": ("人工上传", "📄"),
    "suspicious": ("待复核", "⚠️"),
    "hallucinated": ("判为编造", "❌"),
    "network_failed": ("当时没连上数据库，没核成", "❔"),
    "pending": ("还没校验", "❔"),
}

# 标题里带这些词的，一律当演示合成文本：不能当证据，图谱里也不该有它的边
SYNTHETIC_WORDS = ("合成文本", "演示合成", "示例文本", "synthetic", "虚构")


def _is_synthetic(lit: dict) -> bool:
    title = lit.get("title") or ""
    return any(w in title for w in SYNTHETIC_WORDS)


def _paper_url(lit: dict) -> str:
    """有编号按编号直达，没编号用标题去百度学术搜。"""
    doi = (lit.get("doi") or "").strip()
    if doi:
        return "https://doi.org/" + doi
    return "https://xueshu.baidu.com/s?wd=" + urllib.parse.quote(lit.get("title") or "")


def _deleter(store):
    """找出真正能删文献的那个函数。

    云端存储外面包了一层「写完整库备份到云端」的壳，壳如果没把删除方法转出来，
    就直接钻进壳里面那层去拿；两层都没有，就用 lit_delete 自己连库删。
    """
    fn = getattr(store, "delete_literature", None)
    if callable(fn):
        return fn
    inner = getattr(store, "_inner", None)
    fn = getattr(inner, "delete_literature", None)
    if callable(fn):
        return fn
    import lit_delete
    return lambda doc_id, remove_file=False: lit_delete.delete(store, doc_id, remove_file)


def _save_back(store) -> None:
    """删完把整库状态存回云端，否则一重启这篇又回来了。"""
    flush = getattr(store, "flush_now", None)
    if callable(flush):
        try:
            flush()
            return
        except Exception:  # noqa: BLE001
            pass
    try:
        import graph_snapshot
        graph_snapshot.push()
    except Exception:  # noqa: BLE001
        pass


def _read_text(path: str, limit: int = 20000) -> str:
    try:
        return pathlib.Path(path).read_text(encoding="utf-8", errors="ignore")[:limit]
    except OSError:
        return ""


def _bucket(lit: dict) -> str:
    if _is_synthetic(lit):
        return "可疑"
    path = lit.get("path") or ""
    if not (path and pathlib.Path(path).exists()):
        return "缺正文"
    status = lit.get("verify_status") or ""
    if status == "verified":
        return "真实文献"
    if status == "user_uploaded":
        return "人工上传"
    if status in ("suspicious", "pending", "network_failed"):
        return "待复核/没核实"
    return "可疑"


def _claim_counts(store, doc_id: str) -> tuple[int, int]:
    """返回（证据条数，其中强证据条数）。查不到就当 0。"""
    try:
        claims = store.list_claims(doc_id=doc_id)
    except Exception:  # noqa: BLE001
        return 0, 0
    strong = [c for c in claims if (c.get("evidence_level") or "") == "L1"]
    return len(claims), len(strong)


def render_fulltext(store, lits) -> None:
    # ---- 找全文：固定在站内的检索台，不用学校统一认证，链接不会失效
    _miss = [x for x in lits
             if not ((x.get("path") or "") and pathlib.Path(x["path"]).exists())]
    if _miss:
        st.subheader(f"🔎 找全文：{len(_miss)} 篇还缺正文")
        st.caption("就在这一块里解决：免费的一键抓；要权限的走校园通道；实在不行下好 PDF 拖回来自动补。")
        with st.expander(f"展开检索台（{len(_miss)} 篇待补，点开就是我）", expanded=True):
            st.caption("这些链接只带题名或论文编号，不带登录令牌，所以不会像学校统一认证（authserver 那个）那样失效。"
                       "校园网内知网、万方会直接放行；校外先连学校 VPN。下好 PDF 拖回「二、上传我自己的 PDF」。")
            _labels = {}
            for _x in _miss:
                _nm = (_x.get("title_zh") or _x.get("title") or _x["doc_id"])[:60]
                _labels[f"{_nm}　｜　{(_x.get('doi') or '无编号')}"] = _x
            _pick = st.selectbox("选一篇", list(_labels), key="lit_find_pick")
            _X = _labels.get(_pick) or _miss[0]
            _t = (_X.get("title_zh") or _X.get("title") or "").strip()
            _en = (_X.get("title") or "").strip()
            _doi = (_X.get("doi") or "").strip()
            st.markdown(f"**题名**：{_t or _en or '（没有题名）'}")
            if _en and _en != _t:
                st.caption(_en)
            if _doi:
                st.markdown(f"**论文编号（DOI）**：`{_doi}`")
            st.caption("点哪个都是搜索页，打开后按题名认准，别下错。")
            _qt = urllib.parse.quote(_t or _en or _doi)
            _qd = urllib.parse.quote(_doi or _t or _en)
            k1, k2, k3, k4 = st.columns(4)
            k1.link_button("知网", "https://kns.cnki.net/kns8s/defaultresult/index?kw=" + _qt,
                           use_container_width=True, key=f"find_cnki_{_X['doc_id']}")
            k2.link_button("万方", "https://s.wanfangdata.com.cn/paper?q=" + _qt,
                           use_container_width=True, key=f"find_wf_{_X['doc_id']}")
            k3.link_button("百度学术", "https://xueshu.baidu.com/s?wd=" + _qd,
                           use_container_width=True, key=f"find_bd_{_X['doc_id']}")
            k4.link_button("谷歌学术", "https://scholar.google.com/scholar?q=" + _qd,
                           use_container_width=True, key=f"find_gs_{_X['doc_id']}")
            k5, k6, _, _ = st.columns(4)
            k5.link_button("PMC 免费库", "https://pmc.ncbi.nlm.nih.gov/?term=" + _qd,
                           use_container_width=True, key=f"find_pmc_{_X['doc_id']}")
            if _doi:
                k6.link_button("出版社页面（DOI）", "https://doi.org/" + _doi,
                               use_container_width=True, key=f"find_doi_{_X['doc_id']}")
            st.caption("如果这篇其实有合法免费版，回到上面那篇卡片点「让本站去抓免费全文」，抓到会自动补进库。")

            # ---- 校园通道：不代填密码、不代过认证，只把人送到正确入口
            st.divider()
            st.markdown("**这篇要付费/要机构权限？走校园通道，两步。**")
            st.caption("本站不保存账号、也不代填密码——认证只能在学校的页面上由你本人完成。"
                       "这里只负责把你送到正确的入口；登录一次后浏览器会记着，再回来点上面的链接就是有权限的全文。")
            _PASS = {
                "WebVPN（浏览器版，最省事，不用装插件）": "https://webvpn.hainanu.edu.cn/",
                "CARSI 联邦认证门户（选「海南大学」再选库）": "https://ds.carsi.edu.cn/ds/index.html",
                "图书馆远程访问系统（账号=学号，密码=借书密码）": "http://res.lib.hainanu.edu.cn/",
                "图书馆数据库导航（先挑库再进）": "https://lib.hainanu.edu.cn/",
            }
            _sel = st.radio("选你习惯的那条通道", list(_PASS), key="campus_pass")
            st.link_button(f"① 打开「{_sel}」，用统一身份账号登录", _PASS[_sel],
                           use_container_width=True, key="campus_login")
            st.caption("② 登录成功后：走 CARSI 的，在出版社页面点「Sign in via your institution / 机构登录」→ 搜 "
                       "Hainan University → 跳回学校登录 → 自动落回全文页；"
                       "走 WebVPN 或图书馆远程访问系统的，在通道里的资源列表选中这个库再进（这类通道是地址重写型，"
                       "直接开出版社网址不算走通道，本页链接只用来认题名）。")
            st.caption("拿到 PDF 后拖回「二、上传我自己的 PDF」，系统自动认成这一篇、只补正文，不用手填任何信息。")
            st.caption("⚠️ 学校旧的统一认证跳转（authserver.hainanu.edu.cn）已经 404 作废，别从那儿进；"
                       "直接从上面四个入口之一是唯一还通的路。")

            _doi_docs = [x for x in _miss if (x.get("doi") or "").strip()]
            if _doi_docs:
                st.divider()
                _bm = st.session_state.pop("lit_grab_all_msg", "")
                if _bm:
                    (st.success if _bm[0] == "ok" else st.warning)(_bm[1])
                if st.button(f"⚡ 一键抓这 {len(_doi_docs)} 篇的免费全文（站内完成，不用跳出去）",
                             key="lit_grab_all", use_container_width=True,
                             help="逐篇问 Unpaywall 和开放获取库有没有合法免费版；有就下载存进库，"
                                  "没有就留给你，用下面的搜索入口或学校 VPN 下一次、拖回来上传。"):
                    _bar = st.progress(0.0, text="准备开始……")
                    _ok, _fails, _n = 0, [], len(_doi_docs)
                    for _i, _x in enumerate(_doi_docs, 1):
                        _d = _x["doc_id"]
                        _dx = (_x.get("doi") or "").strip()
                        try:
                            _data, _used, _err = docget.grab_for(_dx)
                        except Exception as _ex:  # noqa: BLE001
                            _data, _used, _err = None, "", f"{type(_ex).__name__}: {_ex}"
                        if _data:
                            _suf = ".pdf" if _data[:4] == b"%PDF" else ".txt"
                            _dst = config.DOC_DIR / f"{_d}{_suf}"
                            _dst.write_bytes(_data)
                            store.upsert_literature({
                                "doc_id": _d,
                                "title": _x.get("title") or _d,
                                "doi": _dx, "year": _x.get("year") or 0,
                                "source": _x.get("source") or "auto_download",
                                "verify_status": _x.get("verify_status") or "verified",
                                "verify_reason": _x.get("verify_reason") or "正文由本站自动抓取",
                                "path": str(_dst),
                                "file_hash": verify.file_sha256(_dst),
                                "title_sim": _x.get("title_sim") or 0,
                            })
                            _ok += 1
                        else:
                            _nm = (_x.get("title_zh") or _x.get("title") or _d)[:36]
                            _fails.append(f"{_nm}：{(_err or '没有免费版')[:60]}")
                        _bar.progress(_i / _n, text=f"已查 {_i}/{_n} 篇，抓到 {_ok} 篇")
                    _bar.empty()
                    _save_back(store)
                    _txt = f"抓到 {_ok} 篇，已存进库，去「五、运行抽取流水线」就能抽证据。"
                    if _fails:
                        _txt += (f" 另外 {len(_fails)} 篇没有合法免费版（出版社要订阅，机器下不了）。"
                                 "这些用下面的搜索入口，校园网或 VPN 下好 PDF，"
                                 "拖回「二、上传我自己的 PDF」会自动认成同一篇、只补正文。\n\n- "
                                 + "\n- ".join(_fails[:8]))
                    st.session_state["lit_grab_all_msg"] = ("ok" if _ok else "info", _txt)
                    st.rerun()




def render(store) -> None:
    lits = store.list_literature()
    if not lits:
        st.info("库里还没有文献。上面检索或上传之后，这里会一篇一行列出来。")
        return

    msg = st.session_state.pop("lit_msg", "")
    if msg:
        st.success(msg)

    total = len(lits)
    buckets: dict[str, int] = {}
    for _x in lits:
        _b = _bucket(_x)
        buckets[_b] = buckets.get(_b, 0) + 1
    n_real, n_up = buckets.get("真实文献", 0), buckets.get("人工上传", 0)
    n_bad = buckets.get("可疑", 0)
    parts = [f"真实文献 {n_real} 篇", f"人工上传 {n_up} 篇"]
    for _k in ("待复核/没核实", "缺正文", "可疑"):
        if buckets.get(_k):
            parts.append(f"{_k} {buckets[_k]} 篇")
    st.markdown(f"**库里共 {total} 篇**：" + "　".join(parts))
    if n_bad:
        st.caption(f"「可疑」{n_bad} 篇是演示用的合成文本，不能当证据，建议删掉。")
    st.caption("状态一句话：**待复核**=身份没查清（真论文，但没核实过）　**可疑**=内容来路不正（机器编的样例）　"
               "**缺正文**=真论文、核实了，但没有 PDF 进库")
    with st.expander("「待复核」和「可疑」到底差在哪（点开，10 秒看完）"):
        st.markdown(
            "| | **待复核 / 没核实** | **可疑** |\n"
            "|---|---|---|\n"
            "| 是什么 | 文献本身是真论文（有编号、期刊、年份或 PDF），只是**没能自动核实身份** | 内容**不是真论文**，是机器编的演示样例 |\n"
            "| 怎么判成这类 | 正文在，但状态是「可疑记录（标题和库里差得多）」「没校验过」「当时没连上数据库」 | 标题里带“合成文本”“演示合成”“示例文本”“synthetic”“虚构” |\n"
            "| 能不能留 | 能留：核实过了就能进图谱、抽证据 | 不能留：会污染图谱、统计和报告 |\n"
            "| 怎么办 | 点卡片上的「当时怎么判的」→「打开论文」核实，确认后重跑校验变成「真实文献」 | 直接删，不用犹豫 |")
        st.markdown("**一句话记法**：待复核 = 身份没查清；可疑 = 内容来路不正。")
        st.caption("还有第三类 **缺正文**：真论文、也核实了，只是没有 PDF 进库，抽不出证据——"
                   "去上面「🔎 找全文」补正文就行，和质量无关。"
                   "筛选里的「需要处理（待复核 / 缺正文 / 可疑）」就是这三类合起来。")

    c1, c2 = st.columns([2, 3])
    kw = c1.text_input("按题目筛（留空看全部）", value="", key="lit_kw")
    only = c2.radio("只看", ["全部", "需要处理（待复核 / 缺正文 / 可疑）",
                             "真实文献", "人工上传", "待复核/没核实",
                             "缺正文（待下载）", "可疑"],
                    horizontal=True, key="lit_only")

    if kw.strip():
        k = kw.strip().lower()
        lits = [x for x in lits
                if k in ((x.get("title") or "") + " " + (x.get("title_zh") or "")).lower()]
    if only != "全部":
        if only.startswith("需要处理"):
            lits = [x for x in lits if _bucket(x) not in ("真实文献", "人工上传")]
        else:
            key = "缺正文" if only.startswith("缺正文") else only
            lits = [x for x in lits if _bucket(x) == key]
    if only.startswith("缺正文"):
        st.caption(f"**{len(lits)} 篇还缺正文**，这就是你的待办清单："
                   "每篇点「让本站去抓免费全文」，抓不到的用「打开论文」或「用学校账号下」，"
                   "下好拖进「二、上传我自己的 PDF」。")

    if not lits:
        st.info("按这个条件一篇都没筛到，把筛选放宽一点。")
        return

    st.caption("每篇三个按钮：**打开论文**（当场证明这篇是真的）、**看原文**（PDF 直接在页面里翻）、"
               "**下载**（文件存在本站，点一下就得，别人点也不会失败）。"
               "还只有题录的，按钮是「让本站去抓免费全文」，抓到了自动补进库。"
               "删除要连点两下：先点删除，再点确认。")

    for lit in lits:
        doc_id = lit["doc_id"]
        zh = (lit.get("title_zh") or "").strip()
        en = (lit.get("title") or "").strip()
        doi = (lit.get("doi") or "").strip()
        synthetic = _is_synthetic(lit)
        label, icon = BADGE.get(lit.get("verify_status") or "", ("状态未知", "•"))
        if synthetic:
            label, icon = "演示合成文本·不能当证据", "🚫"

        path = lit.get("path") or ""
        file_ok = bool(path) and pathlib.Path(path).exists()
        is_pdf = file_ok and path.lower().endswith(".pdf")
        n_claim, n_strong = _claim_counts(store, doc_id)

        with st.container(border=True):
            st.markdown(f"#### {icon} {zh or en}")
            if zh and en:
                st.caption(en)

            bits = [label]
            if lit.get("year"):
                bits.append(f"{lit['year']} 年")
            bits.append(f"证据 {n_claim} 条（强证据 {n_strong} 条）" if n_claim
                        else "还没抽过证据，对图谱没贡献")
            bits.append("有正文，能抽证据" if file_ok else "只有题录（没正文，抽不出证据）")
            st.caption("　·　".join(bits))
            if not file_ok:
                st.caption("　为什么没正文：出版社要订阅才能看，系统只下免费的合法版本，不下盗版。"
                           "补法有两个：点右边「让本站去抓免费全文」让服务器替你下；"
                           "或者点「打开论文」用学校权限下载 PDF，回来拖进「二、上传我自己的 PDF」。")

            if doi:
                st.caption(f"论文编号：`{doi}`")
            else:
                st.caption("论文编号：库里没记，用标题去百度学术搜")
            reason = (lit.get("verify_reason") or "").strip()
            if reason:
                st.caption(f"当时怎么判的：{reason}")

            b1, b2, b3 = st.columns([1, 1, 1])
            b1.link_button("打开论文 ↗", _paper_url(lit), use_container_width=True,
                           key=f"open_url_{doc_id}")
            if file_ok:
                b2.button(("看原文 PDF" if is_pdf else "看正文原文"), key=f"show_{doc_id}",
                          use_container_width=True, on_click=_toggle, args=(doc_id,))
            else:
                b2.button("没有正文", disabled=True, use_container_width=True,
                          key=f"nofull_{doc_id}",
                          help="这篇只登记了题录：题目、作者、年份、编号都有，就是没有正文。"
                               "点左边「打开论文」用学校权限下 PDF，回来拖进上传框就有正文了。")

            if synthetic:
                st.warning("这是演示用合成文本，留着会被当成证据，删掉它。")

            # 第三个按钮位：有文件就给本站直发的下载，没文件就让本站去抓
            if file_ok:
                try:
                    size = pathlib.Path(path).stat().st_size
                except OSError:
                    size = 0
                if 0 < size < docget.MAX_BYTES:
                    b3.download_button(
                        "⬇ 下载（本站直发）",
                        data=pathlib.Path(path).read_bytes(),
                        file_name=pathlib.Path(path).name,
                        mime="application/pdf" if is_pdf else "text/plain",
                        use_container_width=True, key=f"dl_{doc_id}",
                        help="文件已经存在本站服务器上，点一下直接给你，"
                             "不经过出版社，所以不会出现「下载失败」。")
                else:
                    b3.caption("文件太大，没做站内直发")
            elif doi:
                if b3.button("🔎 让本站去抓免费全文", key=f"grab_{doc_id}",
                             use_container_width=True,
                             help="本站去问 Unpaywall 这篇有没有合法的免费版本，有就替你下来存进库里。"):
                    with st.spinner("正在问有没有免费版本，并下载……"):
                        data, used, err = docget.grab_for(doi)
                    if data:
                        suffix = ".pdf" if data[:4] == b"%PDF" else ".txt"
                        dst = config.DOC_DIR / f"{doc_id}{suffix}"
                        dst.write_bytes(data)
                        store.upsert_literature({
                            "doc_id": doc_id,
                            "title": lit.get("title") or doc_id,
                            "doi": doi, "year": lit.get("year") or 0,
                            "source": lit.get("source") or "auto_download",
                            "verify_status": lit.get("verify_status") or "verified",
                            "verify_reason": lit.get("verify_reason") or "正文由本站自动抓取",
                            "path": str(dst),
                            "file_hash": verify.file_sha256(dst),
                            "title_sim": lit.get("title_sim") or 0,
                        })
                        _save_back(store)
                        st.session_state[f"grab_msg_{doc_id}"] = (
                            "ok", f"抓到并存进库了（{len(data)//1024} KB，来源 {used[:60]}）。"
                                  "这篇现在有正文，去「五、运行抽取流水线」就能抽证据。")
                    else:
                        st.session_state[f"grab_msg_{doc_id}"] = (
                            "fail", f"没抓到：{err}。这一步机器过不去——PMC 有人机校验、"
                                    "出版社有防盗链，只能人来做：点「打开论文」用学校权限下载 PDF，"
                                    "回来拖进上面「二、上传我自己的 PDF」，系统会自动认成这一篇、只补正文。")
                    st.rerun()
            else:
                b3.caption("没有论文编号，站内抓不了")

            gmsg = st.session_state.get(f"grab_msg_{doc_id}")
            if gmsg:
                kind, text = gmsg
                if kind == "ok":
                    st.success(text)
                else:
                    st.error(text)

            # 机器下不了的，给两条人工通道：PMC 免费全文页、学校图书馆门户
            if not file_ok:
                q = doi or lit.get("title") or ""
                j1, j2 = st.columns(2)
                j1.link_button(
                    "🔗 去 PMC 找免费全文 ↗",
                    "https://pmc.ncbi.nlm.nih.gov/?term=" + urllib.parse.quote(q),
                    use_container_width=True, key=f"pmc_{doc_id}",
                    help="PMC 是美国国立医学图书馆的免费全文库，不要学校权限。"
                         "打开后点文章题目，页面右上角有 PDF 按钮，人点一次就能下。")
                j2.link_button(
                    "🏫 去知网/百度学术按题名找 ↗",
                    "https://kns.cnki.net/kns8s/defaultresult/index?kw="
                    + urllib.parse.quote((zh or en or q)[:80])
                    if zh else
                    "https://xueshu.baidu.com/s?wd=" + urllib.parse.quote((en or q)[:80]),
                    use_container_width=True, key=f"lib_{doc_id}",
                    help="校园网内直接下；校外先连学校 VPN。若学校统一认证页报 404（authserver 那个），"
                         "别点旧入口，直接在 cnki.net 或百度学术搜题名。")

            _bk = _bucket(lit)
            if _bk == "待复核/没核实":
                if st.button("🔁 重新核实这篇（联网问 Crossref / OpenAlex）", key=f"reverify_{doc_id}",
                             use_container_width=True,
                             help="拿题名和论文编号去问国际学术登记库：命中就升级成「真实文献」，"
                                  "查不到就说明这篇的身份确实有问题。"):
                    with st.spinner("正在联网核对题名和编号……"):
                        try:
                            _r = verify.verify_literature({
                                "title": en or zh, "doi": doi,
                                "year": lit.get("year") or 0})
                        except Exception as _e:  # noqa: BLE001
                            _r = {"status": "network_failed",
                                  "reason": f"{type(_e).__name__}: {_e}", "title_sim": 0}
                    store.upsert_literature({
                        "doc_id": doc_id,
                        "title": lit.get("title") or en or zh or doc_id,
                        "doi": doi, "year": lit.get("year") or 0,
                        "source": lit.get("source") or "unknown",
                        "path": lit.get("path") or "",
                        "file_hash": lit.get("file_hash") or "",
                        "verify_status": _r.get("status"),
                        "verify_reason": _r.get("reason"),
                        "title_sim": _r.get("title_sim") or 0,
                    })
                    _save_back(store)
                    st.session_state["lit_msg"] = (
                        "核实完成：" + ("已升级为「真实文献」。" if _r.get("status") == "verified"
                                        else f"结果「{_r.get('status')}」——{_r.get('reason')}"))
                    st.rerun()

            _stage = st.session_state.get(f"del_stage_{doc_id}", 0)
            if _stage == 0:
                if st.button("🗑 删除这篇（连正文、证据一起删）", key=f"del_{doc_id}"):
                    st.session_state[f"del_stage_{doc_id}"] = 1
                    st.rerun()
            else:
                st.warning("删了就找不回来。确定删掉这篇吗？")
                c1, c2 = st.columns(2)
                if c1.button("确认删除", key=f"delok_{doc_id}", type="primary"):
                    res = _deleter(store)(doc_id, remove_file=True)
                    if res.get("ok"):
                        try:
                            n_edge = pipeline.rebuild_edges(store)
                        except Exception:  # noqa: BLE001
                            n_edge = -1
                        _save_back(store)
                        st.session_state["lit_msg"] = (
                            f"已删除《{res.get('title') or doc_id}》，连带清掉 "
                            f"{res.get('claims', 0)} 条证据、{res.get('chunks', 0)} 个切块；"
                            + (f"关系边重建后剩 {n_edge} 条。" if n_edge >= 0
                               else "关系边没重建成功。")
                        )
                    else:
                        st.session_state["lit_msg"] = f"没删成：{res.get('reason') or res.get('msg')}"
                    st.session_state[f"del_stage_{doc_id}"] = 0
                    st.rerun()
                if c2.button("取消", key=f"delno_{doc_id}"):
                    st.session_state[f"del_stage_{doc_id}"] = 0
                    st.rerun()

            if st.session_state.get(f"open_{doc_id}") and file_ok:
                if is_pdf:
                    try:
                        st.pdf(path, height=620)
                    except Exception as e:  # noqa: BLE001
                        st.error(f"PDF 打不开（{type(e).__name__}）。文件在：{path}")
                else:
                    st.text_area("正文原文", _read_text(path), height=320,
                                 disabled=True, key=f"ta_{doc_id}")


def _toggle(doc_id: str) -> None:
    key = f"open_{doc_id}"
    st.session_state[key] = not st.session_state.get(key, False)
