"""轻量模型客户端。只依赖标准库，不跟旧版 llm.py 耦合。

mock 模式不联网，返回 None，让调用方走“待人工”分支，而不是伪造一个“通过”。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import config


def available() -> bool:
    return config.LLM_MODE == "openai" and bool(config.LLM_API_KEY)


def chat_text(system: str, user: str, max_tokens: int = 800) -> str | None:
    if not available():
        return None
    payload = {
        "model": config.LLM_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        config.LLM_BASE_URL.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.LLM_API_KEY}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=config.LLM_TIMEOUT) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return body["choices"][0]["message"]["content"]
    except Exception as e:  # 网络/额度/格式错误都返回 None，由调用方标“未完成”
        print(f"[warn] 模型调用失败：{e}")
        return None


def _extract_json(text: str) -> dict | None:
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return None


def chat_json(system: str, user: str, max_tokens: int = 800) -> dict | None:
    return _extract_json(chat_text(system, user, max_tokens) or "")
