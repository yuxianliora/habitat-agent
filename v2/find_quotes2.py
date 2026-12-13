r"""按关键词在新接入的两篇里找原句，中英文分开切句。"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, "E:/pylibs")

DOC_DIR = ROOT / "docs"

JOBS = [
    ("海南长臂猿栖息地植被类型分类_李哲", "zh", [
        "32 个群系", "13、17", "鹅掌柴", "食源植物群系",
        "低地雨林", "山地雨林", "针叶林", "云雾林",
        "0.5 km", "网格", "面积", "海拔",
        "建议", "恢复", "补植", "廊道", "保护",
    ]),
    ("sciadv.adv4828(1)", "en", [
        "corridor", "restoration", "replant", "planting", "restore",
        "carrying capacity", "energy intake", "energy expenditure",
        "population growth", "reproductive", "birth interval",
        "genetic diversity", "inbreeding",
        "we recommend", "we suggest", "should", "priority",
        "individuals", "groups", "km2", "hectare",
        "food availability", "fruit", "fig",
    ]),
]


def split_sent(flat: str, lang: str) -> list[str]:
    if lang == "zh":
        return [s.strip() for s in re.split(r"(?<=[。；])", flat)]
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", flat)]


def main() -> None:
    for stem, lang, keys in JOBS:
        path = DOC_DIR / f"{stem}.json"
        if not path.exists():
            print(f"[缺] {path}")
            continue
        pages = json.loads(path.read_text(encoding="utf-8"))
        print(f"\n{'='*72}\n{stem}\n{'='*72}")
        for key in keys:
            hits = []
            for p in pages:
                flat = p["text"].replace("\n", " ") if lang == "en" else p["text"].replace("\n", "")
                for sent in split_sent(flat, lang):
                    if key.lower() in sent.lower() and 20 <= len(sent) <= 600:
                        hits.append((p["page"], sent))
            if not hits:
                continue
            print(f"\n【{key}】{len(hits)} 条")
            for page, sent in hits[:2]:
                print(f"  p{page}: {sent}")


if __name__ == "__main__":
    main()
