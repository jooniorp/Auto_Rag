"""Qwen API 호출(OpenAI 호환 채팅, 리랭크). 모든 채팅은 생각(추론) 끔 + JSON 모드."""
from __future__ import annotations

import json
import time
from typing import Iterator

import httpx

from .settings import Settings

_TIMEOUT = httpx.Timeout(120.0, connect=20.0)


def as_object(data) -> dict:
    """JSON 모드인데도 가끔 [ {...} ] 목록으로 올 때가 있어 객체로 맞춘다."""
    if isinstance(data, list):
        data = next((x for x in data if isinstance(x, dict)), {})
    return data if isinstance(data, dict) else {}


RETRIES = 4
RETRY_STATUS = {429, 500, 502, 503, 504}


def _wait(r: httpx.Response, attempt: int) -> float:
    try:
        return min(float(r.headers.get("retry-after", "")), 10.0)
    except ValueError:
        return 1.5 * (2 ** attempt)  # 1.5, 3, 6초


class QwenClient:
    def __init__(self, s: Settings):
        self.s = s
        self.http = httpx.Client(timeout=_TIMEOUT, headers={"Authorization": f"Bearer {s.api_key}"})
        self.usage_log: list[dict] = []

    def _post(self, url: str, body: dict) -> httpx.Response:
        """429(요청 많음)·5xx면 잠깐 쉬었다 다시(12-10 현장: Agent와 겹쳐 429 발생)."""
        for attempt in range(RETRIES):
            r = self.http.post(url, json=body)
            if r.status_code in RETRY_STATUS and attempt < RETRIES - 1:
                time.sleep(_wait(r, attempt))
                continue
            r.raise_for_status()
            return r
        return r

    def _log(self, step: str, model: str, sec: float, usage: dict | None) -> None:
        self.usage_log.append({"step": step, "model": model, "sec": round(sec, 2), **(usage or {})})

    def chat_json(self, messages: list[dict], model: str, step: str, max_tokens: int = 2000) -> dict:
        body = {
            "model": model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "enable_thinking": False,
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        t = time.time()
        r = self._post(self.s.base_url + "/chat/completions", body)
        j = r.json()
        self._log(step, model, time.time() - t, j.get("usage"))
        return as_object(json.loads(j["choices"][0]["message"]["content"]))

    def chat_json_stream(self, messages: list[dict], model: str, step: str, max_tokens: int = 3000) -> Iterator[str]:
        """조각 문자열을 차례로 돌려준다. 끝나면 usage를 기록한다."""
        body = {
            "model": model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "enable_thinking": False,
            "temperature": 0,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        t = time.time()
        usage = None
        for attempt in range(RETRIES):
            with self.http.stream("POST", self.s.base_url + "/chat/completions", json=body) as r:
                if r.status_code in RETRY_STATUS and attempt < RETRIES - 1:
                    time.sleep(_wait(r, attempt))
                    continue
                r.raise_for_status()
                yield from self._sse(r)
                break
        self._log(step, model, time.time() - t, self._last_usage)

    def _sse(self, r) -> Iterator[str]:
        self._last_usage = None
        if True:
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                j = json.loads(data)
                if j.get("usage"):
                    self._last_usage = j["usage"]
                for ch in j.get("choices", []):
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        yield piece

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        body = {
            "model": self.s.model_rerank,
            "input": {"query": query, "documents": documents},
            "parameters": {"top_n": top_n},
        }
        t = time.time()
        r = self._post(self.s.rerank_url, body)
        j = r.json()
        self._log("rerank", self.s.model_rerank, time.time() - t, j.get("usage"))
        return [(x["index"], x["relevance_score"]) for x in j["output"]["results"]]
