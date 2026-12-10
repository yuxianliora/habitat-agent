"""持久化验收：写入一条探针 → 换一个新连接 → 读回来。

为什么单独有这个：网页上"看起来存进去了"不算数，重启应用才是真考验。
这个脚本换了连接对象去读，等价于应用重启后的读取，能提前暴露地址错、密码错、权限不足。

跑法：python persist_check.py            # 只验收，保留探针
      python persist_check.py --clean    # 验收完把探针删掉
"""
from __future__ import annotations

import sys
from datetime import datetime

import config
import graph


def main(clean: bool = False) -> int:
    print(config.describe())
    probe_id = "probe_persist"
    store = graph.get_store()
    store.upsert_literature({
        "doc_id": probe_id,
        "title": f"持久化探针 {datetime.now():%Y-%m-%d %H:%M:%S}（可忽略）",
        "source": "probe",
        "verify_status": "pending",
    })
    print("已写入探针")

    # 换一个全新的连接对象去读，模拟"应用重启后的第一次读取"
    fresh = graph.get_store()
    got = fresh.get_literature(probe_id)
    ok = bool(got) and "持久化探针" in (got.get("title") or "")
    print(f"重连后读到：{'是' if ok else '否'}")
    if ok:
        print(f"　标题：{got.get('title')}")

    if clean:
        try:
            if hasattr(fresh, "delete_literature"):
                fresh.delete_literature(probe_id)
                print("探针已删除")
        except Exception as exc:  # noqa: BLE001
            print(f"探针删除失败（不影响结论）：{exc}")

    print("\n结论：" + ("持久化可用，重启不会丢" if ok else "读不回来，别当持久库用"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main("--clean" in sys.argv))
