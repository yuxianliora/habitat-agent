"""整库备份：把证据层和知识层一起吐成一个 JSONL，随时能卸下来。

为什么单独写这个：上一代图谱是"没有备份、删了就没了"，这次不能再犯。
跑法：python backup.py            # 存到 backups/
      python backup.py --keep 30  # 只保留最近 30 份
"""
from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime

import config
import graph
import ontology


def dump(store, out_dir: pathlib.Path, keep: int = 14) -> pathlib.Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"habitat_backup_{stamp}.jsonl"

    rows = {
        "literature": store.list_literature(),
        "entities": store.list_entities(),
        "edges": store.list_edges(),
        "claims": store.list_claims(),
        "surveys": store.list_surveys(),
        "expert_edits": store.list_expert_edits(),
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "header", "ts": stamp,
                            "backend": config.GRAPH_BACKEND,
                            "ontology": {"relations": list(ontology.RELATIONS)},
                            "counts": {k: len(v) for k, v in rows.items()}},
                           ensure_ascii=False) + "\n")
        for table, items in rows.items():
            for it in items:
                f.write(json.dumps({"kind": table, **it}, ensure_ascii=False,
                                   default=str) + "\n")

    olds = sorted(out_dir.glob("habitat_backup_*.jsonl"))
    for p in olds[:-keep] if keep > 0 else []:
        p.unlink(missing_ok=True)
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(config.DATA_DIR.parent / "backups"))
    ap.add_argument("--keep", type=int, default=14)
    args = ap.parse_args()
    store = graph.get_store()
    p = dump(store, pathlib.Path(args.dir), args.keep)
    print(f"备份完成 -> {p}（{p.stat().st_size / 1024:.1f} KB）")


if __name__ == "__main__":
    main()
