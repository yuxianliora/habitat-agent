r"""DeepSeek 连通性测试：只验 key 可用、能返回结构化 JSON。不写库。"""
from __future__ import annotations

import json
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
ENV = ROOT / ".env"


def load_env() -> dict:
    out = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def chat(env: dict, messages: list[dict], max_tokens: int = 400) -> dict:
    payload = {
        "model": env.get("DEEPSEEK_MODEL", "deepseek-chat"),
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        env["DEEPSEEK_BASE"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + env["DEEPSEEK_API_KEY"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    env = load_env()
    print("key 尾号：", env["DEEPSEEK_API_KEY"][-6:], "| model:", env.get("DEEPSEEK_MODEL"))
    try:
        data = chat(env, [
            {"role": "system", "content": "只输出 JSON。"},
            {"role": "user", "content": "用 JSON 返回 {\"ok\": true, \"msg\": \"连通\"}"},
        ], max_tokens=60)
    except Exception as e:
        print("[失败]", type(e).__name__, e)
        if hasattr(e, "read"):
            print(e.read().decode("utf-8", "ignore")[:500])
        sys.exit(1)
    content = data["choices"][0]["message"]["content"]
    print("原始返回：", content[:300])
    try:
        print("解析：", json.loads(content))
    except Exception as e:
        print("[JSON 解析失败]", e)
    print("用量：", data.get("usage"))


if __name__ == "__main__":
    main()
