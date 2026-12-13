# 海南长臂猿生境修复智能体 v2

这是按“证据评价”重做的一版。旧版（上一级目录的 `app.py` 等）保持原样，没有改动；v2 自成一套，可以对照跑。

## 它现在做什么

一句话：**一篇文献进来 → 一张证据卡 → 一条决策边 → 一份有条件的报告。**

- 不是“会引用的问答机器人”，是“会做证据评价的研究助理”。
- 每条结论带九项：结论、PECO、适用条件、效果量、见效时间、成本、风险、把握度、反证。
- 建议分三态：**正式建议 / 参考 / 无证据**。没有证据就写没有证据，并告诉你该搜什么。

## 目录

```
v2/
├─ app.py                 # 一屏界面（Streamlit）
├─ run_demo.py            # 端到端演示：灌数据 → 三关 → 入图 → 出报告
├─ smoke_test.py          # 冒烟测试：核心逻辑 + 页面
├─ core/
│  ├─ config.py           # 路径、阈值、问题规则、措施清单，全集中在这里
│  ├─ schema.py           # 数据契约：证据卡字段、必填校验、把握度规则
│  ├─ store.py            # Neo4j：约束、索引、upsert、带 LIMIT 的查询
│  ├─ gate.py             # 三道关：资料关、证据关、适用关
│  ├─ extract.py          # 文本切句、规则/模型抽证据卡
│  ├─ search_links.py     # 跳转检索器：生成各库检索链接，不抓取
│  ├─ decide.py           # 监测数据 → 问题 → 决策边 → 三态建议
│  └─ report.py           # 九项报告、缺口清单、BibTeX
├─ data/survey.csv        # 监测样例（从旧版复制）
├─ docs/                  # 放你的文献文本/PDF 转出的 txt
└─ reports/               # 生成的报告
```

## 怎么跑

在项目根 `E:\海南长臂猿生境修复智能体` 下打开 PowerShell：

```powershell
$env:PYTHONPATH='E:\pylibs'
python v2\run_demo.py          # 先跑端到端，看报告
python v2\smoke_test.py        # 再跑冒烟测试
streamlit run v2\app.py        # 打开界面
```

Streamlit 如果报 `server.port does not work when global.developmentMode is true`，加一个参数：

```powershell
streamlit run v2\app.py --global.developmentMode false
```

Neo4j 要先启动，端口 7687。密码从环境变量 `NEO4J_PASSWORD` 或上一级的 `.streamlit/secrets.toml` 读。v2 用前缀 `HRV2_`，和旧版的 `HR_` 分开，互不污染。

## 检索通道（按你的要求改过）

界面里只留四个入口：**知网、万方、维普、百度学术**。

- **OpenAlex、Crossref、Google Scholar 已从检索入口撤掉。**
- 自动检索脚本 `find_papers.py`、`find_more.py` 已移到 `archive/`，默认不用。
- Crossref/OpenAlex 只在 `core/gate.py` 后台做 **DOI 真假核验**，不产出检索结果，界面上看不到。
- **为什么不能直接列知网题录**：知网不开放检索接口，也不允许批量抓取。系统只能生成检索式、跳到搜索页，下载由你完成。这不是偷懒，是接口和版权边界。

如果要连 DOI 核验也关掉，英文文献就只能人工签字确认；中文文献本来就只走“题录核验 + 你签字”。

## 三道关，具体卡什么

**第一关 资料关**：DOI 查 Crossref，查不到再查 OpenAlex；网络失败判“待确认”，不判假。中文/灰文献不因为不在 Crossref 就扣分，但必须有题名和年份。

**第二关 证据关**：原话逐字查，机器做；语义两个模型都判“支持”才算过。没配模型时判“待人工”，不伪造“通过”。

