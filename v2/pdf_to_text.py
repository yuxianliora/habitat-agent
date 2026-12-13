r"""PDF 转文本，按页保留，供证据卡定位。

跑法：
    python v2\pdf_to_text.py "E:\Users\liora\Desktop\2023-0001.pdf"
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

import fitz  # noqa: E402

DOC_DIR = ROOT / "docs"


def clean_lines(text: str) -> str:
    lines = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        # 页眉页脚：纯数字、第X期、卷期、期刊名重复行
        if re.fullmatch(r"[\d\s\-—–]+", s):
            continue
        if re.fullmatch(r"第?\s*\d+\s*[期卷]", s):
            continue
        if len(s) <= 4 and not re.search(r"[\u4e00-\u9fff]", s):
            continue
        lines.append(s)
    return "\n".join(lines)


def pdf_pages(path: pathlib.Path) -> list[dict]:
    doc = fitz.open(str(path))
    pages = []
    for i, page in enumerate(doc, 1):
        pages.append({"page": i, "text": clean_lines(page.get_text("text"))})
    doc.close()
    return pages


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python v2\\pdf_to_text.py <pdf路径> [更多pdf...]")
        return
    DOC_DIR.mkdir(parents=True, exist_ok=True)
    for arg in sys.argv[1:]:
        p = pathlib.Path(arg)
        if not p.exists():
            print(f"[跳过] 不存在：{p}")
            continue
        pages = pdf_pages(p)
        total = sum(len(x["text"]) for x in pages)
        out = DOC_DIR / (p.stem + ".json")
        out.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n=== {p.name} ===")
        print(f"页数 {len(pages)}｜字符 {total}｜写出 {out}")
        preview = "\n".join(x["text"] for x in pages[:2])[:900]
        print("--- 前两页预览 ---")
        print(preview)


if __name__ == "__main__":
    main()
