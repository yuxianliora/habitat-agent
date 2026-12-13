r"""在已转文本的 PDF 里按关键词找原句，供人工判定证据卡。

跑法：python v2\find_quotes.py
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
DOC_DIR = ROOT / "docs"

KEYS = [
    "122 个", "122个", "400 m2", "0.5 km",
    "IV=7.57", "7.57%", "IV=14.30", "14.30%", "IV=6.28",
    "272.76", "1 309.02", "1309.02", "6.39%", "64.05%",
    "冠层高度", "最旱月", "年降水量",
    "旱季", "果实", "食源植物", "相对多度",
    "显著", "高于", "低于",
    "择伐", "补植", "廊道", "封育", "改造",
    "56 科", "45 科", "167 种", "99 种",
    "南亚松", "鹅掌柴", "白颜树", "榕",
]


def main() -> None:
    for name in ("2023-0001", "2022-0070"):
        path = DOC_DIR / f"{name}.json"
        pages = json.loads(path.read_text(encoding="utf-8"))
        print(f"\n{'='*70}\n{name}\n{'='*70}")
        for key in KEYS:
            hits = []
            for p in pages:
                flat = p["text"].replace("\n", "")
                for sent in re.split(r"(?<=[。；])", flat):
                    if key in sent and 15 <= len(sent) <= 500:
                        hits.append((p["page"], sent.strip()))
            if not hits:
                continue
            print(f"\n【{key}】{len(hits)} 条")
            for page, sent in hits[:3]:
                print(f"  p{page}: {sent}")


if __name__ == "__main__":
    main()
