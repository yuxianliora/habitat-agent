import sys

sys.path.insert(0, r"E:\海南长臂猿生境修复智能体\v2")
sys.path.insert(0, r"E:\pylibs")

from core.store import L, get_store

s = get_store()
rows = s._run(f"MATCH (e:{L('Evidence')}) RETURN e.status AS st, count(*) AS n")
for r in rows:
    print(r)
s.close()
