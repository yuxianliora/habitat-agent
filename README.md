# 海南长臂猿生境修复智能体（云端版）

输入一片林地的监测指标，输出**带依据的生境修复决策报告**：退化诊断 → 主导威胁（附证据句与出处）→ 该做 / 先核实再做 / 别做 → 依据 → 数据缺口。

判定全程走离线规则引擎，**每轮不调用大模型、零费用**，同一组输入换人操作结果完全一致，可复现、可审计。数字由规则引擎计算，模型不参与生成。

## 为什么能这样

这个仓库把决策线真正用到的图数据（海南长臂猿的威胁关系、措施连边、证据句与出处）导出成了一个 248 KB 的 SQLite 文件 `data/habitat_graph.db`，随代码一起走。于是部署时不需要 Neo4j、不需要后端服务、不需要任何模型密钥，一台免费托管平台就能跑。

`habitat_agent/local_graph.py` 把 SQLite 包装成与 neo4j driver 同接口的只读对象，因此 `graph_evidence.py`、`run_assessment.py` 一行未改。

## 六步判定（顺序写死，换人跑结果一样）

1. **判退化**：指标对阈值表，判退化类型与等级
2. **定海拔带**：600 米以下 / 600–800 / 800–1300 / 1300 以上，决定这块地该不该投入
3. **查主导威胁**：按退化类型从证据库取威胁证据句，按相关度 + 权重排序
4. **挑措施**：8 条候选措施逐条核对海拔、植被型、连通性、间距、干扰频次等适用条件
5. **判三态**：每条措施只给 ✅推荐 / ⚠️需现场核实 / ❌不推荐
6. **查认知陷阱**：T1 低质量误判、T2 高海拔无效投入、T3 低于适宜带、T4 无病勿修

指标不全时不整单拒答：能判的先判，判不了的列成缺口。

## 目录

```
app.py                      单页对话界面（Streamlit）
habitat_agent/              决策线核心
  rules_engine.py           退化判据、8 条措施适用性、四类陷阱
  nlu.py                    中文口语 → 指标（纯正则，不调模型）
  graph_evidence.py         取威胁与措施证据
  local_graph.py            SQLite 兼容驱动（替代 Neo4j）
  report.py                 生成完整报告与缺口清单
  rules/                    degradation_rules.yaml / measures.yaml / 文献账本
  samples/                  三个对照斑块（易误判 / 不该修 / 重度退化）
data/habitat_graph.db       导出的证据库（实体 1644、文本块 141、文献 17）
scripts/export_graph.py     从 Neo4j 重新导出证据库
```

## 本地运行

```bash
pip install -r requirements.txt
streamlit run app.py
```

## 部署

见 `部署说明.md`。Streamlit Community Cloud 免费版即可：公开应用不限数量，2 核 / 2.7 GB 内存，12 小时无访问会休眠，访问者点一下即可唤醒。

## 更新证据库

在原机器上改完图谱后重导一次：

```bash
python scripts/export_graph.py --out data/habitat_graph.db --env ../graph-rag-agent/.env
git add data/habitat_graph.db && git commit -m "update evidence db"
```

## 已知短板

- 关系级溯源只到文献，未到句级的字符位置
- 图谱中措施存在同义重复（廊桥 / 生态廊桥 / 生态廊道 / 空中天桥），待实体归并
- 食源匮乏、人为干扰两条阈值为课题组暂定值，尚无文献支撑
- 决策结论是参考，不是施工方案；落地前必须现场核实

## 许可

仅用于课题组科研与教学，未经许可不得用于商业用途。