**第三关 适用关**：
- PECO 三项：对象是不是海南长臂猿、措施在不在清单、结果指标在不在清单；
- 迁移距离：同斑块 0、同林型 1、同物种不同地点 2、其他物种 3，每级降一档；
- 反证检索：必须记“哪几个库、什么词、几条命中”，缺一项算不完整；
- 把握度：高/中/低/极低，理由逐条写进报告。

**一条硬规则：只有摘要的卡，把握度最高只能到“低”。**

## 七条领域要求，落在哪

| 要求 | 落点 |
|---|---|
| 图谱承载种群、斑块、林型、树种、措施、监测、制度 | `config.PATCHES / GROUPS / TREES / MEASURES / PROBLEM_RULES`，入图在 `store.seed` 段 |
| 每条知识带溯源元数据 | `schema.EvidenceCard` 的标题、年份、样地号、数据时间窗、置信标签；缺一项 `validate_card` 拒收 |
| 核心是“措施—证据—成效”三联 | `store.upsert_decision` 的边：措施→问题，边带指标、条件、效果、成本、风险、证据 ID |
| 用自然语言问，不学 Cypher | 界面一个输入框 + 斑块下拉；第一版输入框只做入口，问题定位靠监测数据 |
| 三种输出 | 结论+证据链、图谱切片（Neo4j Browser）、缺口清单；界面里前两样、第三样都有入口 |
| 争议并列、不调和 | 证据卡可标 `status=conflict`；同一问题多条证据并列展示，报告不写“综合平衡” |
| 四条红线 | 无来源边不生成（`upsert_decision` 必须有 evidence_ids）、推测标 `合理推测`、政策卡强制 `data_window`、0 命中写“没查到”不写“没有” |

## 现在能做什么

- 用演示数据跑通整条链路，三态建议都出得来。
- 用真实监测 CSV 替换 `data/survey.csv`，改 `config.PROBLEM_RULES` 的红线，报告跟着变。
- 用真实文献文本调 `extract.extract_cards`，过三关后入图。
- 界面里驳回一条证据，下次生成就不再用它。

## 接一篇中文期刊 PDF（已跑通）

```powershell
$env:PYTHONPATH='E:\pylibs'
python v2\pdf_to_text.py "E:\Users\liora\Desktop\你的文献.pdf"   # 出 docs/xxx.json（按页）
python v2\find_quotes.py                                        # 按关键词找原句，人工挑
# 把挑中的“锚点原句”写进 v2\ingest_pdf.py 的 CARDS，标好 PECO 和 evidence_role
python v2\ingest_pdf.py                                          # 逐字校验→过第三关→入图→建边
python v2\run_real.py                                            # 出报告（自动排除演示证据）
```

三条硬规矩，写在 `core/schema.py` 里：

- `evidence_role="problem"`：现状调查，只能证明“问题存在”，起始“中”，不拿对照尺子量。
- `evidence_role="recommendation"`：作者建议、没有实施效果数据，**直接判“极低”**。
- `evidence_role="effect"`：真做了措施并测了效果，才可能升到“中/高”。

## 现在还不能做什么

- **中文库自动抓取**：没有合法 API，只做跳转检索，下载靠你手动。
- **图表里的效果量自动抽取**：只抽正文写明的数字，抽不到填“未报告”。
- **多物种复用**：现在只做海南长臂猿、五个生境修复措施。
- **模型语义关**：默认 `mock`，没配 key 时判“待人工”。要真跑，设 `HABITAT_V2_LLM_MODE=openai` 并配 key。
- **自然语言问题解析**：输入框暂时只是入口，不参与计算。

## 下一步（按顺序）

1. 把 `data/survey.csv` 换成真实监测表，核对 `PROBLEM_RULES` 的红线。
2. 拿 10 篇真实文献，跑 `extract_cards`，人工标 30 条证据卡，量抽取准确率。
3. 配一个真实模型 key，把第二关的双模型语义判跑起来。
4. 把 `/docs` 里的真实 PDF 接进来（旧版 `verify.read_document_text` 可直接复用）。
5. 补 30 篇、3 个斑块的金标集，再谈扩物种。
