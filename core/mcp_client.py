"""AutoRAG MCP 서버(autorag-mcp)와 stdio JSON-RPC로 대화한다.

Windows에서 asyncio 하위 프로세스 대신, 별도 스레드가 stdout을 줄 단위로 읽는다(12-09 검증 방식).
"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from queue import Empty, Queue

from .settings import Settings, autorag_env


class MCPError(RuntimeError):
    pass


class MCPClient:
    def __init__(self, s: Settings, config_path: Path, agent: bool = True, cwd: Path | None = None):
        env = autorag_env(s, config_path)
        env["AUTORAG_MCP_READ_ONLY"] = "1"
        if agent:
            env["AUTORAG_MCP_AGENT"] = "1"
        node = s.node_bin / "node.exe"
        entry = s.autorag_pkg / "mcp" / "index.js"
        self.proc = subprocess.Popen(
            [str(node), str(entry)],
            cwd=str(cwd or s.ws_dense),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self._lock = threading.Lock()
        self._next_id = 0
        self._waiters: dict[int, Queue] = {}
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._initialize()

    # --- 내부 ---
    def _read_loop(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            q = self._waiters.get(msg.get("id"))
            if q is not None:
                q.put(msg)
        # 서버가 죽으면(stdout 끝) 기다리던 요청을 시간 초과까지 붙잡지 않고 바로 실패시킨다
        for q in list(self._waiters.values()):
            q.put({"error": "autorag-mcp 프로세스가 종료됨"})

    def _send(self, payload: dict) -> None:
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _request(self, method: str, params: dict, timeout: float) -> dict:
        if self.proc.poll() is not None:
            raise MCPError(f"autorag-mcp 프로세스가 종료됨(exit {self.proc.returncode})")
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            q: Queue = Queue()
            self._waiters[rid] = q
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            msg = q.get(timeout=timeout)
        except Empty as e:
            raise MCPError(f"{method} 응답 없음({timeout:.0f}초)") from e
        finally:
            self._waiters.pop(rid, None)
        if "error" in msg:
            raise MCPError(str(msg["error"]))
        return msg["result"]

    def _initialize(self) -> None:
        self._request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "welfare-librarian", "version": "0.1"},
            },
            timeout=60,
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    # --- 공개 ---
    def call(self, tool: str, arguments: dict, timeout: float = 120) -> dict:
        res = self._request("tools/call", {"name": tool, "arguments": arguments}, timeout)
        data = res.get("structuredContent")
        if data is None:
            text = "".join(c.get("text", "") for c in res.get("content", []))
            data = json.loads(text) if text.strip().startswith("{") else {"text": text}
        if res.get("isError") or data.get("ok") is False:
            raise MCPError(json.dumps(data, ensure_ascii=False)[:500])
        return data

    def search(self, query: str, top_k: int = 20, datasource_ids: list[str] | None = None) -> list[dict]:
        t = time.time()
        args = {"query": query, "topK": top_k, "includeFullContent": True}
        if datasource_ids:
            args["datasourceIds"] = datasource_ids
        data = self.call("autorag.search", args)
        self.last_search_sec = time.time() - t
        return data.get("results", [])

    def grep(self, pattern: str, glob: str | None = None, context: int = 1) -> dict:
        args = {"pattern": pattern, "context": context}
        if glob:
            args["glob"] = glob
        return self.call("autorag.grep", args, timeout=60)

    def ask(self, query: str, top_k: int = 5) -> dict:
        return self.call("autorag.ask", {"query": query, "mode": "local", "topK": top_k}, timeout=600)

    def close(self) -> None:
        try:
            self.proc.terminate()
        except Exception:
            pass
