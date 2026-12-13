r"""用当前图谱里的真实文献出报告，不重建图。

跑法：python v2\run_real.py
"""
from __future__ import annotations

import sys
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, "E:/pylibs")

from core import decide, report          # noqa: E402
from core.store import get_store         # noqa: E402


def doc_stats(store) -> dict:
    return store.doc_stats()


def main() -> None:
    store = get_store()
    patch = store.get_patch("patch:BWL-01")
    row = next(r for r in decide.load_survey() if r["patch_id"] == "BWL-01")
    problems = decide.diagnose(row)
    items = decide.build_items(store, patch, problems, exclude_demo=True)
    coverage = store.coverage()
    gaps = decide.gaps_of(items)
    run_id = "real_" + __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
    md = report.render(patch, row, problems, items, coverage, gaps, run_id,
                       doc_stats=doc_stats(store))
    path = report.save(md, run_id, "BWL-01")
    print(f"报告：{path}\n")
    print(md[:4200])
    print("\n[覆盖]", coverage)
    print("[图库]", store.stats())
    store.close()


if __name__ == "__main__":
    main()
