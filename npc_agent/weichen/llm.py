"""One small model interface, for any OpenAI-compatible API."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


class ModelError(RuntimeError):
    """A failed call. `tokens` is what it cost anyway: a reply that cannot be used is still paid for."""

    def __init__(self, message: str, tokens: int = 0):
        super().__init__(message)
        self.tokens = tokens


@dataclass(frozen=True)
class Reply:
    data: dict[str, Any]
    tokens: int


class Model(Protocol):
    def ask(self, size: str, system: str, prompt: str, max_tokens: int) -> Reply:
        """size is "big" or "small". Returns a parsed JSON object and the tokens used."""
        ...


def estimate_tokens(*texts: str) -> int:
    """A deliberately high guess, so a call is only made when the account can cover it."""
    text = "".join(texts)
    wide = len(re.findall(r"[^\x00-\x7f]", text))
    return int(wide * 1.3 + (len(text) - wide) / 2.5) + 20


def parse_json(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(match[0]) if match else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise ModelError("模型没有返回 JSON 对象")
    return data


class ChatModel:
    def __init__(self, base_url: str, api_key: str, big: str, small: str, client: httpx.Client | None = None):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.key = api_key
        self.names = {"big": big, "small": small}
        self.http = client or httpx.Client(timeout=60)

    @classmethod
    def from_env(cls) -> ChatModel | None:
        env = {k: os.environ.get(f"WEICHEN_{k}", "").strip() for k in ("BASE_URL", "API_KEY", "BIG_MODEL", "SMALL_MODEL")}
        if not any(env.values()):
            return None
        if missing := [f"WEICHEN_{k}" for k, v in env.items() if not v]:
            raise ModelError("缺少环境变量：" + "、".join(missing))
        return cls(env["BASE_URL"], env["API_KEY"], env["BIG_MODEL"], env["SMALL_MODEL"])

    def ask(self, size: str, system: str, prompt: str, max_tokens: int) -> Reply:
        body = {
            "model": self.names[size],
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        try:
            res = self.http.post(self.url, json=body, headers={"Authorization": f"Bearer {self.key}"})
            res.raise_for_status()
            data = res.json()
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except httpx.HTTPStatusError as e:
            detail = " ".join(e.response.text.split())[:200].replace(self.key, "***")
            raise ModelError(f"模型接口返回 {e.response.status_code}：{detail}") from e
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as e:
            raise ModelError(f"模型接口出错：{type(e).__name__}") from e
        used = int((data.get("usage") or {}).get("total_tokens") or estimate_tokens(system, prompt, text))
        try:
            return Reply(parse_json(text), used)
        except ModelError as e:
            cut = choice.get("finish_reason") == "length"
            raise ModelError("模型的回答没写完就到了长度上限，请换不输出思考过程的模型" if cut else str(e), used) from e
