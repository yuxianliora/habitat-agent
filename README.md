# 海南长臂猿生境修复智能体

输入监测数据 → 查知识图谱 → 输出带证据链的修复决策报告。每条结论都能点回文献原文的某一段某一处字符。

线上地址：<https://jnkhygtcrb7gticp7anwr9.streamlit.app/>

## 它在解决什么

生境修复方案最容易出两类错：一是拿一篇"看起来相关"的文献当依据，其实文献根本不存在或说的是别的物种；二是斑块本来没退化，方案里却堆了一堆工程，钱花了、林子还被扰动。系统把这两件事都做成可执行的门槛：

1. **文献真伪**：Crossref + OpenAlex 双源交叉核对，判为编造的当场丢弃，不进库。
2. **关系可信度**：每条三元组必须带原文逐字引文，引文要能在原文里按字符位置定位；带"可能/或许"的降到 L2，明确的才升 L1。
3. **输出可靠性**：证据关、适宜性关、事实回查三关全过，才写成"正式措施"，否则进"参考意见"。
4. **认知陷阱筛查**：5 条判据拦住"斑块本来达标却上工程""边缘指标直接冒进""措施与生境错配""没有前置条件就上马""高成本低收益"。

## 目录与关键文件

| 文件 | 作用 |
|---|---|
| `app.py` | 四页界面：文献管理 / 图谱审核 / 决策报告 / 评测自检 |
| `pipeline.py` | 八步流水线，带 checkpoint，中断可续 |
| `extract.py` / `llm.py` | 三元组抽取；mock 与真模型两种模式 |
| `verify.py` | 文献五态校验、引文定位、置信度分级、PDF 抓取 |
| `graph.py` / `graph_neo4j.py` | 证据层与知识层；SQLite 与 Neo4j 两种后端 |
| `ontology.yaml` / `ontology.py` | 本体硬约束：7 类实体、7 条关系白名单、别名归一 |
| `report.py` | 报告组装：诊断、正式措施、参考意见、陷阱筛查、结论 |
| `traps.py` | 五条认知陷阱判据 + 措施前置条件表 |
| `search.py` | OpenAlex 自动检索 + 校验 + 摘要入库 |
| `expert.py` | 专家改值留痕、数值区间冲突判定 |
| `eval_extraction.py` | 对人工标注基准集算 P/R/F1 与引文可定位率 |
| `backup.py` | 整库 JSONL 备份，按份数滚动清理 |
| `tests.py` | 21 项验收测试，全绿才算能用 |

## 跑起来

```powershell
$env:PYTHONPATH='E:\pylibs'           # 第三方包装在 E 盘，不占 C 盘
cd 'E:\海南长臂猿生境修复智能体'

python tests.py                        # 21 项验收
python -m streamlit run app.py --server.port 8511   # 本地界面
python eval_extraction.py              # 抽取质量评测
python search.py --query "Hainan gibbon habitat" --limit 5   # 自动检索
python backup.py --keep 14             # 整库备份
```

真模型：在 `.streamlit/secrets.toml` 或环境变量里配 `HABITAT_LLM_BASE / KEY / MODEL`，走 OpenAI 兼容接口（DeepSeek、豆包方舟、本地 vLLM 都行）。默认 mock 模式不花钱。

Neo4j：`E:\neo4j\start.cmd` 启动，bolt 7687，标签前缀 `HR_`。云端没有本机库，自动退回 SQLite。

## 长期使用：把数据放到云端图库

云端应用的文件系统是临时的，重启就清空。要长期积累文献和证据，配一个云端 Neo4j（AuraDB Free 即可），只要三个值：

```toml
# Streamlit 应用 → Settings → Secrets
NEO4J_URI = "neo4j+s://xxxxxxxx.databases.neo4j.io"
NEO4J_USER = "neo4j"
NEO4J_PASSWORD = "xxxxxxxxxxxx"
NEO4J_LABEL_PREFIX = "HR_"
```

配好之后 `config.py` 会自动判定走图数据库（地址不是本机且给了密码就切），侧栏显示"存储：云端图数据库（…）｜重启不丢"，黄色警告消失。地址填错或密码错，界面不会白屏，会退回临时库并把失败原因写在侧栏。

验收别只看网页上"显示出来了"，跑一次：

```powershell
python persist_check.py
```

它写入一条探针、换新连接再读回来，等价于重启后的读取。输出"持久化可用"才算真持久。

## 当前实测数字

- 抽取：P 0.875 / R 0.875 / F1 0.875，引文可定位 100%（12 条全部可定位）
- 文献校验：双源核对后 4/4 通过
- 验收：21 项全部 PASS
- 决策：BWL-01 出 5 条诊断、4 条正式措施；BWL-02 加工程措施被判据拦下

## 已知限制

- 云端演示库是 SQLite，重启清空；真项目请接本机 Neo4j 或托管库。
- 出版社普遍 403，拿不到全文的文献只能按"摘要级证据（上限 L2）"入库，系统不假装成功。
- 云端代码通过临时 CDN 下载，链接失效首屏会报"代码包下载失败"。永久化办法：把源码直接上传进 GitHub 仓库。
- 抽取质量取决于模型；mock 模式只验证流程，不产出真实结论。
