"""海南长臂猿生境修复智能体 · 决策线（问诊线）

固定流程，不依赖大模型自由发挥：
    指标输入 -> 判退化 -> 查图谱 -> 判措施适用性 -> 认知陷阱检查 -> 出报告

模块：
    config           路径与规则加载
    rules_engine     退化判据、措施适用条件、认知陷阱判据
    graph_evidence   从 Neo4j 取威胁与措施的真实证据
    report           生成 Markdown / JSON 报告
    run_assessment   命令行入口
"""

__version__ = "1.0.0"
