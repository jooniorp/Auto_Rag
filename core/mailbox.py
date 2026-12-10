"""가족 메일함: 메일 파일(.eml) 목록 보기와 AutoRAG 메일 연결(mailcrawl) 다시 색인.

검색은 AutoRAG MCP의 datasourceIds로 하고(pipeline.mail_search), 여기서는
사이드바 표시용 목록과 새 메일이 왔을 때의 refresh만 맡는다.
"""
from __future__ import annotations

import email
import email.policy
import os
import subprocess
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

from .settings import Settings, autorag_env


@dataclass
class MailItem:
    name: str
    subject: str
    sender: str
    date: str
    body: str
    mtime: float


def list_mails(s: Settings, persona: str) -> list[MailItem]:
    out = []
    for p in sorted((s.family_mail / persona).glob("*.eml")):
        msg = email.message_from_bytes(p.read_bytes(), policy=email.policy.default)
        try:
            date = parsedate_to_datetime(msg["Date"]).strftime("%Y-%m-%d %H:%M")
        except Exception:
            date = ""
        part = msg.get_body(preferencelist=("plain", "html"))
        body = part.get_content() if part is not None else ""
        out.append(MailItem(p.name, str(msg["Subject"] or ""), str(msg["From"] or ""), date, body, p.stat().st_mtime))
    return out


def refresh(s: Settings, config_path: Path) -> tuple[bool, float]:
    """`autorag refresh`: 메일 폴더를 mailcrawl로 다시 읽어 색인(새 메일만 추가됨)."""
    env = autorag_env(s, config_path)
    # mailcrawl의 한국어 분석기 모델 풀기에 Windows tar가 필요(Git의 tar는 C: 경로를 원격으로 오해)
    env["PATH"] = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32") + ";" + env["PATH"]
    t = time.time()
    r = subprocess.run(
        [str(s.node_bin / "node.exe"), str(s.autorag_pkg / "cli" / "index.js"), "refresh", "--json"],
        cwd=str(s.ws_mail), env=env, capture_output=True, text=True, encoding="utf-8", timeout=600,
    )
    return r.returncode == 0, time.time() - t
