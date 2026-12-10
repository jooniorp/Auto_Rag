"""AutoRAG Agent 호출: 빠른 1차 답 → 더 조사하며 답 수정.

MCP `autorag.ask`는 최종 답만 돌려주므로, 1차 답(preliminary)과 수정(revision)을 받으려고
CLI `autorag search --mode local --json` 출력 스트림을 읽는다(설치된 2.16.3에서 확인).
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from queue import Empty, Queue
from typing import Iterator

from .settings import Settings, autorag_env

_VERIFY_TAIL = re.compile(r"\n+\s*(검증 결과|검증:|Verification)[\s\S]*$")


@dataclass
class AgentEvent:
    kind: str  # progress | preliminary | revision | final | error
    sec: float
    data: dict = field(default_factory=dict)


def clean_answer(text: str) -> str:
    return _VERIFY_TAIL.sub("", text or "").strip()


def _parse_objects(buf: str) -> tuple[list[dict], str]:
    """버퍼에서 완성된 JSON 객체를 꺼낸다(한 줄짜리 progress와 들여쓴 여러 줄 객체가 섞여 옴)."""
    dec = json.JSONDecoder()
    out = []
    i = 0
    while True:
        j = buf.find("{", i)
        if j < 0:
            return out, ""
        try:
            obj, end = dec.raw_decode(buf, j)
        except json.JSONDecodeError:
            return out, buf[j:]
        out.append(obj)
        i = end


class AgentRun:
    def __init__(self, s: Settings, config_path, query: str, top_k: int = 5):
        self.t0 = time.time()
        env = autorag_env(s, config_path)
        node = s.node_bin / "node.exe"
        cli = s.autorag_pkg / "cli" / "index.js"
        self.proc = subprocess.Popen(
            [str(node), str(cli), "search", query, "--mode", "local", "--top-k", str(top_k), "--json"],
            cwd=str(s.ws_dense), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        self.q: Queue = Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        buf = ""
        for line in self.proc.stdout:
            buf += line
            objs, buf = _parse_objects(buf)
            for o in objs:
                self.q.put(o)
        self.proc.wait()
        self.q.put(None)

    def events(self, timeout: float = 900) -> Iterator[AgentEvent]:
        deadline = self.t0 + timeout
        while True:
            try:
                o = self.q.get(timeout=max(1.0, deadline - time.time()))
            except Empty:
                self.stop()
                yield AgentEvent("error", self.elapsed, {"message": f"{timeout:.0f}초 안에 끝나지 않음"})
                return
            if o is None:
                return
            yield self._to_event(o)

    def _to_event(self, o: dict) -> AgentEvent:
        t = o.get("type")
        if t == "progress":
            return AgentEvent("progress", self.elapsed, {"text": o.get("text", "")})
        if t == "preliminary":
            r = o.get("response", {})
            return AgentEvent("preliminary", self.elapsed, {"answer": clean_answer(r.get("answer", "")), "results": r.get("results", [])})
        if t == "revision":
            return AgentEvent("revision", self.elapsed, dict(o.get("revision", {})))
        if o.get("ok") is False or o.get("error"):
            return AgentEvent("error", self.elapsed, {"message": str(o.get("error"))[:300], "code": o.get("code")})
        if "answer" in o:
            return AgentEvent("final", self.elapsed, {"answer": clean_answer(o.get("answer", "")), "results": o.get("results", [])})
        return AgentEvent("progress", self.elapsed, {"text": ""})

    @property
    def elapsed(self) -> float:
        return round(time.time() - self.t0, 1)

    def stop(self) -> None:
        try:
            self.proc.terminate()
        except Exception:
            pass


def build_query(question: str, extract: dict, who: str) -> str:
    """Agent에는 서류 원문 대신 ①에서 뽑은 사실만 넘긴다(개인 서류는 Agent 색인에 없음)."""
    facts = [f"지역: {extract.get('region_used') or extract.get('region') or '미확인'}"]
    if extract.get("age"):
        facts.append(f"나이: {extract['age']}")
    if extract.get("household"):
        facts.append(f"가구: {extract['household']}")
    facts += [str(c) for c in (extract.get("conditions") or [])][:6]
    return f"{question}\n[{who} 상황] " + "; ".join(facts)
